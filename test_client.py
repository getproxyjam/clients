"""Smoke tests for the ProxyJam SDK (proxyjam.py, and the `client` alias).

They use `httpx.MockTransport` (no `respx` dep). The test runner is:

    pytest -v

The proxy self-check, the IP check, the async resources and the transport's
edge cases live in their own files next to this one.
"""

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from proxyjam import (
    AsyncCatalogResource,
    AsyncOrdersResource,
    AsyncProxiesResource,
    AsyncProxyJamClient,
    AsyncWalletsResource,
    AsyncWebhooksResource,
    AuthenticationError,
    Catalog,
    CatalogResource,
    ConflictError,
    MobileProxy,
    NotFoundError,
    OfferLocation,
    Order,
    OrderList,
    OrdersResource,
    ProxiesResource,
    Proxy,
    ProxyJamAPIError,
    ProxyJamClient,
    ProxyJamConnectionError,
    ProxyJamError,
    ProxyJamTimeoutError,
    ProxyJamTransportError,
    ProxyOffer,
    RateLimitError,
    ServerError,
    TrafficUsage,
    TrafficUsagePoint,
    TrafficUsageSummary,
    Transaction,
    TransactionList,
    ValidationError,
    WalletBalance,
    WalletsResource,
    WebhookEndpoint,
    WebhookEndpointWithSecret,
    WebhookList,
    WebhooksResource,
    WebhookTestResult,
    _AsyncTransport,  # type: ignore[attr-defined]
    _Transport,  # type: ignore[attr-defined]
)
from proxyjam import PermissionError as ProxyJamPermissionError


def test_test_rig_works() -> None:
    assert True


class TestExceptions:
    def test_api_error_holds_status_and_metadata(self) -> None:
        exc = ProxyJamAPIError(
            "boom",
            status_code=400,
            code="bad_request",
            request_id="req_1",
            response_body={"detail": "boom"},
        )
        assert isinstance(exc, ProxyJamError)
        assert exc.status_code == 400
        assert exc.code == "bad_request"
        assert exc.request_id == "req_1"
        assert exc.response_body == {"detail": "boom"}
        assert str(exc) == "boom"

    def test_subclass_hierarchy(self) -> None:
        for cls in (
            AuthenticationError,
            ProxyJamPermissionError,
            NotFoundError,
            ConflictError,
            ValidationError,
            RateLimitError,
            ServerError,
        ):
            assert issubclass(cls, ProxyJamAPIError)
            assert issubclass(cls, ProxyJamError)

    def test_rate_limit_error_retry_after(self) -> None:
        exc = RateLimitError("slow down", status_code=429, retry_after=12.5)
        assert exc.retry_after == 12.5
        assert exc.status_code == 429

    def test_transport_hierarchy(self) -> None:
        assert issubclass(ProxyJamTimeoutError, ProxyJamTransportError)
        assert issubclass(ProxyJamConnectionError, ProxyJamTransportError)
        assert issubclass(ProxyJamTransportError, ProxyJamError)

    def test_api_error_optional_kwargs_default_to_none(self) -> None:
        exc = ProxyJamAPIError("msg", status_code=500)
        assert exc.code is None
        assert exc.request_id is None
        assert exc.response_body is None


def _mock_client(handler: "callable[[httpx.Request], httpx.Response]") -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class TestSyncTransport:
    def test_sends_api_key_and_user_agent(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["x_api_key"] = request.headers.get("X-API-Key", "")
            seen["ua"] = request.headers.get("User-Agent", "")
            seen["accept"] = request.headers.get("Accept", "")
            return httpx.Response(200, json={"ok": True})

        t = _Transport(
            api_key="pj_test",
            base_url="https://api.test/sdk/v1",
            user_agent="proxyjam-python/0.0.1",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        assert t.request("GET", "/ping") == {"ok": True}
        assert seen["x_api_key"] == "pj_test"
        assert seen["ua"] == "proxyjam-python/0.0.1"
        assert seen["accept"] == "application/json"

    def test_passes_idempotency_key_header(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["idempotency"] = request.headers.get("Idempotency-Key", "")
            return httpx.Response(200, json={})

        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        t.request("POST", "/orders", json={"x": 1}, idempotency_key="key-abc")
        assert seen["idempotency"] == "key-abc"

    def test_204_returns_none(self) -> None:
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(lambda r: httpx.Response(204)),
        )
        assert t.request("DELETE", "/x") is None

    @pytest.mark.parametrize(
        "status,exc_name",
        [
            (401, "AuthenticationError"),
            (403, "PermissionError"),
            (404, "NotFoundError"),
            (409, "ConflictError"),
            (400, "ValidationError"),
            (422, "ValidationError"),
            (500, "ServerError"),
            (502, "ServerError"),
            (418, "ProxyJamAPIError"),  # fallback for uncommon 4xx
        ],
    )
    def test_status_codes_map_to_typed_exceptions(
        self,
        status: int,
        exc_name: str,
    ) -> None:
        import client as cc

        exc_cls = getattr(cc, exc_name)
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(status, json={"detail": "boom"}),
            ),
        )
        with pytest.raises(exc_cls) as ei:
            t.request("GET", "/x")
        assert ei.value.status_code == status
        assert "boom" in str(ei.value)

    def test_429_parses_retry_after_numeric(self) -> None:
        from proxyjam import RateLimitError

        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(
                    429,
                    headers={"Retry-After": "7"},
                    json={"detail": "slow"},
                ),
            ),
        )
        with pytest.raises(RateLimitError) as ei:
            t.request("GET", "/x")
        assert ei.value.retry_after == 7.0
        assert ei.value.status_code == 429

    def test_429_without_retry_after(self) -> None:
        from proxyjam import RateLimitError

        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(lambda r: httpx.Response(429, json={})),
        )
        with pytest.raises(RateLimitError) as ei:
            t.request("GET", "/x")
        assert ei.value.retry_after is None

    def test_request_id_extracted_from_x_request_id(self) -> None:
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(
                    500,
                    headers={"X-Request-ID": "req-123"},
                    json={"detail": "x"},
                ),
            ),
        )
        with pytest.raises(ProxyJamAPIError) as ei:
            t.request("GET", "/x")
        assert ei.value.request_id == "req-123"

    def test_request_id_fallback_correlation_id(self) -> None:
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(
                    500,
                    headers={"X-Correlation-ID": "cor-9"},
                    json={"detail": "x"},
                ),
            ),
        )
        with pytest.raises(ProxyJamAPIError) as ei:
            t.request("GET", "/x")
        assert ei.value.request_id == "cor-9"

    def test_api_error_envelope_gives_code_and_message(self) -> None:
        envelope = {
            "error": {
                "code": "INSUFFICIENT_FUNDS",
                "message": "Not enough balance",
                "details": {"required": 0.1, "available": 0.0},
                "request_id": "req-1",
            }
        }
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(lambda r: httpx.Response(409, json=envelope)),
        )
        with pytest.raises(ConflictError) as ei:
            t.request("GET", "/x")
        assert ei.value.code == "INSUFFICIENT_FUNDS"
        assert str(ei.value) == "Not enough balance"
        assert ei.value.response_body == envelope

    @pytest.mark.parametrize(
        "error",
        [{"code": 7}, {}],
        ids=["code-not-a-string", "no-message"],
    )
    def test_api_error_envelope_without_usable_fields(
        self, error: dict[str, Any]
    ) -> None:
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(404, json={"error": error})
            ),
        )
        with pytest.raises(NotFoundError) as ei:
            t.request("GET", "/x")
        assert ei.value.code is None
        assert str(ei.value) == "HTTP 404"

    def test_non_json_error_body_kept_as_str(self) -> None:
        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(
                lambda r: httpx.Response(
                    500,
                    headers={"Content-Type": "text/plain"},
                    text="oops",
                ),
            ),
        )
        with pytest.raises(ProxyJamAPIError) as ei:
            t.request("GET", "/x")
        assert ei.value.response_body == "oops"

    def test_timeout_wraps_to_ProxyJamTimeoutError(self) -> None:
        from proxyjam import ProxyJamTimeoutError

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        with pytest.raises(ProxyJamTimeoutError):
            t.request("GET", "/x")

    def test_connection_error_wraps_to_ProxyJamConnectionError(self) -> None:
        from proxyjam import ProxyJamConnectionError

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("nope")

        t = _Transport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        with pytest.raises(ProxyJamConnectionError):
            t.request("GET", "/x")

    def test_query_params_passed_through(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={})

        t = _Transport(
            api_key="pj",
            base_url="https://api.test/v1",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        t.request("GET", "/orders", params={"limit": 10, "offset": 20})
        assert "limit=10" in seen["url"]
        assert "offset=20" in seen["url"]

    def test_base_url_trailing_slash_stripped(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={})

        t = _Transport(
            api_key="pj",
            base_url="https://api.test/v1/",
            user_agent="",
            default_headers=None,
            http_client=_mock_client(handler),
        )
        t.request("GET", "/orders")
        assert seen["url"] == "https://api.test/v1/orders"


def _mock_async_client(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
class TestAsyncTransport:
    async def test_sends_api_key_header(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["x_api_key"] = request.headers.get("X-API-Key", "")
            return httpx.Response(200, json={"ok": True})

        t = _AsyncTransport(
            api_key="pj_async",
            base_url="https://api.test",
            user_agent="ua/1",
            default_headers=None,
            http_client=_mock_async_client(handler),
        )
        assert await t.request("GET", "/ping") == {"ok": True}
        assert seen["x_api_key"] == "pj_async"

    async def test_status_maps_to_typed_exception(self) -> None:
        from proxyjam import NotFoundError

        t = _AsyncTransport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_async_client(
                lambda r: httpx.Response(404, json={"detail": "missing"}),
            ),
        )
        with pytest.raises(NotFoundError) as ei:
            await t.request("GET", "/orders/1")
        assert ei.value.status_code == 404
        assert "missing" in str(ei.value)

    async def test_timeout_wraps(self) -> None:
        from proxyjam import ProxyJamTimeoutError

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = _AsyncTransport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_async_client(handler),
        )
        with pytest.raises(ProxyJamTimeoutError):
            await t.request("GET", "/x")

    async def test_204_returns_none(self) -> None:
        t = _AsyncTransport(
            api_key="pj",
            base_url="https://api.test",
            user_agent="",
            default_headers=None,
            http_client=_mock_async_client(lambda r: httpx.Response(204)),
        )
        assert await t.request("DELETE", "/x") is None


class TestDataclasses:
    def test_order_from_dict_minimal(self) -> None:
        data = {
            "id": "ord_1",
            "status": "paid",
            "total_usd": 5.0,
            "total_amount": "5.00",
            "currency": "USD",
            "quantity": 2,
            "proxy_type": "datacenter",
            "ip_version": "ipv4",
            "protocol": "HTTP",
            "country": "US",
            "period_days": 30,
            "auto_renew": True,
            "whitelisted_ips": ["1.2.3.4"],
        }
        o = Order.from_dict(data)
        assert o.id == "ord_1"
        assert o.status == "paid"
        assert o.total_amount == "5.00"
        assert o.auto_renew is True
        assert o.whitelisted_ips == ["1.2.3.4"]
        assert o.created_at is None
        # Unknown fields land in raw
        assert "id" in o.raw or o.raw == data

    def test_order_handles_null_id_for_batch(self) -> None:
        data = {
            "id": None,
            "order_batch_id": "batch-uuid",
            "status": "pending",
            "total_usd": 0.0,
            "total_amount": "0",
            "currency": "STAR",
            "quantity": 1,
            "proxy_type": "x",
            "ip_version": "ipv4",
            "protocol": "HTTP",
            "country": "US",
            "period_days": 30,
            "auto_renew": False,
        }
        o = Order.from_dict(data)
        assert o.id is None
        assert o.order_batch_id == "batch-uuid"

    def test_order_parses_iso_datetime_with_offset(self) -> None:
        data = {
            "id": "x",
            "status": "paid",
            "total_usd": 0.0,
            "total_amount": "0",
            "currency": "USD",
            "quantity": 1,
            "proxy_type": "x",
            "ip_version": "ipv4",
            "protocol": "HTTP",
            "country": "US",
            "period_days": 30,
            "auto_renew": False,
            "created_at": "2026-05-25T10:00:00+00:00",
        }
        o = Order.from_dict(data)
        assert o.created_at == datetime(2026, 5, 25, 10, 0, 0, tzinfo=UTC)

    def test_order_list_from_dict(self) -> None:
        payload = {
            "orders": [
                {
                    "id": "ord_1",
                    "status": "paid",
                    "total_usd": 1.0,
                    "total_amount": "1",
                    "currency": "USD",
                    "quantity": 1,
                    "proxy_type": "x",
                    "ip_version": "ipv4",
                    "protocol": "HTTP",
                    "country": "US",
                    "period_days": 30,
                    "auto_renew": False,
                },
            ],
            "total": 1,
        }
        ol = OrderList.from_dict(payload)
        assert len(ol.orders) == 1
        assert ol.orders[0].id == "ord_1"
        assert ol.total == 1

    def test_proxy_from_dict(self) -> None:
        data = {
            "order_id": "ord_1",
            "id": "px_1",
            "host": "1.2.3.4",
            "port": 8080,
            "username": "u",
            "password": "p",
            "protocol": "HTTP",
            "status": "active",
            "expires_at": "2026-12-31T23:59:59+00:00",
            "whitelisted_ips": [],
            "bandwidth_total_gb": 10.0,
            "bandwidth_used_gb": 2.5,
        }
        p = Proxy.from_dict(data)
        assert p.order_id == "ord_1"
        assert p.host == "1.2.3.4"
        assert p.expires_at == datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
        assert p.bandwidth_used_gb == 2.5

    def test_mobile_proxy_from_dict_parses_all_fields(self) -> None:
        data = {
            "type": "mobile",
            "id": "ord_m1",
            "status": "active",
            "auto_renew": True,
            "expires_at": "2026-12-31T23:59:59+00:00",
            "host": "gw.example.com",
            "port": 24534,
            "username": "pj_abc",
            "password": "secret",
            "current_ip": "203.0.113.10",
            "signature": "android",
            "tags": ["scrape", "prod"],
            "whitelisted_ips": ["1.2.3.4"],
        }
        m = MobileProxy.from_dict(data)
        assert m.type == "mobile"
        assert m.id == "ord_m1"
        assert m.status == "active"
        assert m.auto_renew is True
        assert m.expires_at == datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
        assert m.host == "gw.example.com"
        assert m.port == 24534
        assert m.current_ip == "203.0.113.10"
        assert m.signature == "android"
        assert m.tags == ["scrape", "prod"]
        assert m.whitelisted_ips == ["1.2.3.4"]
        # raw preserves the full upstream payload for forward-compat
        assert m.raw["type"] == "mobile"

    def test_mobile_proxy_from_dict_handles_missing_optionals(self) -> None:
        """All upstream-fetched fields (host/port/current_ip/signature/...)
        may be None when the provider has not reported them yet (e.g.
        immediately after provisioning before the modem connects). Only
        id/status/auto_renew/expires_at are required."""
        data = {
            "id": "ord_m2",
            "status": "pending",
            "auto_renew": False,
            "expires_at": "2026-12-31T23:59:59+00:00",
        }
        m = MobileProxy.from_dict(data)
        assert m.type == "mobile"
        assert m.host is None
        assert m.port is None
        assert m.current_ip is None
        assert m.signature is None
        assert m.tags == []
        assert m.whitelisted_ips == []

    def test_traffic_usage_with_nested_summary_and_points(self) -> None:
        data = {
            "period": "day",
            "from_at": "2026-05-25T00:00:00+00:00",
            "to_at": "2026-05-25T23:59:59+00:00",
            "summary": {"total_used_gb": 5.5, "avg_per_period_gb": 0.23},
            "points": [
                {
                    "timestamp": "2026-05-25T01:00:00+00:00",
                    "used_delta_gb": 0.1,
                    "used_total_gb": 0.1,
                    "total_limit_gb": 100.0,
                },
            ],
        }
        t = TrafficUsage.from_dict(data)
        assert t.period == "day"
        assert isinstance(t.summary, TrafficUsageSummary)
        assert t.summary.total_used_gb == 5.5
        assert len(t.points) == 1
        assert isinstance(t.points[0], TrafficUsagePoint)
        assert t.points[0].used_total_gb == 0.1

    def test_wallet_balance_from_dict(self) -> None:
        data = {"balance": "12.50", "currency": "USD", "wallet_id": "w_1"}
        b = WalletBalance.from_dict(data)
        assert b.balance == "12.50"
        assert b.currency == "USD"
        assert b.wallet_id == "w_1"

    def test_transaction_uses_transaction_type_field(self) -> None:
        data = {
            "id": "tx_1",
            "user_id": "u_1",
            "wallet_id": "w_1",
            "amount": "10.00",
            "currency": "USD",
            "transaction_type": "credit",
            "status": "completed",
            "payment_method": "wallet",
            "external_id": None,
            "description": "top-up",
            "metadata": {"src": "manual"},
            "created_at": "2026-05-25T10:00:00+00:00",
            "updated_at": None,
        }
        t = Transaction.from_dict(data)
        assert t.transaction_type == "credit"
        assert t.metadata == {"src": "manual"}
        assert t.payment_method == "wallet"
        assert t.updated_at is None

    def test_transaction_list_from_dict(self) -> None:
        payload = {
            "transactions": [
                {
                    "id": "tx_1",
                    "user_id": "u_1",
                    "wallet_id": "w_1",
                    "amount": "1",
                    "currency": "USD",
                    "transaction_type": "credit",
                    "status": "completed",
                    "payment_method": None,
                    "external_id": None,
                    "description": "x",
                    "metadata": {},
                    "created_at": "2026-05-25T10:00:00+00:00",
                    "updated_at": None,
                },
            ],
            "total": 1,
        }
        tl = TransactionList.from_dict(payload)
        assert len(tl.transactions) == 1
        assert tl.total == 1

    def test_unknown_fields_land_in_raw(self) -> None:
        data = {
            "id": "x",
            "status": "paid",
            "total_usd": 0.0,
            "total_amount": "0",
            "currency": "USD",
            "quantity": 1,
            "proxy_type": "x",
            "ip_version": "ipv4",
            "protocol": "HTTP",
            "country": "US",
            "period_days": 30,
            "auto_renew": False,
            "future_field": "surprise",
        }
        o = Order.from_dict(data)
        assert o.raw["future_field"] == "surprise"


def _make_orders_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> OrdersResource:
    transport = _Transport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_client(handler),
    )
    return OrdersResource(transport)


class TestOrdersResource:
    def test_create_posts_to_orders(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["url"] = str(request.url)
            seen["body"] = json.loads(request.content)
            seen["idempotency"] = request.headers.get("Idempotency-Key")
            return httpx.Response(
                201,
                json=[
                    {
                        "id": "ord_1",
                        "status": "paid",
                        "total_usd": 5.0,
                        "total_amount": "5.00",
                        "currency": "USD",
                        "quantity": 1,
                        "proxy_type": "dc",
                        "ip_version": "ipv4",
                        "protocol": "HTTP",
                        "country": "US",
                        "period_days": 30,
                        "auto_renew": False,
                    },
                ],
            )

        r = _make_orders_resource(handler)
        orders = r.create(
            offer_id=42,
            quantity=1,
            period_days=30,
            payment_method="wallet",
            promo_code="SUMMER",
            auto_renew=False,
            idempotency_key="key-1",
        )
        assert seen["method"] == "POST"
        assert seen["url"].endswith("/orders")
        assert seen["body"] == {
            "offer_id": 42,
            "quantity": 1,
            "period_days": 30,
            "payment_method": "wallet",
            "promo_code": "SUMMER",
            "auto_renew": False,
            # The backend reads the idempotency key from the JSON body
            # (ProxyOrderRequest.idempotency_key), not just from the
            # Idempotency-Key header — see _build_create_order_body.
            "idempotency_key": "key-1",
        }
        assert seen["idempotency"] == "key-1"
        assert len(orders) == 1
        assert orders[0].id == "ord_1"

    def test_create_omits_none_fields(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(201, json=[])

        r = _make_orders_resource(handler)
        r.create(offer_id=1, payment_method="wallet")
        # period_days is omitted (default None) — the server defaults it to the
        # 30-day option. Sending an explicit 30 would 422 a tarification_index
        # that points at a non-30-day option.
        assert seen["body"] == {
            "offer_id": 1,
            "quantity": 1,
            "payment_method": "wallet",
            "auto_renew": False,
        }

    def test_create_with_index_omits_period_days(self) -> None:
        """Regression: the wrapper must NOT force period_days=30 when a
        tarification_index is given, or every non-30-day option 422s."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(201, json=[])

        r = _make_orders_resource(handler)
        r.create(offer_id=7, payment_method="wallet", tarification_index=3)
        assert "period_days" not in seen["body"]
        assert seen["body"]["tarification_index"] == 3

    def test_create_includes_tarification_index_when_provided(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(201, json=[])

        r = _make_orders_resource(handler)
        r.create(
            offer_id=7,
            payment_method="wallet",
            tarification_index=2,
            payment_currency="USD",
        )
        assert seen["body"]["tarification_index"] == 2
        assert seen["body"]["payment_currency"] == "USD"

    def test_list_passes_limit_offset(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"orders": [], "total": 0})

        r = _make_orders_resource(handler)
        ol = r.list(limit=10, offset=20)
        assert "limit=10" in seen["url"]
        assert "offset=20" in seen["url"]
        assert ol.total == 0

    def test_get_returns_single_order(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/ord_1")
            return httpx.Response(
                200,
                json={
                    "id": "ord_1",
                    "status": "paid",
                    "total_usd": 0.0,
                    "total_amount": "0",
                    "currency": "USD",
                    "quantity": 1,
                    "proxy_type": "x",
                    "ip_version": "ipv4",
                    "protocol": "HTTP",
                    "country": "US",
                    "period_days": 30,
                    "auto_renew": False,
                },
            )

        r = _make_orders_resource(handler)
        o = r.get("ord_1")
        assert isinstance(o, Order)
        assert o.id == "ord_1"

    def test_get_returns_mobile_proxy_when_type_is_mobile(self) -> None:
        """The backend signals a mobile order with ``type: "mobile"``; the
        SDK must dispatch to MobileProxy instead of Order so callers get a
        live-snapshot shape (current_ip / signature / tags)."""

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/ord_m1")
            return httpx.Response(
                200,
                json={
                    "type": "mobile",
                    "id": "ord_m1",
                    "status": "active",
                    "auto_renew": True,
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "host": "gw.example.com",
                    "port": 24534,
                    "username": "pj_abc",
                    "password": "secret",
                    "current_ip": "203.0.113.10",
                    "signature": "android",
                    "tags": ["scrape"],
                    "whitelisted_ips": [],
                },
            )

        r = _make_orders_resource(handler)
        result = r.get("ord_m1")
        assert isinstance(result, MobileProxy)
        assert result.id == "ord_m1"
        assert result.signature == "android"
        assert result.tags == ["scrape"]

    def test_set_auto_renew_returns_proxy(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            assert request.url.path.endswith("/orders/ord_1/auto-renew")
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "active",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "auto_renew": True,
                    "whitelisted_ips": [],
                },
            )

        r = _make_orders_resource(handler)
        p = r.set_auto_renew("ord_1", True)
        assert seen["body"] == {"enabled": True}
        assert isinstance(p, Proxy)
        assert p.auto_renew is True

    def test_set_auto_renew_returns_mobile_proxy_when_type_is_mobile(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            assert request.url.path.endswith("/orders/ord_m1/auto-renew")
            return httpx.Response(
                200,
                json={
                    "type": "mobile",
                    "id": "ord_m1",
                    "status": "active",
                    "auto_renew": False,
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "host": "gw.example.com",
                    "port": 24534,
                    "username": "pj_abc",
                    "password": "secret",
                    "tags": ["mobile"],
                    "whitelisted_ips": [],
                },
            )

        r = _make_orders_resource(handler)
        result = r.set_auto_renew("ord_m1", False)
        assert seen["body"] == {"enabled": False}
        assert isinstance(result, MobileProxy)
        assert result.auto_renew is False
        assert result.tags == ["mobile"]

    def test_extend_uses_months_field(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "active",
                    "expires_at": "2027-12-31T23:59:59+00:00",
                },
            )

        r = _make_orders_resource(handler)
        r.extend("ord_1", months=6)
        assert seen["body"] == {"months": 6}

    def test_extend_forwards_index_and_payment_currency(self) -> None:
        """Mobile/Stars extends must be reachable via the SDK: the wrapper
        forwards tarification_index and payment_currency, and dispatches a
        mobile response to MobileProxy."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "type": "mobile",
                    "order_id": "ord_1",
                    "id": "px_1",
                    "status": "active",
                    "auto_renew": False,
                    "expires_at": "2027-12-31T23:59:59+00:00",
                    "host": "gw.example.com",
                    "port": 24534,
                    "username": "pj_abc",
                    "password": "secret",
                    "protocol": "HTTP",
                },
            )

        r = _make_orders_resource(handler)
        result = r.extend("ord_1", tarification_index=2, payment_currency="STAR")
        assert seen["body"] == {"tarification_index": 2, "payment_currency": "STAR"}
        assert isinstance(result, MobileProxy)

    def test_buy_bandwidth_uses_bandwidth_gb_field(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "active",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                },
            )

        r = _make_orders_resource(handler)
        r.buy_bandwidth("ord_1", gigabytes=100)
        assert seen["body"] == {"bandwidth_gb": 100}

    def test_traffic_usage(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/ord_1/traffic-usage")
            return httpx.Response(
                200,
                json={
                    "period": "day",
                    "from_at": "2026-05-25T00:00:00+00:00",
                    "to_at": "2026-05-25T23:59:59+00:00",
                    "summary": {"total_used_gb": 1.0, "avg_per_period_gb": 0.1},
                    "points": [],
                },
            )

        r = _make_orders_resource(handler)
        t = r.traffic_usage("ord_1")
        assert t.period == "day"

    def test_traffic_summary(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/traffic-usage/summary")
            return httpx.Response(
                200,
                json={
                    "period": "month",
                    "from_at": "2026-05-01T00:00:00+00:00",
                    "to_at": "2026-05-31T23:59:59+00:00",
                    "summary": {"total_used_gb": 30.0, "avg_per_period_gb": 1.0},
                    "points": [],
                },
            )

        r = _make_orders_resource(handler)
        t = r.traffic_summary()
        assert t.summary.total_used_gb == 30.0


def _make_async_orders_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> AsyncOrdersResource:
    transport = _AsyncTransport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )
    return AsyncOrdersResource(transport)


@pytest.mark.asyncio
class TestAsyncOrdersResource:
    async def test_create(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                201,
                json=[
                    {
                        "id": "ord_1",
                        "status": "paid",
                        "total_usd": 0.0,
                        "total_amount": "0",
                        "currency": "USD",
                        "quantity": 1,
                        "proxy_type": "x",
                        "ip_version": "ipv4",
                        "protocol": "HTTP",
                        "country": "US",
                        "period_days": 30,
                        "auto_renew": False,
                    },
                ],
            )

        r = _make_async_orders_resource(handler)
        orders = await r.create(offer_id=1, payment_method="wallet")
        assert orders[0].id == "ord_1"
        assert seen["body"]["offer_id"] == 1

    async def test_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"orders": [], "total": 0})

        r = _make_async_orders_resource(handler)
        ol = await r.list()
        assert ol.total == 0

    async def test_get(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "ord_1",
                    "status": "paid",
                    "total_usd": 0.0,
                    "total_amount": "0",
                    "currency": "USD",
                    "quantity": 1,
                    "proxy_type": "x",
                    "ip_version": "ipv4",
                    "protocol": "HTTP",
                    "country": "US",
                    "period_days": 30,
                    "auto_renew": False,
                },
            )

        r = _make_async_orders_resource(handler)
        o = await r.get("ord_1")
        assert isinstance(o, Order)
        assert o.id == "ord_1"

    async def test_get_returns_mobile_proxy_when_type_is_mobile(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "type": "mobile",
                    "id": "ord_m1",
                    "status": "active",
                    "auto_renew": True,
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "host": "gw.example.com",
                    "port": 24534,
                    "tags": ["scrape"],
                },
            )

        r = _make_async_orders_resource(handler)
        result = await r.get("ord_m1")
        assert isinstance(result, MobileProxy)
        assert result.tags == ["scrape"]

    async def test_set_auto_renew_returns_mobile_proxy_when_type_is_mobile(
        self,
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "type": "mobile",
                    "id": "ord_m1",
                    "status": "active",
                    "auto_renew": False,
                    "expires_at": "2026-12-31T23:59:59+00:00",
                },
            )

        r = _make_async_orders_resource(handler)
        result = await r.set_auto_renew("ord_m1", False)
        assert isinstance(result, MobileProxy)
        assert result.auto_renew is False


def _make_proxies_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> ProxiesResource:
    transport = _Transport(
        api_key="pj",
        base_url="https://api.test/sdk/v1",
        user_agent="",
        default_headers=None,
        http_client=_mock_client(handler),
    )
    return ProxiesResource(transport)


def _mobile_proxy_json(order_id: str = "ord_1") -> dict[str, Any]:
    """Sample PublicMobileProxyOrderResponse body — used by every mobile
    proxy-resource handler that expects MobileProxy.from_dict to succeed."""
    return {
        "type": "mobile",
        "id": order_id,
        "status": "active",
        "auto_renew": True,
        "expires_at": "2026-12-31T23:59:59+00:00",
        "host": "gw.example.com",
        "port": 24534,
        "username": "pj_abc",
        "password": "secret",
        "current_ip": "203.0.113.10",
        "signature": "android",
        "tags": ["scrape"],
        "whitelisted_ips": [],
    }


class TestProxiesResource:
    def test_reset_ip(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path.endswith("/orders/ord_1/reset")
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        result = r.reset_ip("ord_1")
        assert isinstance(result, MobileProxy)
        assert result.id == "ord_1"
        assert result.current_ip == "203.0.113.10"

    def test_rotate_credentials_sends_ips_and_passwords(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        result = r.rotate_credentials(
            "ord_1",
            ips=["1.1.1.1"],
            passwords=[{"login": "u", "password": "p"}],
        )
        assert seen["body"] == {
            "ips": ["1.1.1.1"],
            "passwords": [{"login": "u", "password": "p"}],
        }
        assert isinstance(result, MobileProxy)

    def test_rotate_credentials_omits_none(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        r.rotate_credentials("ord_1", ips=["1.1.1.1"])
        assert seen["body"] == {"ips": ["1.1.1.1"]}

    def test_rotate_credentials_with_no_arguments_asks_for_a_new_password(
        self,
    ) -> None:
        # The API reads an empty body as "issue a new random password".
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        result = r.rotate_credentials("ord_1")
        assert seen["body"] == {}
        assert isinstance(result, MobileProxy)

    def test_rotate_signature(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        result = r.rotate_signature("ord_1", "linux")
        assert seen["body"] == {"signature": "linux"}
        assert isinstance(result, MobileProxy)

    def test_set_tags(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_proxies_resource(handler)
        result = r.set_tags("ord_1", ["mobile", "test"])
        assert seen["body"] == {"tags": ["mobile", "test"]}
        assert isinstance(result, MobileProxy)

    def test_release_uses_post(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path.endswith("/orders/ord_1/release")
            return httpx.Response(
                200,
                json={**_mobile_proxy_json(), "status": "cancelled"},
            )

        r = _make_proxies_resource(handler)
        result = r.release("ord_1")
        assert isinstance(result, MobileProxy)
        assert result.status == "cancelled"

    def test_set_whitelist_returns_proxy(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "active",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "whitelisted_ips": ["1.2.3.4"],
                },
            )

        r = _make_proxies_resource(handler)
        p = r.set_whitelist("ord_1", ["1.2.3.4"])
        assert seen["method"] == "PUT"
        assert seen["body"] == {"whitelisted_ips": ["1.2.3.4"]}
        assert p.whitelisted_ips == ["1.2.3.4"]

    def test_change_protocol_field_name_is_new_type(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "SOCKS5",
                    "status": "active",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                },
            )

        r = _make_proxies_resource(handler)
        p = r.change_protocol("ord_1", "SOCKS5")
        assert seen["body"] == {"new_type": "SOCKS5"}
        assert p.protocol == "SOCKS5"

    def test_sync_returns_proxy(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "1.1.1.1",
                    "port": 1080,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "active",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                },
            )

        r = _make_proxies_resource(handler)
        p = r.sync("ord_1")
        assert p.id == "px_1"

    def test_signatures_returns_list_of_str(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/mobile-signatures")
            return httpx.Response(200, json=["linux", "windows", "android"])

        r = _make_proxies_resource(handler)
        assert r.signatures() == ["linux", "windows", "android"]


def _make_async_proxies_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> AsyncProxiesResource:
    transport = _AsyncTransport(
        api_key="pj",
        base_url="https://api.test/sdk/v1",
        user_agent="",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )
    return AsyncProxiesResource(transport)


@pytest.mark.asyncio
class TestAsyncProxiesResource:
    async def test_set_whitelist(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "order_id": "ord_1",
                    "id": "px_1",
                    "host": "h",
                    "port": 1,
                    "username": "u",
                    "password": "p",
                    "protocol": "HTTP",
                    "status": "ok",
                    "expires_at": "2026-12-31T23:59:59+00:00",
                    "whitelisted_ips": ["9.9.9.9"],
                },
            )

        r = _make_async_proxies_resource(handler)
        p = await r.set_whitelist("ord_1", ["9.9.9.9"])
        assert p.whitelisted_ips == ["9.9.9.9"]

    async def test_signatures(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=["s1"])

        r = _make_async_proxies_resource(handler)
        assert await r.signatures() == ["s1"]

    async def test_reset_ip_returns_mobile_proxy(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/orders/ord_1/reset")
            return httpx.Response(200, json=_mobile_proxy_json())

        r = _make_async_proxies_resource(handler)
        result = await r.reset_ip("ord_1")
        assert isinstance(result, MobileProxy)
        assert result.current_ip == "203.0.113.10"

    async def test_release_returns_mobile_proxy(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path.endswith("/orders/ord_1/release")
            return httpx.Response(
                200,
                json={**_mobile_proxy_json(), "status": "cancelled"},
            )

        r = _make_async_proxies_resource(handler)
        result = await r.release("ord_1")
        assert isinstance(result, MobileProxy)
        assert result.status == "cancelled"


def _make_wallets_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> WalletsResource:
    transport = _Transport(
        api_key="pj",
        base_url="https://api.test/sdk/v1",
        user_agent="",
        default_headers=None,
        http_client=_mock_client(handler),
    )
    return WalletsResource(transport)


class TestWalletsResource:
    def test_list_returns_list_of_balances(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/wallets")
            return httpx.Response(
                200,
                json={
                    "wallets": [
                        {"balance": "10.00", "currency": "USD", "wallet_id": "w_1"},
                        {"balance": "5", "currency": "STAR", "wallet_id": "w_2"},
                    ],
                },
            )

        r = _make_wallets_resource(handler)
        wl = r.list()
        assert isinstance(wl, list)
        assert len(wl) == 2
        assert wl[0].currency == "USD"
        assert wl[1].balance == "5"

    def test_get_balance(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/wallets/USD/balance")
            return httpx.Response(
                200,
                json={
                    "balance": "100.00",
                    "currency": "USD",
                    "wallet_id": "w_1",
                },
            )

        r = _make_wallets_resource(handler)
        b = r.get_balance("USD")
        assert b.balance == "100.00"

    def test_transactions_passes_pagination(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"transactions": [], "total": 0})

        r = _make_wallets_resource(handler)
        tl = r.transactions("USD", limit=25, offset=50)
        assert "limit=25" in seen["url"]
        assert "offset=50" in seen["url"]
        assert "/wallets/USD/transactions" in seen["url"]
        assert tl.total == 0

    def test_get_transaction(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/wallet/transactions/tx_1")
            return httpx.Response(
                200,
                json={
                    "id": "tx_1",
                    "user_id": "u",
                    "wallet_id": "w_1",
                    "amount": "1.00",
                    "currency": "USD",
                    "transaction_type": "credit",
                    "status": "completed",
                    "payment_method": None,
                    "external_id": None,
                    "description": "x",
                    "metadata": {},
                    "created_at": "2026-05-25T10:00:00+00:00",
                    "updated_at": None,
                },
            )

        r = _make_wallets_resource(handler)
        t = r.get_transaction("tx_1")
        assert t.id == "tx_1"


def _make_async_wallets_resource(
    handler: "callable[[httpx.Request], httpx.Response]",
) -> AsyncWalletsResource:
    transport = _AsyncTransport(
        api_key="pj",
        base_url="https://api.test/sdk/v1",
        user_agent="",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )
    return AsyncWalletsResource(transport)


@pytest.mark.asyncio
class TestAsyncWalletsResource:
    async def test_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"wallets": []})

        r = _make_async_wallets_resource(handler)
        assert await r.list() == []

    async def test_get_balance(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "balance": "1.00",
                    "currency": "USD",
                    "wallet_id": "w_1",
                },
            )

        r = _make_async_wallets_resource(handler)
        b = await r.get_balance("USD")
        assert b.balance == "1.00"


class TestProxyJamClient:
    def test_empty_api_key_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            ProxyJamClient(api_key="")
        with pytest.raises(ValueError):
            ProxyJamClient(api_key="   ")

    def test_default_base_url_is_normalised(self) -> None:
        c = ProxyJamClient(api_key="pj", base_url="https://api.test/sdk/v1/")
        try:
            assert c._base_url == "https://api.test/sdk/v1"
        finally:
            c.close()

    def test_exposes_resource_namespaces(self) -> None:
        c = ProxyJamClient(api_key="pj")
        try:
            from proxyjam import OrdersResource, ProxiesResource, WalletsResource

            assert isinstance(c.orders, OrdersResource)
            assert isinstance(c.proxies, ProxiesResource)
            assert isinstance(c.wallets, WalletsResource)
        finally:
            c.close()

    def test_context_manager_closes_internal_client(self) -> None:
        with ProxyJamClient(api_key="pj") as c:
            assert c._closed is False
        assert c._closed is True

    def test_double_close_is_noop(self) -> None:
        c = ProxyJamClient(api_key="pj")
        c.close()
        c.close()  # must not raise

    def test_method_after_close_raises(self) -> None:
        c = ProxyJamClient(api_key="pj")
        c.close()
        with pytest.raises(ProxyJamError):
            c.orders.list()

    def test_injected_http_client_is_not_closed(self) -> None:
        seen: dict[str, bool] = {"closed": False}

        class TrackingClient(httpx.Client):
            def close(self) -> None:  # type: ignore[override]
                seen["closed"] = True
                super().close()

        injected = TrackingClient(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"orders": [], "total": 0}),
            )
        )
        with ProxyJamClient(api_key="pj", http_client=injected) as c:
            c.orders.list()
        assert seen["closed"] is False
        injected.close()  # cleanup

    def test_default_headers_pass_through(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["custom"] = request.headers.get("X-Custom", "")
            return httpx.Response(200, json={"orders": [], "total": 0})

        injected = httpx.Client(transport=httpx.MockTransport(handler))
        with ProxyJamClient(
            api_key="pj",
            http_client=injected,
            default_headers={"X-Custom": "yes"},
        ) as c:
            c.orders.list()
        assert seen["custom"] == "yes"
        injected.close()


@pytest.mark.asyncio
class TestAsyncProxyJamClient:
    async def test_async_context_manager_closes(self) -> None:
        async with AsyncProxyJamClient(api_key="pj") as c:
            assert c._closed is False
        assert c._closed is True

    async def test_exposes_async_resources(self) -> None:
        c = AsyncProxyJamClient(api_key="pj")
        try:
            assert isinstance(c.orders, AsyncOrdersResource)
            assert isinstance(c.proxies, AsyncProxiesResource)
            assert isinstance(c.wallets, AsyncWalletsResource)
        finally:
            await c.aclose()

    async def test_method_after_aclose_raises(self) -> None:
        c = AsyncProxyJamClient(api_key="pj")
        await c.aclose()
        with pytest.raises(ProxyJamError):
            await c.orders.list()

    async def test_injected_async_client_is_not_closed(self) -> None:
        seen: dict[str, bool] = {"closed": False}

        class TrackingAsyncClient(httpx.AsyncClient):
            async def aclose(self) -> None:  # type: ignore[override]
                seen["closed"] = True
                await super().aclose()

        injected = TrackingAsyncClient(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"orders": [], "total": 0}),
            )
        )
        async with AsyncProxyJamClient(api_key="pj", http_client=injected) as c:
            await c.orders.list()
        assert seen["closed"] is False
        await injected.aclose()

    async def test_empty_api_key_raises(self) -> None:
        with pytest.raises(ValueError):
            AsyncProxyJamClient(api_key="")


class TestFromEnv:
    def test_from_env_reads_env_var(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("PROXYJAM_API_KEY", "pj_from_env_123")
        c = ProxyJamClient.from_env()
        try:
            assert c._api_key == "pj_from_env_123"
        finally:
            c.close()

    def test_from_env_raises_when_unset(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("PROXYJAM_API_KEY", raising=False)
        with pytest.raises(ValueError):
            ProxyJamClient.from_env()

    def test_from_env_passes_through_kwargs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("PROXYJAM_API_KEY", "pj_x")
        c = ProxyJamClient.from_env(base_url="https://other.test/v1/")
        try:
            assert c._base_url == "https://other.test/v1"
        finally:
            c.close()

    @pytest.mark.asyncio
    async def test_async_from_env(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("PROXYJAM_API_KEY", "pj_async_env")
        c = AsyncProxyJamClient.from_env()
        try:
            assert c._api_key == "pj_async_env"
        finally:
            await c.aclose()


# Every name the 0.1.x package exported. A customer who wrote
# ``from client import X`` for any of these must keep working through the
# alias, so removing one from ``proxyjam.__all__`` is a breaking change.
_NAMES_EXPORTED_BY_0_1_X = frozenset(
    {
        "ProxyJamClient",
        "AsyncProxyJamClient",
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
        "Order",
        "OrderList",
        "Proxy",
        "MobileProxy",
        "TrafficUsage",
        "TrafficUsageSummary",
        "TrafficUsagePoint",
        "WalletBalance",
        "Transaction",
        "TransactionList",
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
        "__version__",
    }
)


class TestPublicSurface:
    def test_every_0_1_x_name_is_still_exported_by_both_modules(self) -> None:
        import client as cc
        import proxyjam

        assert len(_NAMES_EXPORTED_BY_0_1_X) == 45
        for name in sorted(_NAMES_EXPORTED_BY_0_1_X):
            assert hasattr(proxyjam, name), f"proxyjam lost {name}"
            assert hasattr(cc, name), f"the client alias lost {name}"
            assert getattr(cc, name) is getattr(proxyjam, name), name
            if name != "__version__":
                assert name in proxyjam.__all__, f"{name} dropped from __all__"

    def test_public_names_are_in_all(self) -> None:
        import client as cc

        required = {
            "ProxyJamClient",
            "AsyncProxyJamClient",
            "Order",
            "OrderList",
            "Proxy",
            "MobileProxy",
            "TrafficUsage",
            "TrafficUsageSummary",
            "TrafficUsagePoint",
            "WalletBalance",
            "Transaction",
            "TransactionList",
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
            "CatalogResource",
            "AsyncCatalogResource",
            "WebhooksResource",
            "AsyncWebhooksResource",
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
        }
        assert hasattr(cc, "__all__"), "client.py must define __all__"
        assert required.issubset(set(cc.__all__))

    def test_internal_names_not_in_all(self) -> None:
        import client as cc

        for name in (
            "_Transport",
            "_AsyncTransport",
            "_ClosedSentinel",
            "_OrdersBuilder",
            "_raise_for_status",
        ):
            assert name not in cc.__all__


class TestEndToEndSmoke:
    """One scripted flow exercising orders.create → orders.get → wallets.list."""

    def test_typical_flow(self) -> None:
        calls: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            path = request.url.path
            if request.method == "POST" and path.endswith("/orders"):
                return httpx.Response(
                    201,
                    json=[
                        {
                            "id": "ord_smoke",
                            "status": "paid",
                            "total_usd": 5.0,
                            "total_amount": "5.00",
                            "currency": "USD",
                            "quantity": 1,
                            "proxy_type": "dc",
                            "ip_version": "ipv4",
                            "protocol": "HTTP",
                            "country": "US",
                            "period_days": 30,
                            "auto_renew": False,
                        },
                    ],
                )
            if request.method == "GET" and path.endswith("/orders/ord_smoke"):
                return httpx.Response(
                    200,
                    json={
                        "id": "ord_smoke",
                        "status": "provisioned",
                        "total_usd": 5.0,
                        "total_amount": "5.00",
                        "currency": "USD",
                        "quantity": 1,
                        "proxy_type": "dc",
                        "ip_version": "ipv4",
                        "protocol": "HTTP",
                        "country": "US",
                        "period_days": 30,
                        "auto_renew": False,
                        "proxy_host": "5.5.5.5",
                        "proxy_port": 8080,
                    },
                )
            if request.method == "GET" and path.endswith("/wallets"):
                return httpx.Response(
                    200,
                    json={
                        "wallets": [
                            {"balance": "95.00", "currency": "USD", "wallet_id": "w_1"},
                        ]
                    },
                )
            return httpx.Response(404, json={"detail": "unmatched"})

        injected = httpx.Client(transport=httpx.MockTransport(handler))
        with ProxyJamClient(
            api_key="pj_smoke",
            base_url="https://api.test/sdk/v1",
            http_client=injected,
        ) as client:
            created = client.orders.create(offer_id=42, payment_method="wallet")
            order = client.orders.get(created[0].id)  # type: ignore[arg-type]
            balances = client.wallets.list()

        injected.close()
        assert created[0].id == "ord_smoke"
        assert order.status == "provisioned"
        assert order.proxy_host == "5.5.5.5"
        assert balances[0].balance == "95.00"
        assert ("POST", "/sdk/v1/orders") in calls
        assert ("GET", "/sdk/v1/orders/ord_smoke") in calls
        assert ("GET", "/sdk/v1/wallets") in calls


class TestMoneyAsDecimal:
    def test_wallet_balance_as_decimal(self) -> None:
        b = WalletBalance.from_dict(
            {"balance": "12.50", "currency": "USD", "wallet_id": "w_1"},
        )
        from decimal import Decimal

        assert b.as_decimal() == Decimal("12.50")
        assert isinstance(b.as_decimal(), Decimal)

    def test_transaction_amount_as_decimal(self) -> None:
        t = Transaction.from_dict(
            {
                "id": "tx_1",
                "user_id": "u_1",
                "wallet_id": "w_1",
                "amount": "0.10",
                "currency": "USD",
                "transaction_type": "credit",
                "status": "completed",
                "payment_method": None,
                "external_id": None,
                "description": "x",
                "metadata": {},
                "created_at": "2026-05-25T10:00:00+00:00",
                "updated_at": None,
            }
        )
        from decimal import Decimal

        assert t.amount_as_decimal() == Decimal("0.10")
        assert isinstance(t.amount_as_decimal(), Decimal)


# ---------------------------------------------------------------------------
# Catalog resource
# ---------------------------------------------------------------------------


_CATALOG_OFFER_SAMPLE = {
    "id": 42,
    "kind": "residential",
    "mode": "static",
    "name": "Residential US static",
    "is_available": True,
    "currency": "USD",
    "ip_version": "IPv4",
    "country_code": "US",
    "locations": [
        {"city": "New York City", "region": "New York"},
        {"city": "Albany", "region": "New York"},
    ],
    "options": [
        {"price": 3.5, "period_days": 30, "period_name": "1 month"},
    ],
}


def _make_catalog_resource(handler) -> CatalogResource:
    transport = _Transport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_client(handler),
    )
    return CatalogResource(transport)


def _make_async_catalog_resource(handler) -> AsyncCatalogResource:
    transport = _AsyncTransport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )
    return AsyncCatalogResource(transport)


class TestOfferLocationParsing:
    """`ProxyOffer.locations` tolerates a server on a different version:
    a missing/null `locations`, or a malformed entry inside it, must not
    raise — it degrades to `[]` or drops just that entry."""

    def test_missing_locations_gives_empty_list(self) -> None:
        data = dict(_CATALOG_OFFER_SAMPLE)
        del data["locations"]
        offer = ProxyOffer.from_dict(data)
        assert offer.locations == []

    def test_null_locations_gives_empty_list(self) -> None:
        offer = ProxyOffer.from_dict({**_CATALOG_OFFER_SAMPLE, "locations": None})
        assert offer.locations == []

    def test_non_list_locations_gives_empty_list(self) -> None:
        offer = ProxyOffer.from_dict(
            {**_CATALOG_OFFER_SAMPLE, "locations": {"city": "New York City"}}
        )
        assert offer.locations == []

    def test_malformed_entries_are_skipped_valid_siblings_kept(self) -> None:
        offer = ProxyOffer.from_dict(
            {
                **_CATALOG_OFFER_SAMPLE,
                "locations": [
                    {"city": "New York City", "region": "New York"},
                    {"region": "New York"},  # no city at all
                    "not-a-dict",
                    {"city": "", "region": "New York"},  # empty city
                    {"city": 123},  # non-string city
                    {"city": "Albany"},
                ],
            }
        )
        assert offer.locations == [
            OfferLocation(city="New York City", region="New York"),
            OfferLocation(city="Albany"),
        ]

    def test_region_empty_or_non_string_becomes_none(self) -> None:
        offer = ProxyOffer.from_dict(
            {
                **_CATALOG_OFFER_SAMPLE,
                "locations": [
                    {"city": "A", "region": ""},
                    {"city": "B", "region": 123},
                ],
            }
        )
        assert offer.locations == [
            OfferLocation(city="A", region=None),
            OfferLocation(city="B", region=None),
        ]


class TestCatalogResource:
    def test_list_returns_catalog(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "GET"
            assert request.url.path.endswith("/catalog")
            return httpx.Response(
                200,
                json={
                    "kinds": [
                        {
                            "kind": "residential",
                            "offers": [_CATALOG_OFFER_SAMPLE],
                        },
                    ],
                    "total": 1,
                },
            )

        r = _make_catalog_resource(handler)
        catalog = r.list()
        assert isinstance(catalog, Catalog)
        assert catalog.total == 1
        assert len(catalog.kinds) == 1
        assert catalog.kinds[0].kind == "residential"
        offer = catalog.kinds[0].offers[0]
        assert isinstance(offer, ProxyOffer)
        assert offer.id == 42
        assert offer.currency == "USD"
        assert offer.locations == [
            OfferLocation(city="New York City", region="New York"),
            OfferLocation(city="Albany", region="New York"),
        ]
        assert offer.options[0]["price"] == 3.5
        assert offer.options[0]["period_days"] == 30

    def test_list_passes_filters_as_query_params(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"kinds": [], "total": 0})

        r = _make_catalog_resource(handler)
        r.list(
            kind="mobile",
            country="US",
            city="New York City",
            region="New York",
            is_available=True,
            currency="STAR",
        )
        assert "kind=mobile" in seen["url"]
        assert "country=US" in seen["url"]
        assert "city=New+York+City" in seen["url"]
        assert "region=New+York" in seen["url"]
        assert "is_available=true" in seen["url"].lower()
        assert "currency=STAR" in seen["url"]

    def test_list_passes_region_without_city(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"kinds": [], "total": 0})

        r = _make_catalog_resource(handler)
        r.list(region="Vermont")
        assert "region=Vermont" in seen["url"]
        assert "city=" not in seen["url"]

    def test_list_omits_unfilled_params(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["query"] = request.url.query.decode()
            return httpx.Response(200, json={"kinds": [], "total": 0})

        r = _make_catalog_resource(handler)
        r.list()
        assert seen["query"] == ""

    def test_empty_catalog(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"kinds": [], "total": 0})

        r = _make_catalog_resource(handler)
        catalog = r.list()
        assert catalog.total == 0
        assert catalog.kinds == []


@pytest.mark.asyncio
class TestAsyncCatalogResource:
    async def test_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "kinds": [
                        {
                            "kind": "datacenter",
                            "offers": [_CATALOG_OFFER_SAMPLE],
                        },
                    ],
                    "total": 1,
                },
            )

        r = _make_async_catalog_resource(handler)
        catalog = await r.list(kind="datacenter")
        assert catalog.total == 1
        assert catalog.kinds[0].offers[0].id == 42


# ---------------------------------------------------------------------------
# Webhooks resource
# ---------------------------------------------------------------------------


_WEBHOOK_BASE = {
    "id": "wh_1",
    "user_id": "u_1",
    "event_type": "order.paid",
    "url": "https://example.com/hook",
    "enabled": True,
    "secret_preview": "whsec_pre…ABCD",
    "last_test_at": None,
    "last_delivery_at": None,
    "created_at": "2026-05-25T10:00:00+00:00",
    "updated_at": "2026-05-25T10:00:00+00:00",
}


def _make_webhooks_resource(handler) -> WebhooksResource:
    transport = _Transport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_client(handler),
    )
    return WebhooksResource(transport)


def _make_async_webhooks_resource(handler) -> AsyncWebhooksResource:
    transport = _AsyncTransport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )
    return AsyncWebhooksResource(transport)


class TestWebhooksResource:
    def test_list_returns_endpoints(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/webhooks")
            return httpx.Response(200, json={"items": [_WEBHOOK_BASE]})

        r = _make_webhooks_resource(handler)
        wl = r.list()
        assert isinstance(wl, WebhookList)
        assert len(wl.items) == 1
        assert isinstance(wl.items[0], WebhookEndpoint)
        assert wl.items[0].url == "https://example.com/hook"

    def test_create_returns_endpoint_with_signing_secret(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                201,
                json={**_WEBHOOK_BASE, "signing_secret": "whsec_full_value"},
            )

        r = _make_webhooks_resource(handler)
        created = r.create("https://example.com/hook")
        assert seen["body"] == {
            "url": "https://example.com/hook",
            "enabled": True,
        }
        assert isinstance(created, WebhookEndpointWithSecret)
        assert created.signing_secret == "whsec_full_value"
        assert created.url == "https://example.com/hook"

    def test_create_disabled(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    **_WEBHOOK_BASE,
                    "enabled": False,
                    "signing_secret": "whsec_x",
                },
            )

        r = _make_webhooks_resource(handler)
        r.create("https://example.com/hook", enabled=False)
        assert seen["body"]["enabled"] is False

    def test_update_omits_none_fields(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "PATCH"
            assert request.url.path.endswith("/webhooks/wh_1")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={**_WEBHOOK_BASE, "enabled": False})

        r = _make_webhooks_resource(handler)
        result = r.update("wh_1", enabled=False)
        assert seen["body"] == {"enabled": False}
        assert result.enabled is False

    def test_update_url_and_enabled(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={**_WEBHOOK_BASE, "url": "https://new.example.com/hook"},
            )

        r = _make_webhooks_resource(handler)
        r.update("wh_1", url="https://new.example.com/hook", enabled=True)
        assert seen["body"] == {
            "url": "https://new.example.com/hook",
            "enabled": True,
        }

    def test_delete_returns_none(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "DELETE"
            assert request.url.path.endswith("/webhooks/wh_1")
            return httpx.Response(204)

        r = _make_webhooks_resource(handler)
        assert r.delete("wh_1") is None

    def test_send_test_returns_delivery_detail(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path.endswith("/webhooks/wh_1/test")
            return httpx.Response(
                200,
                json={
                    "endpoint": _WEBHOOK_BASE,
                    "delivery": {
                        "delivery": {
                            "id": "dl_1",
                            "endpoint_id": "wh_1",
                            "user_id": "u_1",
                            "source_event_id": "evt_1",
                            "event_type": "order.paid",
                            "status": "delivered",
                            "attempt_count": 1,
                            "max_attempts": 5,
                            "is_test": True,
                            "created_at": "2026-05-25T10:00:00+00:00",
                            "updated_at": "2026-05-25T10:00:00+00:00",
                            "delivered_at": "2026-05-25T10:00:00+00:00",
                            "last_http_status": 200,
                            "last_latency_ms": 87,
                        },
                        "attempts": [
                            {
                                "id": "att_1",
                                "delivery_id": "dl_1",
                                "attempt_no": 1,
                                "request_headers": {"X-Test": "1"},
                                "latency_ms": 87,
                                "created_at": "2026-05-25T10:00:00+00:00",
                                "response_status": 200,
                            },
                        ],
                    },
                },
            )

        r = _make_webhooks_resource(handler)
        result = r.send_test("wh_1")
        assert isinstance(result, WebhookTestResult)
        assert result.endpoint.id == "wh_1"
        assert result.delivery.delivery.status == "delivered"
        assert result.delivery.attempts[0].response_status == 200

    def test_endpoint_parses_auto_disable_and_rotation_fields(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            **_WEBHOOK_BASE,
                            "enabled": False,
                            "disabled_reason": "auto_failures",
                            "disabled_at": "2026-05-26T10:00:00+00:00",
                            "previous_secret_expires_at": "2026-05-27T10:00:00+00:00",
                        },
                        _WEBHOOK_BASE,
                    ]
                },
            )

        off, on = _make_webhooks_resource(handler).list().items
        assert off.disabled_reason == "auto_failures"
        assert off.disabled_at == datetime(2026, 5, 26, 10, tzinfo=UTC)
        assert off.previous_secret_expires_at == datetime(2026, 5, 27, 10, tzinfo=UTC)
        assert on.disabled_reason is None
        assert on.disabled_at is None
        assert on.previous_secret_expires_at is None

    def test_rotate_secret_sends_the_grace_explicitly(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path.endswith("/webhooks/wh_1/rotate-secret")
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    **_WEBHOOK_BASE,
                    "signing_secret": "whsec_rotated",
                    "disabled_reason": "auto_failures",
                    "disabled_at": "2026-05-26T10:00:00+00:00",
                    "previous_secret_expires_at": "2026-05-26T11:00:00+00:00",
                },
            )

        r = _make_webhooks_resource(handler)
        rotated = r.rotate_secret("wh_1")
        assert seen["body"] == {"grace_seconds": 86400}
        assert isinstance(rotated, WebhookEndpointWithSecret)
        assert rotated.signing_secret == "whsec_rotated"
        assert rotated.disabled_reason == "auto_failures"
        assert rotated.disabled_at == datetime(2026, 5, 26, 10, tzinfo=UTC)
        assert rotated.previous_secret_expires_at == datetime(
            2026, 5, 26, 11, tzinfo=UTC
        )

        r.rotate_secret("wh_1", grace_seconds=0)
        assert seen["body"] == {"grace_seconds": 0}


@pytest.mark.asyncio
class TestAsyncWebhooksResource:
    async def test_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": []})

        r = _make_async_webhooks_resource(handler)
        wl = await r.list()
        assert wl.items == []

    async def test_create(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                201,
                json={**_WEBHOOK_BASE, "signing_secret": "whsec_async"},
            )

        r = _make_async_webhooks_resource(handler)
        created = await r.create("https://example.com/hook")
        assert created.signing_secret == "whsec_async"

    async def test_delete(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(204)

        r = _make_async_webhooks_resource(handler)
        assert await r.delete("wh_1") is None

    async def test_rotate_secret(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/webhooks/wh_1/rotate-secret")
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={**_WEBHOOK_BASE, "signing_secret": "whsec_async_rotated"},
            )

        r = _make_async_webhooks_resource(handler)
        rotated = await r.rotate_secret("wh_1", grace_seconds=3600)
        assert seen["body"] == {"grace_seconds": 3600}
        assert rotated.signing_secret == "whsec_async_rotated"
        assert rotated.previous_secret_expires_at is None

        await r.rotate_secret("wh_1")
        assert seen["body"] == {"grace_seconds": 86400}


# ---------------------------------------------------------------------------
# Facade wiring: catalog/webhooks namespaces + close-state guards
# ---------------------------------------------------------------------------


class TestFacadeNamespaces:
    def test_sync_facade_exposes_catalog_and_webhooks(self) -> None:
        with ProxyJamClient(api_key="pj") as client:
            assert isinstance(client.catalog, CatalogResource)
            assert isinstance(client.webhooks, WebhooksResource)

    def test_sync_close_swaps_new_resources(self) -> None:
        client = ProxyJamClient(api_key="pj")
        client.close()
        with pytest.raises(ProxyJamError):
            client.catalog.list()
        with pytest.raises(ProxyJamError):
            client.webhooks.list()


@pytest.mark.asyncio
class TestAsyncFacadeNamespaces:
    async def test_async_facade_exposes_catalog_and_webhooks(self) -> None:
        async with AsyncProxyJamClient(api_key="pj") as client:
            assert isinstance(client.catalog, AsyncCatalogResource)
            assert isinstance(client.webhooks, AsyncWebhooksResource)

    async def test_async_aclose_swaps_new_resources(self) -> None:
        client = AsyncProxyJamClient(api_key="pj")
        await client.aclose()
        with pytest.raises(ProxyJamError):
            await client.catalog.list()
        with pytest.raises(ProxyJamError):
            await client.webhooks.list()


class TestDeprecatedClientModuleAlias:
    """`from client import ...` was the 0.1.x import path and must keep working."""

    def test_alias_module_warns_on_import(self) -> None:
        import importlib

        import client as legacy

        # The module is already in sys.modules by now, so re-execute it to
        # observe the import-time warning.
        with pytest.warns(DeprecationWarning, match="import `proxyjam` instead"):
            importlib.reload(legacy)

    def test_alias_module_reexports_the_public_api(self) -> None:
        import client as legacy
        import proxyjam

        assert legacy.ProxyJamClient is proxyjam.ProxyJamClient
        assert legacy.AsyncProxyJamClient is proxyjam.AsyncProxyJamClient
        assert legacy.__all__ == proxyjam.__all__

    def test_alias_module_reexports_every_documented_name(self) -> None:
        import client as legacy
        import proxyjam

        for name in proxyjam.__all__:
            assert getattr(legacy, name) is getattr(proxyjam, name), name
