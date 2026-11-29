"""ProxyJam Python SDK — single-file client.

Will be extracted to a standalone PyPI package. Keep this file self-contained:
no imports outside the standard library and `httpx`.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import TracebackType
from typing import Any, Literal, Self
from urllib.parse import quote

import httpx

__all__ = [
    # facades
    "ProxyJamClient",
    "AsyncProxyJamClient",
    # resources (exposed for type hints in user code)
    "OrdersResource",
    "AsyncOrdersResource",
    "ProxiesResource",
    "AsyncProxiesResource",
    "WalletsResource",
    "AsyncWalletsResource",
    "CatalogResource",
    "AsyncCatalogResource",
    "WebhooksResource",
    "AsyncWebhooksResource",
    "IpCheckResource",
    "AsyncIpCheckResource",
    # data types
    "Order",
    "OrderList",
    "Proxy",
    "MobileProxy",
    "ProxyCheck",
    "TrafficUsage",
    "TrafficUsageSummary",
    "TrafficUsagePoint",
    "WalletBalance",
    "Transaction",
    "TransactionList",
    "IpCheck",
    "IpCheckCharge",
    "IpCheckVendor",
    "IpCachedCheck",
    "IpListing",
    "IpSourceSurvey",
    "IpCheckSignals",
    "IpCheckQuota",
    "IpCheckSummary",
    "IpCheckList",
    "OfferLocation",
    "ProxyOffer",
    "ProxyOffersByKind",
    "Catalog",
    "WebhookEndpoint",
    "WebhookEndpointWithSecret",
    "WebhookList",
    "WebhookDelivery",
    "WebhookDeliveryAttempt",
    "WebhookDeliveryDetail",
    "WebhookTestResult",
    # exceptions
    "ProxyJamError",
    "ProxyJamAPIError",
    "AuthenticationError",
    "PermissionError",
    "NotFoundError",
    "ConflictError",
    "ValidationError",
    "RateLimitError",
    "ServerError",
    "ProxyJamTransportError",
    "ProxyJamTimeoutError",
    "ProxyJamConnectionError",
    # version
    "__version__",
]


class ProxyJamError(Exception):
    """Base class for all proxyjam-client errors."""


class ProxyJamAPIError(ProxyJamError):
    """Raised when the API returned an HTTP error response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str | None = None,
        request_id: str | None = None,
        response_body: dict[str, Any] | str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.request_id = request_id
        self.response_body = response_body


class AuthenticationError(ProxyJamAPIError):
    """401 — missing or invalid API key."""


class PermissionError(ProxyJamAPIError):  # noqa: A001 — intentional public name
    """403 — authenticated but not authorized for this operation."""


class NotFoundError(ProxyJamAPIError):
    """404 — resource does not exist."""


class ConflictError(ProxyJamAPIError):
    """409 — idempotency mismatch or state conflict."""


class ValidationError(ProxyJamAPIError):
    """400 / 422 — request body or params were invalid."""


class RateLimitError(ProxyJamAPIError):
    """429 — rate limit exceeded."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 429,
        retry_after: float | None = None,
        code: str | None = None,
        request_id: str | None = None,
        response_body: dict[str, Any] | str | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            code=code,
            request_id=request_id,
            response_body=response_body,
        )
        self.retry_after = retry_after


class ServerError(ProxyJamAPIError):
    """5xx — backend failure."""


class ProxyJamTransportError(ProxyJamError):
    """Network-level failure — no HTTP response was received."""


class ProxyJamTimeoutError(ProxyJamTransportError):
    """Request timed out."""


class ProxyJamConnectionError(ProxyJamTransportError):
    """Connection failure (DNS, TCP, TLS, etc.)."""


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_error_body(
    resp: httpx.Response,
) -> tuple[dict[str, Any] | str | None, str, str | None]:
    """Best-effort: returns (body, human_message, machine_code)."""
    content_type = resp.headers.get("Content-Type", "")
    if "application/json" in content_type:
        try:
            body = resp.json()
        except ValueError:
            return resp.text or None, resp.text or f"HTTP {resp.status_code}", None
        if isinstance(body, dict):
            # The API answers every error as {"error": {"code", "message",
            # "details", "request_id"}}; the top-level keys below are only
            # for a body that did not come from it (a proxy, a load balancer).
            envelope = body.get("error")
            if isinstance(envelope, dict):
                envelope_code = envelope.get("code")
                return (
                    body,
                    str(envelope.get("message") or f"HTTP {resp.status_code}"),
                    envelope_code if isinstance(envelope_code, str) else None,
                )
            message = (
                body.get("detail")
                or body.get("message")
                or body.get("error")
                or f"HTTP {resp.status_code}"
            )
            code = body.get("code")
            if not isinstance(code, str):
                code = None
            return body, str(message), code
        return body, f"HTTP {resp.status_code}", None
    text = resp.text or None
    return text, text or f"HTTP {resp.status_code}", None


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.is_success:
        return
    body, message, code = _parse_error_body(resp)
    request_id = resp.headers.get("X-Request-ID") or resp.headers.get(
        "X-Correlation-ID"
    )
    status = resp.status_code
    kwargs: dict[str, Any] = {
        "status_code": status,
        "code": code,
        "request_id": request_id,
        "response_body": body,
    }
    if status == 401:
        raise AuthenticationError(message, **kwargs)
    if status == 403:
        raise PermissionError(message, **kwargs)
    if status == 404:
        raise NotFoundError(message, **kwargs)
    if status == 409:
        raise ConflictError(message, **kwargs)
    if status in (400, 422):
        raise ValidationError(message, **kwargs)
    if status == 429:
        retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
        raise RateLimitError(message, retry_after=retry_after, **kwargs)
    if 500 <= status < 600:
        raise ServerError(message, **kwargs)
    raise ProxyJamAPIError(message, **kwargs)


class _Transport:
    """Sync transport wrapping httpx.Client."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        user_agent: str,
        default_headers: Mapping[str, str] | None,
        http_client: httpx.Client,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._default_headers = dict(default_headers) if default_headers else {}
        self._client = http_client

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def user_agent(self) -> str:
        return self._user_agent

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        req_headers: dict[str, str] = {
            "X-API-Key": self._api_key,
            "Accept": "application/json",
        }
        if self._user_agent:
            req_headers["User-Agent"] = self._user_agent
        req_headers.update(self._default_headers)
        if headers:
            req_headers.update(headers)
        if idempotency_key:
            req_headers["Idempotency-Key"] = idempotency_key

        try:
            resp = self._client.request(
                method,
                self._base_url + path,
                json=json,
                params=params,
                headers=req_headers,
            )
        except httpx.TimeoutException as e:
            raise ProxyJamTimeoutError(str(e)) from e
        except httpx.HTTPError as e:
            raise ProxyJamConnectionError(str(e)) from e

        _raise_for_status(resp)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()


class _AsyncTransport:
    """Async transport wrapping httpx.AsyncClient."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        user_agent: str,
        default_headers: Mapping[str, str] | None,
        http_client: httpx.AsyncClient,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._default_headers = dict(default_headers) if default_headers else {}
        self._client = http_client

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def user_agent(self) -> str:
        return self._user_agent

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        req_headers: dict[str, str] = {
            "X-API-Key": self._api_key,
            "Accept": "application/json",
        }
        if self._user_agent:
            req_headers["User-Agent"] = self._user_agent
        req_headers.update(self._default_headers)
        if headers:
            req_headers.update(headers)
        if idempotency_key:
            req_headers["Idempotency-Key"] = idempotency_key

        try:
            resp = await self._client.request(
                method,
                self._base_url + path,
                json=json,
                params=params,
                headers=req_headers,
            )
        except httpx.TimeoutException as e:
            raise ProxyJamTimeoutError(str(e)) from e
        except httpx.HTTPError as e:
            raise ProxyJamConnectionError(str(e)) from e

        _raise_for_status(resp)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()


# ---------------------------------------------------------------------------
# Response dataclasses
# ---------------------------------------------------------------------------


def _parse_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value)


@dataclass(frozen=True, kw_only=True, slots=True)
class Order:
    id: str | None
    status: str
    total_usd: float
    total_amount: str
    currency: str
    quantity: int
    proxy_type: str
    ip_version: str
    protocol: str
    country: str
    period_days: int
    auto_renew: bool
    order_batch_id: str | None = None
    city: str | None = None
    isp: str | None = None
    bandwidth_gb: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    promo_code_id: str | None = None
    discount_usd: str | None = None
    payment_method: str | None = None
    payment_intent_id: str | None = None
    payment_url: str | None = None
    proxy_host: str | None = None
    proxy_port: int | None = None
    proxy_username: str | None = None
    proxy_password: str | None = None
    proxy_protocol: str | None = None
    proxy_status: str | None = None
    proxy_expires_at: datetime | None = None
    current_ip: str | None = None
    bandwidth_total_gb: float | None = None
    bandwidth_used_gb: float | None = None
    whitelisted_ips: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Order:
        return cls(
            id=data.get("id"),
            status=data["status"],
            total_usd=float(data.get("total_usd", 0.0)),
            total_amount=str(data.get("total_amount", "0")),
            currency=data.get("currency", "USD"),
            quantity=int(data.get("quantity", 1)),
            proxy_type=data["proxy_type"],
            ip_version=data["ip_version"],
            protocol=data["protocol"],
            country=data["country"],
            period_days=int(data["period_days"]),
            auto_renew=bool(data.get("auto_renew", False)),
            order_batch_id=data.get("order_batch_id"),
            city=data.get("city"),
            isp=data.get("isp"),
            bandwidth_gb=data.get("bandwidth_gb"),
            created_at=_parse_dt(data.get("created_at")),
            updated_at=_parse_dt(data.get("updated_at")),
            promo_code_id=data.get("promo_code_id"),
            discount_usd=(
                str(data["discount_usd"])
                if data.get("discount_usd") is not None
                else None
            ),
            payment_method=data.get("payment_method"),
            payment_intent_id=data.get("payment_intent_id"),
            payment_url=data.get("payment_url"),
            proxy_host=data.get("proxy_host"),
            proxy_port=data.get("proxy_port"),
            proxy_username=data.get("proxy_username"),
            proxy_password=data.get("proxy_password"),
            proxy_protocol=data.get("proxy_protocol"),
            proxy_status=data.get("proxy_status"),
            proxy_expires_at=_parse_dt(data.get("proxy_expires_at")),
            current_ip=data.get("current_ip"),
            bandwidth_total_gb=data.get("bandwidth_total_gb"),
            bandwidth_used_gb=data.get("bandwidth_used_gb"),
            whitelisted_ips=list(data.get("whitelisted_ips", [])),
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class OrderList:
    orders: list[Order]
    total: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OrderList:
        return cls(
            orders=[Order.from_dict(o) for o in data.get("orders", [])],
            total=int(data.get("total", 0)),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Proxy:
    order_id: str
    id: str
    host: str
    port: int
    username: str
    password: str
    protocol: str
    status: str
    expires_at: datetime
    auto_renew: bool | None = None
    whitelisted_ips: list[str] = field(default_factory=list)
    bandwidth_total_gb: float | None = None
    bandwidth_used_gb: float | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Proxy:
        expires_at_str = data["expires_at"]
        return cls(
            order_id=data["order_id"],
            id=data["id"],
            host=data["host"],
            port=int(data["port"]),
            username=data["username"],
            password=data["password"],
            protocol=data["protocol"],
            status=data["status"],
            expires_at=datetime.fromisoformat(expires_at_str),
            auto_renew=data.get("auto_renew"),
            whitelisted_ips=list(data.get("whitelisted_ips", [])),
            bandwidth_total_gb=data.get("bandwidth_total_gb"),
            bandwidth_used_gb=data.get("bandwidth_used_gb"),
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class MobileProxy:
    """Live snapshot of a mobile rotating proxy order.

    Returned by per-order mobile operations (``ProxiesResource.reset_ip``,
    ``rotate_credentials``, ``rotate_signature``, ``set_tags``, ``release``)
    and by ``OrdersResource.get`` / ``set_auto_renew`` when the order is
    mobile. Fields like ``current_ip``, ``signature``, ``tags`` are fetched
    from the upstream on every request and may be ``None`` if not reported.
    """

    id: str
    type: Literal["mobile"]
    status: str
    auto_renew: bool
    expires_at: datetime
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    current_ip: str | None = None
    signature: str | None = None
    tags: list[str] = field(default_factory=list)
    whitelisted_ips: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MobileProxy:
        return cls(
            id=str(data["id"]),
            type="mobile",
            status=data["status"],
            auto_renew=bool(data["auto_renew"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
            host=data.get("host"),
            port=data.get("port"),
            username=data.get("username"),
            password=data.get("password"),
            current_ip=data.get("current_ip"),
            signature=data.get("signature"),
            tags=list(data.get("tags") or []),
            whitelisted_ips=list(data.get("whitelisted_ips") or []),
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ProxyCheck:
    """What happened when a request was sent through one of your proxies.

    A proxy that does not answer is reported as ``ok=False`` with the reason
    in ``error`` rather than raised: a dead proxy is the *result* of a check,
    not a failure of the call. Exceptions stay for the caller's own mistakes
    — an unknown order, an order with nothing provisioned yet, a bad key.
    """

    order_id: str | None
    ok: bool
    exit_ip: str | None = None
    latency_ms: float | None = None
    protocol: str | None = None
    proxy_host: str | None = None
    proxy_port: int | None = None
    error: str | None = None


@dataclass(frozen=True, kw_only=True, slots=True)
class TrafficUsageSummary:
    total_used_gb: float
    avg_per_period_gb: float

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrafficUsageSummary:
        return cls(
            total_used_gb=float(data["total_used_gb"]),
            avg_per_period_gb=float(data["avg_per_period_gb"]),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class TrafficUsagePoint:
    timestamp: datetime
    used_delta_gb: float
    used_total_gb: float
    total_limit_gb: float

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrafficUsagePoint:
        return cls(
            timestamp=datetime.fromisoformat(data["timestamp"]),
            used_delta_gb=float(data["used_delta_gb"]),
            used_total_gb=float(data["used_total_gb"]),
            total_limit_gb=float(data["total_limit_gb"]),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class TrafficUsage:
    period: str
    from_at: datetime
    to_at: datetime
    summary: TrafficUsageSummary
    points: list[TrafficUsagePoint]
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrafficUsage:
        return cls(
            period=data["period"],
            from_at=datetime.fromisoformat(data["from_at"]),
            to_at=datetime.fromisoformat(data["to_at"]),
            summary=TrafficUsageSummary.from_dict(data["summary"]),
            points=[TrafficUsagePoint.from_dict(p) for p in data.get("points", [])],
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WalletBalance:
    balance: str
    currency: str
    wallet_id: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WalletBalance:
        return cls(
            balance=str(data["balance"]),
            currency=str(data["currency"]),
            wallet_id=str(data["wallet_id"]),
            raw=dict(data),
        )

    def as_decimal(self) -> Decimal:
        """Return the balance as a ``Decimal`` for safe arithmetic."""
        return Decimal(self.balance)


@dataclass(frozen=True, kw_only=True, slots=True)
class Transaction:
    id: str
    user_id: str
    wallet_id: str
    amount: str
    currency: str
    transaction_type: str
    status: str
    description: str
    metadata: dict[str, Any]
    created_at: datetime
    payment_method: str | None = None
    external_id: str | None = None
    updated_at: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transaction:
        return cls(
            id=str(data["id"]),
            user_id=str(data["user_id"]),
            wallet_id=str(data["wallet_id"]),
            amount=str(data["amount"]),
            currency=str(data["currency"]),
            transaction_type=str(data["transaction_type"]),
            status=str(data["status"]),
            description=str(data["description"]),
            metadata=dict(data.get("metadata", {})),
            created_at=datetime.fromisoformat(data["created_at"]),
            payment_method=data.get("payment_method"),
            external_id=data.get("external_id"),
            updated_at=_parse_dt(data.get("updated_at")),
            raw=dict(data),
        )

    def amount_as_decimal(self) -> Decimal:
        """Return ``amount`` as a ``Decimal`` for safe arithmetic."""
        return Decimal(self.amount)


@dataclass(frozen=True, kw_only=True, slots=True)
class TransactionList:
    transactions: list[Transaction]
    total: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TransactionList:
        return cls(
            transactions=[
                Transaction.from_dict(t) for t in data.get("transactions", [])
            ],
            total=int(data.get("total", 0)),
        )


# ---------------------------------------------------------------------------
# Catalog data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True, slots=True)
class OfferLocation:
    """One ``{region, city}`` pair the offer's ISP serves.

    A filter aid only: the order is placed by ISP (``offer_id``), not by
    location, so a location here does not pin the proxy's IP to that city —
    it only narrows which ISP you are choosing between. ``region`` is
    ``None`` where the catalog has no region for that city.
    """

    city: str
    region: str | None = None

    @classmethod
    def from_dict(cls, data: Any) -> OfferLocation | None:
        """Parse one location entry, or ``None`` if it can't be used.

        ``city`` is the only thing that makes an entry usable — a missing,
        empty or non-string ``city`` (or an entry that isn't even a dict)
        returns ``None`` rather than raising, so one malformed entry from a
        server on a different version doesn't take the rest of the offer
        down with it. A ``region`` that isn't a non-empty string is treated
        as absent.
        """
        if not isinstance(data, dict):
            return None
        city = data.get("city")
        if not isinstance(city, str) or not city:
            return None
        region = data.get("region")
        if not isinstance(region, str) or not region:
            region = None
        return cls(city=city, region=region)


def _parse_offer_locations(value: Any) -> list[OfferLocation]:
    """Parse ``locations`` off a catalog offer payload, tolerating skew.

    A server on a different version may omit ``locations`` entirely or send
    ``null``; either becomes ``[]`` rather than raising. Individual
    malformed entries are dropped, not fatal to the rest of the list.
    """
    if not isinstance(value, list):
        return []
    return [
        location
        for entry in value
        if (location := OfferLocation.from_dict(entry)) is not None
    ]


@dataclass(frozen=True, kw_only=True, slots=True)
class ProxyOffer:
    id: int
    kind: str
    mode: str
    name: str
    is_available: bool
    currency: str
    ip_version: str | None = None
    country_code: str | None = None
    # Every ``{region, city}`` this offer's ISP serves in the country. []
    # means no known city for this ISP — it still orders normally by
    # ``offer_id``. See ``OfferLocation``.
    locations: list[OfferLocation] = field(default_factory=list)
    # ``currency`` states the currency of each option's ``price`` (USD or STAR).
    options: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProxyOffer:
        return cls(
            id=int(data["id"]),
            kind=str(data["kind"]),
            mode=str(data["mode"]),
            name=str(data["name"]),
            is_available=bool(data["is_available"]),
            currency=str(data["currency"]),
            ip_version=data.get("ip_version"),
            country_code=data.get("country_code"),
            locations=_parse_offer_locations(data.get("locations")),
            options=[dict(o) for o in data.get("options", [])],
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ProxyOffersByKind:
    kind: str
    offers: list[ProxyOffer]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProxyOffersByKind:
        return cls(
            kind=str(data["kind"]),
            offers=[ProxyOffer.from_dict(o) for o in data.get("offers", [])],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Catalog:
    kinds: list[ProxyOffersByKind]
    total: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Catalog:
        return cls(
            kinds=[ProxyOffersByKind.from_dict(k) for k in data.get("kinds", [])],
            total=int(data.get("total", 0)),
        )


# ---------------------------------------------------------------------------
# Webhook data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookEndpoint:
    id: str
    user_id: str
    event_type: str
    url: str
    enabled: bool
    secret_preview: str
    created_at: datetime
    updated_at: datetime
    last_test_at: datetime | None = None
    last_delivery_at: datetime | None = None
    disabled_reason: str | None = None
    disabled_at: datetime | None = None
    previous_secret_expires_at: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookEndpoint:
        return cls._from(data)

    @classmethod
    def _from(cls, data: dict[str, Any], **extra: Any) -> Self:
        """The endpoint fields read from ``data``, plus a subclass's ``extra``."""
        return cls(
            id=str(data["id"]),
            user_id=str(data["user_id"]),
            event_type=str(data["event_type"]),
            url=str(data["url"]),
            enabled=bool(data["enabled"]),
            secret_preview=str(data["secret_preview"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            last_test_at=_parse_dt(data.get("last_test_at")),
            last_delivery_at=_parse_dt(data.get("last_delivery_at")),
            disabled_reason=data.get("disabled_reason"),
            disabled_at=_parse_dt(data.get("disabled_at")),
            previous_secret_expires_at=_parse_dt(
                data.get("previous_secret_expires_at")
            ),
            raw=dict(data),
            **extra,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookEndpointWithSecret(WebhookEndpoint):
    """Returned from `webhooks.create()` — includes the raw `signing_secret`.

    The signing secret is shown only at creation time. Store it securely;
    subsequent endpoint reads return only ``secret_preview``.
    """

    signing_secret: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookEndpointWithSecret:
        return cls._from(data, signing_secret=str(data["signing_secret"]))


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookList:
    items: list[WebhookEndpoint]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookList:
        return cls(
            items=[WebhookEndpoint.from_dict(item) for item in data.get("items", [])],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookDeliveryAttempt:
    id: str
    delivery_id: str
    attempt_no: int
    request_headers: dict[str, str]
    latency_ms: int
    created_at: datetime
    response_status: int | None = None
    response_body_excerpt: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookDeliveryAttempt:
        return cls(
            id=str(data["id"]),
            delivery_id=str(data["delivery_id"]),
            attempt_no=int(data["attempt_no"]),
            request_headers=dict(data.get("request_headers", {})),
            latency_ms=int(data["latency_ms"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            response_status=data.get("response_status"),
            response_body_excerpt=data.get("response_body_excerpt"),
            error_code=data.get("error_code"),
            error_message=data.get("error_message"),
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookDelivery:
    id: str
    endpoint_id: str
    user_id: str
    source_event_id: str
    event_type: str
    status: str
    attempt_count: int
    max_attempts: int
    is_test: bool
    created_at: datetime
    updated_at: datetime
    next_retry_at: datetime | None = None
    last_attempt_at: datetime | None = None
    delivered_at: datetime | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    last_http_status: int | None = None
    last_latency_ms: int | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookDelivery:
        return cls(
            id=str(data["id"]),
            endpoint_id=str(data["endpoint_id"]),
            user_id=str(data["user_id"]),
            source_event_id=str(data["source_event_id"]),
            event_type=str(data["event_type"]),
            status=str(data["status"]),
            attempt_count=int(data["attempt_count"]),
            max_attempts=int(data["max_attempts"]),
            is_test=bool(data["is_test"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            next_retry_at=_parse_dt(data.get("next_retry_at")),
            last_attempt_at=_parse_dt(data.get("last_attempt_at")),
            delivered_at=_parse_dt(data.get("delivered_at")),
            last_error_code=data.get("last_error_code"),
            last_error_message=data.get("last_error_message"),
            last_http_status=data.get("last_http_status"),
            last_latency_ms=data.get("last_latency_ms"),
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookDeliveryDetail:
    delivery: WebhookDelivery
    attempts: list[WebhookDeliveryAttempt]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookDeliveryDetail:
        return cls(
            delivery=WebhookDelivery.from_dict(data["delivery"]),
            attempts=[
                WebhookDeliveryAttempt.from_dict(a) for a in data.get("attempts", [])
            ],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WebhookTestResult:
    endpoint: WebhookEndpoint
    delivery: WebhookDeliveryDetail

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WebhookTestResult:
        return cls(
            endpoint=WebhookEndpoint.from_dict(data["endpoint"]),
            delivery=WebhookDeliveryDetail.from_dict(data["delivery"]),
        )


# ---------------------------------------------------------------------------
# Resource classes
# ---------------------------------------------------------------------------


def _build_create_order_body(
    *,
    offer_id: int,
    quantity: int,
    period_days: int | None,
    payment_method: str,
    payment_currency: str | None,
    promo_code: str | None,
    auto_renew: bool,
    tarification_index: int | None,
    idempotency_key: str | None,
) -> dict[str, Any]:
    """Shared body builder for sync/async OrdersResource.create."""
    body: dict[str, Any] = {
        "offer_id": offer_id,
        "quantity": quantity,
        "payment_method": payment_method,
        "auto_renew": auto_renew,
    }
    # Only send ``period_days`` when the caller set it — otherwise the
    # server would treat the default 30 as a hard constraint and 422 any
    # ``tarification_index`` that points at a non-30-day option.
    if period_days is not None:
        body["period_days"] = period_days
    if payment_currency is not None:
        body["payment_currency"] = payment_currency
    if promo_code is not None:
        body["promo_code"] = promo_code
    if tarification_index is not None:
        body["tarification_index"] = tarification_index
    # The order-creation handler reads ``idempotency_key`` from the JSON
    # body (ProxyOrderRequest), not just from the Idempotency-Key header.
    # Send it both places so retries dedupe through the same key regardless
    # of which path the backend honours.
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    return body


def _build_extend_order_body(
    *,
    months: int | None,
    tarification_index: int | None,
    payment_currency: str | None,
) -> dict[str, Any]:
    """Shared body builder for sync/async OrdersResource.extend.

    Static (residential/datacenter) proxies extend by ``months``; mobile
    rotating proxies extend by ``tarification_index`` (and may be paid in
    Stars via ``payment_currency='STAR'``). Exactly one of ``months`` /
    ``tarification_index`` should be set; the server enforces this.
    """
    body: dict[str, Any] = {}
    if months is not None:
        body["months"] = months
    if tarification_index is not None:
        body["tarification_index"] = tarification_index
    if payment_currency is not None:
        body["payment_currency"] = payment_currency
    return body


_PROXY_ECHO_PATH = "/ip-check/echo"

# Both HTTP and HTTPS orders are reached over a plain proxy URL: the client
# opens a CONNECT tunnel and TLS runs inside it, so the scheme here describes
# how we talk to the proxy, not what the proxy carries.
_PROXY_SCHEMES: dict[str, str] = {
    "HTTP": "http",
    "HTTPS": "http",
    "SOCKS4": "socks4",
    "SOCKS5": "socks5",
}


def _redact(text: str, *secrets: str | None) -> str:
    """Strip credentials out of anything shown to the caller.

    The proxy URL carries a password, and httpx puts URLs in its exception
    messages. Both the raw secret and its percent-encoded form are removed:
    a password with ``@``, ``:`` or ``/`` in it travels encoded, and an
    encoded password is still a password.
    """
    for secret in secrets:
        if secret:
            for form in {secret, quote(secret, safe="")}:
                text = text.replace(form, "***")
    return text


@dataclass(frozen=True, kw_only=True, slots=True)
class _ProbeTarget:
    """The proxy under test, and the order it belongs to if any."""

    host: str
    port: int
    protocol: str = "HTTP"
    username: str | None = None
    password: str | None = None
    order_id: str | None = None

    @classmethod
    def from_order(cls, data: Any, order_id: str) -> _ProbeTarget:
        """Read connection details off an order payload, mobile or not."""
        if not isinstance(data, dict):
            raise ProxyJamError(f"order {order_id} returned no connection details")
        if data.get("type") == "mobile":
            host, port = data.get("host"), data.get("port")
            username, password = data.get("username"), data.get("password")
            protocol = data.get("protocol") or "HTTP"
        else:
            host, port = data.get("proxy_host"), data.get("proxy_port")
            username, password = data.get("proxy_username"), data.get("proxy_password")
            protocol = data.get("proxy_protocol") or "HTTP"
        if not host or not port:
            raise ProxyJamError(
                f"order {order_id} has no proxy to check yet — it reports status "
                f"{data.get('status') or data.get('proxy_status') or 'unknown'!r}. "
                "Wait for provisioning to finish, then check again."
            )
        return cls(
            host=str(host),
            port=int(port),
            protocol=str(protocol),
            username=username,
            password=password,
            order_id=order_id,
        )

    @property
    def proxy_url(self) -> str:
        scheme = _PROXY_SCHEMES.get((self.protocol or "HTTP").upper())
        if scheme is None:
            raise ProxyJamError(
                f"cannot check a {self.protocol!r} proxy: expected one of "
                + ", ".join(sorted(_PROXY_SCHEMES))
            )
        credentials = ""
        if self.username:
            credentials = quote(self.username, safe="")
            if self.password:
                credentials += ":" + quote(self.password, safe="")
            credentials += "@"
        return f"{scheme}://{credentials}{self.host}:{self.port}"

    def redact(self, text: str) -> str:
        return _redact(text, self.password, self.username)

    def failure(self, reason: str) -> ProxyCheck:
        return ProxyCheck(
            order_id=self.order_id,
            ok=False,
            protocol=self.protocol,
            proxy_host=self.host,
            proxy_port=self.port,
            error=self.redact(reason),
        )


class _ProxyProbe:
    """One request through the proxy, and the verdict it earns.

    Shared by the sync and async resources: building the request and reading
    the answer are the same in both, so only the awaiting lives in the
    resource methods.
    """

    def __init__(
        self, transport: _Transport | _AsyncTransport, target: _ProbeTarget
    ) -> None:
        self._target = target
        self.url = transport.base_url + _PROXY_ECHO_PATH
        self.headers = {"X-API-Key": transport.api_key, "Accept": "application/json"}
        if transport.user_agent:
            self.headers["User-Agent"] = transport.user_agent

    def failed(self, exc: httpx.HTTPError) -> ProxyCheck:
        """A proxy that did not carry the request is a result, not an error."""
        return self._target.failure(f"{type(exc).__name__}: {exc}")

    def interpret(self, response: httpx.Response, latency_ms: float) -> ProxyCheck:
        """Turn one answer into a verdict.

        A rejected credential is the caller's problem and is raised. Anything
        else that answers wrongly is the proxy's problem and is reported.
        """
        target = self._target
        if response.status_code in (401, 403):
            _raise_for_status(response)
        if response.status_code == 407:
            return target.failure("the proxy rejected its own credentials (407)")
        if response.status_code != 200:
            return target.failure(
                f"the request went through but answered {response.status_code}"
            )
        try:
            exit_ip = str(response.json()["ip"])
        except (ValueError, KeyError, TypeError):
            return target.failure(
                "the answer did not carry an address — something intercepted it"
            )
        return ProxyCheck(
            order_id=target.order_id,
            ok=True,
            exit_ip=exit_ip,
            latency_ms=round(latency_ms, 1),
            protocol=target.protocol,
            proxy_host=target.host,
            proxy_port=target.port,
        )


def _socks_hint() -> ProxyJamError:
    return ProxyJamError(
        "checking a SOCKS proxy needs the optional SOCKS support: "
        'pip install "proxyjam[socks]"'
    )


class OrdersResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def create(
        self,
        *,
        offer_id: int,
        quantity: int = 1,
        period_days: int | None = None,
        payment_method: str = "wallet",
        payment_currency: str | None = None,
        promo_code: str | None = None,
        auto_renew: bool = False,
        tarification_index: int | None = None,
        idempotency_key: str | None = None,
    ) -> list[Order]:
        """Create proxy order(s).

        ``tarification_index`` picks an entry from the offer's
        ``options`` array and is the primary selector for every offer
        kind (required for mobile rotating). Without it,
        ``period_days`` must exactly match one option's period
        (30/60/…/360) — the default 30 maps to the 1-month option.
        """
        body = _build_create_order_body(
            offer_id=offer_id,
            quantity=quantity,
            period_days=period_days,
            payment_method=payment_method,
            payment_currency=payment_currency,
            promo_code=promo_code,
            auto_renew=auto_renew,
            tarification_index=tarification_index,
            idempotency_key=idempotency_key,
        )
        data = self._t.request(
            "POST",
            "/orders",
            json=body,
            idempotency_key=idempotency_key,
        )
        return [Order.from_dict(o) for o in (data or [])]

    def list(self, *, limit: int = 50, offset: int = 0) -> OrderList:  # noqa: A003
        data = self._t.request(
            "GET",
            "/orders",
            params={"limit": limit, "offset": offset},
        )
        return OrderList.from_dict(data)

    def get(self, order_id: str) -> Order | MobileProxy:
        """Get an order by id.

        For mobile rotating proxies the response is a live snapshot
        (``MobileProxy``) instead of the standard order shape. The
        backend signals this with ``"type": "mobile"`` in the JSON.
        """
        data = self._t.request("GET", f"/orders/{order_id}")
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Order.from_dict(data)

    def set_auto_renew(self, order_id: str, enabled: bool) -> Proxy | MobileProxy:
        """Toggle auto-renewal for the order.

        Mobile rotating orders return a ``MobileProxy`` snapshot; all
        other proxy types return a ``Proxy``. The backend discriminates
        with ``"type": "mobile"`` in the response.
        """
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/auto-renew",
            json={"enabled": enabled},
        )
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Proxy.from_dict(data)

    def extend(
        self,
        order_id: str,
        *,
        months: int | None = None,
        tarification_index: int | None = None,
        payment_currency: str | None = None,
    ) -> Proxy | MobileProxy:
        """Extend an order.

        Static proxies: pass ``months``. Mobile rotating proxies: pass
        ``tarification_index`` (the option to re-bill), optionally with
        ``payment_currency='STAR'`` to pay in Stars.
        """
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/extend",
            json=_build_extend_order_body(
                months=months,
                tarification_index=tarification_index,
                payment_currency=payment_currency,
            ),
        )
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Proxy.from_dict(data)

    def buy_bandwidth(self, order_id: str, *, gigabytes: int) -> Proxy:
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/bandwidth",
            json={"bandwidth_gb": gigabytes},
        )
        return Proxy.from_dict(data)

    def traffic_usage(self, order_id: str) -> TrafficUsage:
        data = self._t.request("GET", f"/orders/{order_id}/traffic-usage")
        return TrafficUsage.from_dict(data)

    def traffic_summary(self) -> TrafficUsage:
        data = self._t.request("GET", "/orders/traffic-usage/summary")
        return TrafficUsage.from_dict(data)


class AsyncOrdersResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def create(
        self,
        *,
        offer_id: int,
        quantity: int = 1,
        period_days: int | None = None,
        payment_method: str = "wallet",
        payment_currency: str | None = None,
        promo_code: str | None = None,
        auto_renew: bool = False,
        tarification_index: int | None = None,
        idempotency_key: str | None = None,
    ) -> list[Order]:
        """Create proxy order(s).

        ``tarification_index`` picks an entry from the offer's
        ``options`` array and is the primary selector for every offer
        kind (required for mobile rotating). Without it,
        ``period_days`` must exactly match one option's period
        (30/60/…/360) — the default 30 maps to the 1-month option.
        """
        body = _build_create_order_body(
            offer_id=offer_id,
            quantity=quantity,
            period_days=period_days,
            payment_method=payment_method,
            payment_currency=payment_currency,
            promo_code=promo_code,
            auto_renew=auto_renew,
            tarification_index=tarification_index,
            idempotency_key=idempotency_key,
        )
        data = await self._t.request(
            "POST",
            "/orders",
            json=body,
            idempotency_key=idempotency_key,
        )
        return [Order.from_dict(o) for o in (data or [])]

    async def list(self, *, limit: int = 50, offset: int = 0) -> OrderList:  # noqa: A003
        data = await self._t.request(
            "GET",
            "/orders",
            params={"limit": limit, "offset": offset},
        )
        return OrderList.from_dict(data)

    async def get(self, order_id: str) -> Order | MobileProxy:
        """Async counterpart of ``OrdersResource.get``."""
        data = await self._t.request("GET", f"/orders/{order_id}")
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Order.from_dict(data)

    async def set_auto_renew(self, order_id: str, enabled: bool) -> Proxy | MobileProxy:
        """Async counterpart of ``OrdersResource.set_auto_renew``."""
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/auto-renew",
            json={"enabled": enabled},
        )
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Proxy.from_dict(data)

    async def extend(
        self,
        order_id: str,
        *,
        months: int | None = None,
        tarification_index: int | None = None,
        payment_currency: str | None = None,
    ) -> Proxy | MobileProxy:
        """Async counterpart of ``OrdersResource.extend``."""
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/extend",
            json=_build_extend_order_body(
                months=months,
                tarification_index=tarification_index,
                payment_currency=payment_currency,
            ),
        )
        if isinstance(data, dict) and data.get("type") == "mobile":
            return MobileProxy.from_dict(data)
        return Proxy.from_dict(data)

    async def buy_bandwidth(self, order_id: str, *, gigabytes: int) -> Proxy:
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/bandwidth",
            json={"bandwidth_gb": gigabytes},
        )
        return Proxy.from_dict(data)

    async def traffic_usage(self, order_id: str) -> TrafficUsage:
        data = await self._t.request("GET", f"/orders/{order_id}/traffic-usage")
        return TrafficUsage.from_dict(data)

    async def traffic_summary(self) -> TrafficUsage:
        data = await self._t.request("GET", "/orders/traffic-usage/summary")
        return TrafficUsage.from_dict(data)


def _build_creds_body(
    ips: list[str] | None,
    passwords: list[dict[str, str]] | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if ips is not None:
        body["ips"] = ips
    if passwords is not None:
        body["passwords"] = passwords
    return body


class ProxiesResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def reset_ip(self, order_id: str) -> MobileProxy:
        data = self._t.request("POST", f"/orders/{order_id}/reset")
        return MobileProxy.from_dict(data)

    def rotate_credentials(
        self,
        order_id: str,
        *,
        ips: list[str] | None = None,
        passwords: list[dict[str, str]] | None = None,
    ) -> MobileProxy:
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/credentials",
            json=_build_creds_body(ips, passwords),
        )
        return MobileProxy.from_dict(data)

    def rotate_signature(self, order_id: str, signature: str) -> MobileProxy:
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/signature",
            json={"signature": signature},
        )
        return MobileProxy.from_dict(data)

    def set_tags(self, order_id: str, tags: list[str]) -> MobileProxy:
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/tags",
            json={"tags": tags},
        )
        return MobileProxy.from_dict(data)

    def release(self, order_id: str) -> MobileProxy:
        data = self._t.request("POST", f"/orders/{order_id}/release")
        return MobileProxy.from_dict(data)

    def set_whitelist(self, order_id: str, ips: list[str]) -> Proxy:
        data = self._t.request(
            "PUT",
            f"/orders/{order_id}/whitelist",
            json={"whitelisted_ips": ips},
        )
        return Proxy.from_dict(data)

    def change_protocol(self, order_id: str, protocol: str) -> Proxy:
        data = self._t.request(
            "POST",
            f"/orders/{order_id}/protocol",
            json={"new_type": protocol},
        )
        return Proxy.from_dict(data)

    def sync(self, order_id: str) -> Proxy:
        data = self._t.request("POST", f"/orders/{order_id}/sync")
        return Proxy.from_dict(data)

    def signatures(self) -> list[str]:
        return list(self._t.request("GET", "/orders/mobile-signatures"))

    def check(self, order_id: str, *, timeout: float = 15.0) -> ProxyCheck:
        """Send one request through this order's proxy and report what came back.

        The exit address is *measured*, not asserted: the request goes out
        through the proxy and reads back the address our API saw it arrive
        from. If that address comes back, the proxy carries traffic.

        A short-lived client is opened through the order's own proxy and
        closed here, with ``timeout`` bounding the whole probe; the API
        client's connection is never reused — it must keep going direct. To
        probe with a client you routed yourself, use ``check_endpoint``.

        A proxy that does not answer returns ``ok=False`` with the reason.
        An unknown order raises ``NotFoundError``; one with nothing
        provisioned yet raises ``ProxyJamError``.
        """
        data = self._t.request("GET", f"/orders/{order_id}")
        target = _ProbeTarget.from_order(data, order_id)
        return self._probe(target, timeout=timeout, http_client=None)

    def check_endpoint(
        self,
        *,
        host: str,
        port: int,
        username: str | None = None,
        password: str | None = None,
        protocol: str = "HTTP",
        order_id: str | None = None,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> ProxyCheck:
        """The same check against credentials you already hold.

        Use it before an order exists, or for a proxy bought elsewhere. Pass
        ``http_client`` to supply your own routed client — then ``timeout``
        is that client's to honour; otherwise a short-lived one is opened
        through the proxy and closed here.
        """
        target = _ProbeTarget(
            host=host,
            port=port,
            protocol=protocol,
            username=username,
            password=password,
            order_id=order_id,
        )
        return self._probe(target, timeout=timeout, http_client=http_client)

    def _probe(
        self,
        target: _ProbeTarget,
        *,
        timeout: float,
        http_client: httpx.Client | None,
    ) -> ProxyCheck:
        # Resolved first so an unsupported protocol is refused before any
        # request, whichever client would have carried it.
        proxy_url = target.proxy_url
        probe = _ProxyProbe(self._t, target)
        client = http_client
        if client is None:
            try:
                client = httpx.Client(proxy=proxy_url, timeout=timeout)
            except ImportError as e:
                raise _socks_hint() from e

        started = time.perf_counter()
        try:
            response = client.request("GET", probe.url, headers=probe.headers)
        except httpx.HTTPError as e:
            return probe.failed(e)
        finally:
            if client is not http_client:
                client.close()
        return probe.interpret(response, (time.perf_counter() - started) * 1000)


class AsyncProxiesResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def reset_ip(self, order_id: str) -> MobileProxy:
        data = await self._t.request("POST", f"/orders/{order_id}/reset")
        return MobileProxy.from_dict(data)

    async def rotate_credentials(
        self,
        order_id: str,
        *,
        ips: list[str] | None = None,
        passwords: list[dict[str, str]] | None = None,
    ) -> MobileProxy:
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/credentials",
            json=_build_creds_body(ips, passwords),
        )
        return MobileProxy.from_dict(data)

    async def rotate_signature(self, order_id: str, signature: str) -> MobileProxy:
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/signature",
            json={"signature": signature},
        )
        return MobileProxy.from_dict(data)

    async def set_tags(self, order_id: str, tags: list[str]) -> MobileProxy:
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/tags",
            json={"tags": tags},
        )
        return MobileProxy.from_dict(data)

    async def release(self, order_id: str) -> MobileProxy:
        data = await self._t.request("POST", f"/orders/{order_id}/release")
        return MobileProxy.from_dict(data)

    async def set_whitelist(self, order_id: str, ips: list[str]) -> Proxy:
        data = await self._t.request(
            "PUT",
            f"/orders/{order_id}/whitelist",
            json={"whitelisted_ips": ips},
        )
        return Proxy.from_dict(data)

    async def change_protocol(self, order_id: str, protocol: str) -> Proxy:
        data = await self._t.request(
            "POST",
            f"/orders/{order_id}/protocol",
            json={"new_type": protocol},
        )
        return Proxy.from_dict(data)

    async def sync(self, order_id: str) -> Proxy:
        data = await self._t.request("POST", f"/orders/{order_id}/sync")
        return Proxy.from_dict(data)

    async def signatures(self) -> list[str]:
        return list(await self._t.request("GET", "/orders/mobile-signatures"))

    async def check(self, order_id: str, *, timeout: float = 15.0) -> ProxyCheck:
        """Send one request through this order's proxy and report what came back.

        See ``ProxiesResource.check``; the behaviour is identical.
        """
        data = await self._t.request("GET", f"/orders/{order_id}")
        target = _ProbeTarget.from_order(data, order_id)
        return await self._probe(target, timeout=timeout, http_client=None)

    async def check_endpoint(
        self,
        *,
        host: str,
        port: int,
        username: str | None = None,
        password: str | None = None,
        protocol: str = "HTTP",
        order_id: str | None = None,
        timeout: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> ProxyCheck:
        """The same check against credentials you already hold.

        See ``ProxiesResource.check_endpoint``; the behaviour is identical.
        """
        target = _ProbeTarget(
            host=host,
            port=port,
            protocol=protocol,
            username=username,
            password=password,
            order_id=order_id,
        )
        return await self._probe(target, timeout=timeout, http_client=http_client)

    async def _probe(
        self,
        target: _ProbeTarget,
        *,
        timeout: float,
        http_client: httpx.AsyncClient | None,
    ) -> ProxyCheck:
        proxy_url = target.proxy_url
        probe = _ProxyProbe(self._t, target)
        client = http_client
        if client is None:
            try:
                client = httpx.AsyncClient(proxy=proxy_url, timeout=timeout)
            except ImportError as e:
                raise _socks_hint() from e

        started = time.perf_counter()
        try:
            response = await client.request("GET", probe.url, headers=probe.headers)
        except httpx.HTTPError as e:
            return probe.failed(e)
        finally:
            if client is not http_client:
                await client.aclose()
        return probe.interpret(response, (time.perf_counter() - started) * 1000)


class WalletsResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> list[WalletBalance]:  # noqa: A003
        data: dict[str, Any] = self._t.request("GET", "/wallets")
        return [WalletBalance.from_dict(w) for w in data.get("wallets", [])]

    def get_balance(self, currency: str) -> WalletBalance:
        data = self._t.request("GET", f"/wallets/{currency}/balance")
        return WalletBalance.from_dict(data)

    def transactions(
        self,
        currency: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> TransactionList:
        data = self._t.request(
            "GET",
            f"/wallets/{currency}/transactions",
            params={"limit": limit, "offset": offset},
        )
        return TransactionList.from_dict(data)

    def get_transaction(self, transaction_id: str) -> Transaction:
        data = self._t.request("GET", f"/wallet/transactions/{transaction_id}")
        return Transaction.from_dict(data)


class AsyncWalletsResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def list(self) -> list[WalletBalance]:  # noqa: A003
        data: dict[str, Any] = await self._t.request("GET", "/wallets")
        return [WalletBalance.from_dict(w) for w in data.get("wallets", [])]

    async def get_balance(self, currency: str) -> WalletBalance:
        data = await self._t.request("GET", f"/wallets/{currency}/balance")
        return WalletBalance.from_dict(data)

    async def transactions(
        self,
        currency: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> TransactionList:
        data = await self._t.request(
            "GET",
            f"/wallets/{currency}/transactions",
            params={"limit": limit, "offset": offset},
        )
        return TransactionList.from_dict(data)

    async def get_transaction(self, transaction_id: str) -> Transaction:
        data = await self._t.request("GET", f"/wallet/transactions/{transaction_id}")
        return Transaction.from_dict(data)


# ---------------------------------------------------------------------------
# Catalog resource
# ---------------------------------------------------------------------------


def _build_catalog_params(
    kind: str | None,
    country: str | None,
    city: str | None,
    region: str | None,
    is_available: bool | None,
    currency: str | None,
) -> dict[str, Any] | None:
    params: dict[str, Any] = {}
    if kind is not None:
        params["kind"] = kind
    if country is not None:
        params["country"] = country
    if city is not None:
        params["city"] = city
    if region is not None:
        params["region"] = region
    if is_available is not None:
        params["is_available"] = is_available
    if currency is not None:
        params["currency"] = currency
    return params or None


class CatalogResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(
        self,
        *,
        kind: str | None = None,
        country: str | None = None,
        city: str | None = None,
        region: str | None = None,
        is_available: bool | None = None,
        currency: str | None = None,
    ) -> Catalog:
        """List proxy offers.

        ``region`` and ``city`` narrow which ISPs are offered — they can be
        used separately or together. The order is still placed by ISP
        (``offer_id``), so the proxy comes from that ISP's pool and a
        specific city is never guaranteed; see ``OfferLocation``. While
        location filtering is disabled for your account, passing either
        raises ``PermissionError`` (403).
        """
        data = self._t.request(
            "GET",
            "/catalog",
            params=_build_catalog_params(
                kind, country, city, region, is_available, currency
            ),
        )
        return Catalog.from_dict(data)


class AsyncCatalogResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def list(
        self,
        *,
        kind: str | None = None,
        country: str | None = None,
        city: str | None = None,
        region: str | None = None,
        is_available: bool | None = None,
        currency: str | None = None,
    ) -> Catalog:
        """List proxy offers.

        ``region`` and ``city`` narrow which ISPs are offered — they can be
        used separately or together. The order is still placed by ISP
        (``offer_id``), so the proxy comes from that ISP's pool and a
        specific city is never guaranteed; see ``OfferLocation``. While
        location filtering is disabled for your account, passing either
        raises ``PermissionError`` (403).
        """
        data = await self._t.request(
            "GET",
            "/catalog",
            params=_build_catalog_params(
                kind, country, city, region, is_available, currency
            ),
        )
        return Catalog.from_dict(data)


# ---------------------------------------------------------------------------
# Webhooks resource
# ---------------------------------------------------------------------------


def _build_webhook_update_body(
    url: str | None,
    enabled: bool | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if url is not None:
        body["url"] = url
    if enabled is not None:
        body["enabled"] = enabled
    return body


class WebhooksResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def list(self) -> WebhookList:
        data = self._t.request("GET", "/webhooks")
        return WebhookList.from_dict(data)

    def create(self, url: str, *, enabled: bool = True) -> WebhookEndpointWithSecret:
        data = self._t.request(
            "POST",
            "/webhooks",
            json={"url": url, "enabled": enabled},
        )
        return WebhookEndpointWithSecret.from_dict(data)

    def update(
        self,
        endpoint_id: str,
        *,
        url: str | None = None,
        enabled: bool | None = None,
    ) -> WebhookEndpoint:
        data = self._t.request(
            "PATCH",
            f"/webhooks/{endpoint_id}",
            json=_build_webhook_update_body(url, enabled),
        )
        return WebhookEndpoint.from_dict(data)

    def delete(self, endpoint_id: str) -> None:
        self._t.request("DELETE", f"/webhooks/{endpoint_id}")

    def send_test(self, endpoint_id: str) -> WebhookTestResult:
        data = self._t.request("POST", f"/webhooks/{endpoint_id}/test")
        return WebhookTestResult.from_dict(data)

    def rotate_secret(
        self,
        endpoint_id: str,
        *,
        grace_seconds: int = 86400,
    ) -> WebhookEndpointWithSecret:
        """Issue a new signing secret, returned **once**.

        The old secret keeps signing next to the new one for ``grace_seconds``
        (at most a day; ``0`` stops it at once), so receivers can switch over.
        """
        data = self._t.request(
            "POST",
            f"/webhooks/{endpoint_id}/rotate-secret",
            json={"grace_seconds": grace_seconds},
        )
        return WebhookEndpointWithSecret.from_dict(data)


class AsyncWebhooksResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def list(self) -> WebhookList:
        data = await self._t.request("GET", "/webhooks")
        return WebhookList.from_dict(data)

    async def create(
        self,
        url: str,
        *,
        enabled: bool = True,
    ) -> WebhookEndpointWithSecret:
        data = await self._t.request(
            "POST",
            "/webhooks",
            json={"url": url, "enabled": enabled},
        )
        return WebhookEndpointWithSecret.from_dict(data)

    async def update(
        self,
        endpoint_id: str,
        *,
        url: str | None = None,
        enabled: bool | None = None,
    ) -> WebhookEndpoint:
        data = await self._t.request(
            "PATCH",
            f"/webhooks/{endpoint_id}",
            json=_build_webhook_update_body(url, enabled),
        )
        return WebhookEndpoint.from_dict(data)

    async def delete(self, endpoint_id: str) -> None:
        await self._t.request("DELETE", f"/webhooks/{endpoint_id}")

    async def send_test(self, endpoint_id: str) -> WebhookTestResult:
        data = await self._t.request("POST", f"/webhooks/{endpoint_id}/test")
        return WebhookTestResult.from_dict(data)

    async def rotate_secret(
        self,
        endpoint_id: str,
        *,
        grace_seconds: int = 86400,
    ) -> WebhookEndpointWithSecret:
        """Async twin of :meth:`WebhooksResource.rotate_secret`."""
        data = await self._t.request(
            "POST",
            f"/webhooks/{endpoint_id}/rotate-secret",
            json={"grace_seconds": grace_seconds},
        )
        return WebhookEndpointWithSecret.from_dict(data)


# ---------------------------------------------------------------------------
# IP reputation check
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckCharge:
    """What one check cost. ``amount`` is a decimal string, not a number."""

    amount: str
    currency: str
    free: bool

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckCharge:
        return cls(
            amount=str(data["amount"]),
            currency=str(data["currency"]),
            free=bool(data["free"]),
        )

    def as_decimal(self) -> Decimal:
        return Decimal(self.amount)


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckVendor:
    """One reputation source's reading.

    ``status`` is ``ok`` or ``unavailable``. An unavailable source is
    excluded from the verdict rather than counted as clean, so treat a
    ``None`` band as "no opinion", never as "no problem".

    Do not compare two sources' ``score`` values without reading
    ``score_derived`` and the two ``*_metric`` fields first. ``score`` is a
    measurement for some sources and a band midpoint for others, and
    ``risk`` is not the same question from one source to the next.
    """

    vendor: str
    label: str
    status: str
    band: str | None = None
    score: int | None = None
    risk: str | None = None
    score_metric: str | None = None
    """The source field behind ``score``; ``None`` when it published no
    number of its own."""
    risk_metric: str | None = None
    """The source field behind ``risk``. One source puts a risk level here,
    another how frequently the address is reported — so a high score beside
    a low wording is consistent, not contradictory."""
    score_derived: bool = False
    """True when ``score`` was assigned from the band rather than measured."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckVendor:
        score = data.get("score")
        return cls(
            vendor=str(data["vendor"]),
            label=str(data["label"]),
            status=str(data["status"]),
            band=data.get("band"),
            score=int(score) if score is not None else None,
            risk=data.get("risk"),
            # Defaulted rather than required: the SDK is pinned by callers
            # and has to keep parsing a body from an API older than itself.
            score_metric=data.get("score_metric"),
            risk_metric=data.get("risk_metric"),
            score_derived=bool(data.get("score_derived", False)),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckSignals:
    """Threat signals. ``proxy_detected`` and ``datacenter`` are reported
    for information only and never move the verdict."""

    tor: bool = False
    vpn: bool = False
    proxy_detected: bool = False
    datacenter: bool = False
    recent_abuse: bool = False
    known_abuser: bool = False
    blocklists: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckSignals:
        return cls(
            tor=bool(data.get("tor", False)),
            vpn=bool(data.get("vpn", False)),
            proxy_detected=bool(data.get("proxy_detected", False)),
            datacenter=bool(data.get("datacenter", False)),
            recent_abuse=bool(data.get("recent_abuse", False)),
            known_abuser=bool(data.get("known_abuser", False)),
            blocklists=tuple(str(b) for b in data.get("blocklists", [])),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheck:
    """One completed reputation check."""

    ip: str
    verdict: str
    risk_score: int
    charge: IpCheckCharge
    signals: IpCheckSignals
    vendors: tuple[IpCheckVendor, ...]
    checked_at: datetime | None = None
    cached: bool = False
    partial: bool = False
    id: str | None = None  # noqa: A003
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheck:
        check_id = data.get("id")
        return cls(
            ip=str(data["ip"]),
            verdict=str(data["verdict"]),
            risk_score=int(data["risk_score"]),
            charge=IpCheckCharge.from_dict(data["charge"]),
            signals=IpCheckSignals.from_dict(data.get("signals", {})),
            vendors=tuple(IpCheckVendor.from_dict(v) for v in data.get("vendors", [])),
            checked_at=_parse_dt(data.get("checked_at")),
            cached=bool(data.get("cached", False)),
            partial=bool(data.get("partial", False)),
            id=str(check_id) if check_id is not None else None,
            raw=dict(data),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckQuota:
    """Free checks remaining, and the price once they run out.

    A check can still be free when ``free_available`` is zero: a recent
    result for the same address is reused at no charge, which cannot be
    known before the address is given.
    """

    entitled: int
    used: int
    free_available: int
    price: str
    currency: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckQuota:
        return cls(
            entitled=int(data["entitled"]),
            used=int(data["used"]),
            free_available=int(data["free_available"]),
            price=str(data["price"]),
            currency=str(data["currency"]),
        )

    def price_as_decimal(self) -> Decimal:
        return Decimal(self.price)


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckSummary:
    """One row of check history, without the per-source detail."""

    id: str  # noqa: A003
    ip: str
    verdict: str
    risk_score: int
    charge: IpCheckCharge
    checked_at: datetime | None = None
    partial: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckSummary:
        return cls(
            id=str(data["id"]),
            ip=str(data["ip"]),
            verdict=str(data["verdict"]),
            risk_score=int(data["risk_score"]),
            charge=IpCheckCharge.from_dict(data["charge"]),
            checked_at=_parse_dt(data.get("checked_at")),
            partial=bool(data.get("partial", False)),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCheckList:
    checks: tuple[IpCheckSummary, ...]
    total: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCheckList:
        return cls(
            checks=tuple(IpCheckSummary.from_dict(c) for c in data.get("checks", [])),
            total=int(data.get("total", 0)),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpListing:
    """One published blocklist's answer about an address.

    Every list answers. ``listed=False`` from a source that refreshed an
    hour ago is a real finding; the same words from one that has never
    loaded are not, and ``synced_at`` is what tells the two apart.
    """

    source: str
    label: str
    claim: str
    """What membership would mean: ``blocklist`` (a publisher saying not to
    route this address), ``recent_abuse`` (a honeypot report from the last
    couple of days) or ``tor_exit`` (what the address is, not what it did).
    Only ``blocklist`` decides a verdict."""
    listed: bool
    network: str | None = None
    """The matching range when listed. A /20 listing and a single-host
    listing are different claims."""
    attribution: str = ""
    synced_at: datetime | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpListing:
        return cls(
            source=str(data["source"]),
            label=str(data["label"]),
            claim=str(data["claim"]),
            listed=bool(data.get("listed", False)),
            network=data.get("network"),
            attribution=str(data.get("attribution", "")),
            synced_at=_parse_dt(data.get("synced_at")),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpCachedCheck:
    """A recent paid check on the same address, reused at no cost."""

    vendors: tuple[IpCheckVendor, ...] = ()
    verdict: str = ""
    risk_score: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpCachedCheck:
        return cls(
            vendors=tuple(IpCheckVendor.from_dict(v) for v in data.get("vendors", [])),
            verdict=str(data.get("verdict", "")),
            risk_score=int(data.get("risk_score", 0)),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IpSourceSurvey:
    """Every source's own answer, without reconciling them.

    The companion to ``ip_check.check``, not a cheaper version of it. That
    call asks three vendors and returns one verdict; this one shows what
    each source says and leaves the judgement to you — which matters,
    because the vendors' numbers are not on a common scale. Read
    ``score_metric`` and ``score_derived`` before comparing two of them.

    Costs nothing: the lists are held locally and no vendor is called.
    ``cached_check`` is present only when a recent paid check on the same
    address is still cached — ``None`` means nothing was asked, which is
    not the same as every vendor being unreachable.
    """

    ip: str
    checked_at: datetime | None = None
    listings: tuple[IpListing, ...] = ()
    cached_check: IpCachedCheck | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IpSourceSurvey:
        cached = data.get("cached_check")
        return cls(
            ip=str(data["ip"]),
            checked_at=_parse_dt(data.get("checked_at")),
            listings=tuple(IpListing.from_dict(x) for x in data.get("listings", [])),
            cached_check=IpCachedCheck.from_dict(cached) if cached else None,
        )


class IpCheckResource:
    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    def check(self, ip: str, *, idempotency_key: str | None = None) -> IpCheck:
        """Score one address. Billable — pass an ``idempotency_key`` so a
        retry replays the original answer instead of paying twice."""
        data = self._t.request(
            "POST", "/ip-check", json={"ip": ip}, idempotency_key=idempotency_key
        )
        return IpCheck.from_dict(data)

    def quota(self) -> IpCheckQuota:
        return IpCheckQuota.from_dict(self._t.request("GET", "/ip-check/quota"))

    def list(  # noqa: A003
        self, *, limit: int = 50, offset: int = 0
    ) -> IpCheckList:
        data = self._t.request(
            "GET", "/ip-check", params={"limit": limit, "offset": offset}
        )
        return IpCheckList.from_dict(data)

    def sources(self, ip: str) -> IpSourceSurvey:
        """Every source's answer side by side. Free — no vendor is called."""
        return IpSourceSurvey.from_dict(
            self._t.request("POST", "/ip-check/sources", json={"ip": ip})
        )

    def get(self, check_id: str) -> IpCheck:
        return IpCheck.from_dict(self._t.request("GET", f"/ip-check/{check_id}"))


class AsyncIpCheckResource:
    def __init__(self, transport: _AsyncTransport) -> None:
        self._t = transport

    async def check(self, ip: str, *, idempotency_key: str | None = None) -> IpCheck:
        data = await self._t.request(
            "POST", "/ip-check", json={"ip": ip}, idempotency_key=idempotency_key
        )
        return IpCheck.from_dict(data)

    async def quota(self) -> IpCheckQuota:
        data = await self._t.request("GET", "/ip-check/quota")
        return IpCheckQuota.from_dict(data)

    async def list(  # noqa: A003
        self, *, limit: int = 50, offset: int = 0
    ) -> IpCheckList:
        data = await self._t.request(
            "GET", "/ip-check", params={"limit": limit, "offset": offset}
        )
        return IpCheckList.from_dict(data)

    async def sources(self, ip: str) -> IpSourceSurvey:
        """Every source's answer side by side. Free — no vendor is called."""
        data = await self._t.request("POST", "/ip-check/sources", json={"ip": ip})
        return IpSourceSurvey.from_dict(data)

    async def get(self, check_id: str) -> IpCheck:
        data = await self._t.request("GET", f"/ip-check/{check_id}")
        return IpCheck.from_dict(data)


# ---------------------------------------------------------------------------
# Sync facade
# ---------------------------------------------------------------------------

__version__ = "0.5.0"

# Real route handlers are mounted at /public/v1 on the API host. /sdk/v1 is
# the docs-only mount (hosts no routers); pointing the default there would
# 404 every operation. See src/apps/api/main.py for the mount layout.
_DEFAULT_BASE_URL = "https://api.proxyjam.com/public/v1"
_DEFAULT_USER_AGENT = f"proxyjam-python/{__version__}"


class _ClosedSentinel:
    """Attribute-only object that raises on any method call."""

    def __init__(self, namespace: str) -> None:
        self._namespace = namespace

    def __getattr__(self, name: str) -> Any:
        def _raise(*args: Any, **kwargs: Any) -> Any:
            raise ProxyJamError(
                f"client is closed (attempted .{self._namespace}.{name}())"
            )

        return _raise


class ProxyJamClient:
    """Synchronous ProxyJam API client."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float | httpx.Timeout = 30.0,
        user_agent: str = _DEFAULT_USER_AGENT,
        default_headers: Mapping[str, str] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key must be a non-empty string")

        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._closed = False

        if http_client is None:
            self._client = httpx.Client(timeout=timeout)
            self._owns_client = True
        else:
            self._client = http_client
            self._owns_client = False

        self._transport = _Transport(
            api_key=api_key,
            base_url=self._base_url,
            user_agent=user_agent,
            default_headers=default_headers,
            http_client=self._client,
        )
        self.orders = OrdersResource(self._transport)
        self.proxies = ProxiesResource(self._transport)
        self.wallets = WalletsResource(self._transport)
        self.catalog = CatalogResource(self._transport)
        self.webhooks = WebhooksResource(self._transport)
        self.ip_check = IpCheckResource(self._transport)

    @classmethod
    def from_env(cls, **kwargs: Any) -> ProxyJamClient:
        import os

        key = os.environ.get("PROXYJAM_API_KEY")
        if not key:
            raise ValueError("PROXYJAM_API_KEY environment variable is not set")
        return cls(api_key=key, **kwargs)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            self._client.close()
        # Swap resources for guarded stubs so attribute access still works
        # but any method call raises a clear error.
        self.orders = _ClosedSentinel("orders")  # type: ignore[assignment]
        self.proxies = _ClosedSentinel("proxies")  # type: ignore[assignment]
        self.wallets = _ClosedSentinel("wallets")  # type: ignore[assignment]
        self.catalog = _ClosedSentinel("catalog")  # type: ignore[assignment]
        self.webhooks = _ClosedSentinel("webhooks")  # type: ignore[assignment]
        self.ip_check = _ClosedSentinel("ip_check")  # type: ignore[assignment]

    def __enter__(self) -> ProxyJamClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Async facade
# ---------------------------------------------------------------------------


class AsyncProxyJamClient:
    """Asynchronous ProxyJam API client."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float | httpx.Timeout = 30.0,
        user_agent: str = _DEFAULT_USER_AGENT,
        default_headers: Mapping[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key must be a non-empty string")

        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._closed = False

        if http_client is None:
            self._client = httpx.AsyncClient(timeout=timeout)
            self._owns_client = True
        else:
            self._client = http_client
            self._owns_client = False

        self._transport = _AsyncTransport(
            api_key=api_key,
            base_url=self._base_url,
            user_agent=user_agent,
            default_headers=default_headers,
            http_client=self._client,
        )
        self.orders = AsyncOrdersResource(self._transport)
        self.proxies = AsyncProxiesResource(self._transport)
        self.wallets = AsyncWalletsResource(self._transport)
        self.catalog = AsyncCatalogResource(self._transport)
        self.webhooks = AsyncWebhooksResource(self._transport)
        self.ip_check = AsyncIpCheckResource(self._transport)

    @classmethod
    def from_env(cls, **kwargs: Any) -> AsyncProxyJamClient:
        import os

        key = os.environ.get("PROXYJAM_API_KEY")
        if not key:
            raise ValueError("PROXYJAM_API_KEY environment variable is not set")
        return cls(api_key=key, **kwargs)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            await self._client.aclose()
        self.orders = _ClosedSentinel("orders")  # type: ignore[assignment]
        self.proxies = _ClosedSentinel("proxies")  # type: ignore[assignment]
        self.wallets = _ClosedSentinel("wallets")  # type: ignore[assignment]
        self.catalog = _ClosedSentinel("catalog")  # type: ignore[assignment]
        self.webhooks = _ClosedSentinel("webhooks")  # type: ignore[assignment]
        self.ip_check = _ClosedSentinel("ip_check")  # type: ignore[assignment]

    async def __aenter__(self) -> AsyncProxyJamClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()
