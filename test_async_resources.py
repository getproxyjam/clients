"""The async resources' methods that are not exercised through the facade
smoke tests: each mirrors a sync method whose body is tested in
``test_client.py``, so what is pinned here is that the async twin sends the
same request and parses the same answer."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from proxyjam import (
    AsyncOrdersResource,
    AsyncProxyJamClient,
    AsyncWalletsResource,
    AsyncWebhooksResource,
    MobileProxy,
    Proxy,
    ProxyJamError,
    WebhookTestResult,
    _AsyncTransport,  # type: ignore[attr-defined]
)
from test_client import _WEBHOOK_BASE, _mobile_proxy_json, _mock_async_client

_PROXY_BODY = {
    "order_id": "ord_1",
    "id": "px_1",
    "host": "1.1.1.1",
    "port": 1080,
    "username": "u",
    "password": "p",
    "protocol": "HTTP",
    "status": "active",
    "expires_at": "2027-12-31T23:59:59+00:00",
    "auto_renew": True,
    "whitelisted_ips": [],
}

_USAGE_BODY = {
    "period": "day",
    "from_at": "2026-05-25T00:00:00+00:00",
    "to_at": "2026-05-25T23:59:59+00:00",
    "summary": {"total_used_gb": 5.5, "avg_per_period_gb": 0.23},
    "points": [],
}

_TRANSACTION_BODY = {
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
}


def _transport(handler: Any) -> _AsyncTransport:
    return _AsyncTransport(
        api_key="pj_test",
        base_url="https://api.test/sdk/v1",
        user_agent="ua/1",
        default_headers=None,
        http_client=_mock_async_client(handler),
    )


@pytest.mark.asyncio
class TestAsyncOrders:
    async def test_extend_forwards_the_body_and_parses_a_proxy(self) -> None:
        seen: dict[str, Any] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            assert request.url.path.endswith("/orders/ord_1/extend")
            return httpx.Response(200, json=_PROXY_BODY)

        result = await AsyncOrdersResource(_transport(handler)).extend(
            "ord_1", months=6, tarification_index=2, payment_currency="STAR"
        )

        assert seen["body"] == {
            "months": 6,
            "tarification_index": 2,
            "payment_currency": "STAR",
        }
        assert isinstance(result, Proxy)

    async def test_extend_dispatches_a_mobile_answer_to_mobile_proxy(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_mobile_proxy_json())

        result = await AsyncOrdersResource(_transport(handler)).extend(
            "ord_1", months=1
        )

        assert isinstance(result, MobileProxy)

    async def test_set_auto_renew_parses_a_plain_proxy(self) -> None:
        seen: dict[str, Any] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_PROXY_BODY)

        result = await AsyncOrdersResource(_transport(handler)).set_auto_renew(
            "ord_1", False
        )

        assert seen["body"] == {"enabled": False}
        assert isinstance(result, Proxy)
        assert result.auto_renew is True

    async def test_buy_bandwidth_uses_the_bandwidth_gb_field(self) -> None:
        seen: dict[str, Any] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            assert request.url.path.endswith("/orders/ord_1/bandwidth")
            return httpx.Response(200, json=_PROXY_BODY)

        await AsyncOrdersResource(_transport(handler)).buy_bandwidth(
            "ord_1", gigabytes=100
        )

        assert seen["body"] == {"bandwidth_gb": 100}

    async def test_traffic_usage_and_summary(self) -> None:
        paths: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            return httpx.Response(200, json=_USAGE_BODY)

        resource = AsyncOrdersResource(_transport(handler))
        usage = await resource.traffic_usage("ord_1")
        summary = await resource.traffic_summary()

        assert usage.summary.total_used_gb == 5.5
        assert summary.period == "day"
        assert paths == [
            "/sdk/v1/orders/ord_1/traffic-usage",
            "/sdk/v1/orders/traffic-usage/summary",
        ]


@pytest.mark.asyncio
class TestAsyncWallets:
    async def test_transactions_passes_pagination(self) -> None:
        seen: dict[str, str] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"transactions": [], "total": 0})

        page = await AsyncWalletsResource(_transport(handler)).transactions(
            "USD", limit=25, offset=50
        )

        assert "/wallets/USD/transactions" in seen["url"]
        assert "limit=25" in seen["url"] and "offset=50" in seen["url"]
        assert page.total == 0

    async def test_get_transaction(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/wallet/transactions/tx_1")
            return httpx.Response(200, json=_TRANSACTION_BODY)

        transaction = await AsyncWalletsResource(_transport(handler)).get_transaction(
            "tx_1"
        )

        assert transaction.id == "tx_1"


@pytest.mark.asyncio
class TestAsyncWebhooks:
    async def test_update_sends_only_what_was_given(self) -> None:
        seen: dict[str, Any] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "PATCH"
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={**_WEBHOOK_BASE, "enabled": False})

        result = await AsyncWebhooksResource(_transport(handler)).update(
            "wh_1", enabled=False
        )

        assert seen["body"] == {"enabled": False}
        assert result.enabled is False

    async def test_update_with_a_url(self) -> None:
        seen: dict[str, Any] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_WEBHOOK_BASE)

        await AsyncWebhooksResource(_transport(handler)).update(
            "wh_1", url="https://new.example.com/hook"
        )

        assert seen["body"] == {"url": "https://new.example.com/hook"}

    async def test_delete_returns_none(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "DELETE"
            assert request.url.path.endswith("/webhooks/wh_1")
            return httpx.Response(204)

        assert await AsyncWebhooksResource(_transport(handler)).delete("wh_1") is None

    async def test_send_test_returns_the_delivery(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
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

        result = await AsyncWebhooksResource(_transport(handler)).send_test("wh_1")

        assert isinstance(result, WebhookTestResult)
        assert result.delivery.delivery.status == "delivered"


@pytest.mark.asyncio
class TestAsyncFacadeLifecycle:
    async def test_from_env_without_a_key_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("PROXYJAM_API_KEY", raising=False)

        with pytest.raises(ValueError, match="PROXYJAM_API_KEY"):
            AsyncProxyJamClient.from_env()

    async def test_closing_twice_is_harmless_and_the_namespaces_are_sealed(
        self,
    ) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={})

        client = AsyncProxyJamClient(
            api_key="pj", http_client=_mock_async_client(handler)
        )
        await client.aclose()
        await client.aclose()

        with pytest.raises(ProxyJamError, match="client is closed"):
            await client.ip_check.quota()


@pytest.mark.asyncio
class TestAsyncProxies:
    """Every proxy-management method, each hitting its own path."""

    async def test_mobile_methods(self) -> None:
        from proxyjam import AsyncProxiesResource

        seen: list[tuple[str, str, Any]] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            seen.append((request.method, request.url.path, body))
            return httpx.Response(200, json=_mobile_proxy_json())

        resource = AsyncProxiesResource(_transport(handler))
        assert isinstance(await resource.reset_ip("ord_1"), MobileProxy)
        await resource.rotate_credentials("ord_1", passwords=[{"old": "new"}])
        await resource.rotate_signature("ord_1", "android")
        await resource.set_tags("ord_1", ["scrape"])
        await resource.release("ord_1")

        assert seen == [
            ("POST", "/sdk/v1/orders/ord_1/reset", None),
            # Only what was given travels: no ``ips`` key without ips.
            (
                "POST",
                "/sdk/v1/orders/ord_1/credentials",
                {"passwords": [{"old": "new"}]},
            ),
            ("POST", "/sdk/v1/orders/ord_1/signature", {"signature": "android"}),
            ("POST", "/sdk/v1/orders/ord_1/tags", {"tags": ["scrape"]}),
            ("POST", "/sdk/v1/orders/ord_1/release", None),
        ]

    async def test_static_methods(self) -> None:
        from proxyjam import AsyncProxiesResource

        seen: list[tuple[str, str, Any]] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            seen.append((request.method, request.url.path, body))
            if request.url.path.endswith("/mobile-signatures"):
                return httpx.Response(200, json=["android", "ios"])
            return httpx.Response(200, json=_PROXY_BODY)

        resource = AsyncProxiesResource(_transport(handler))
        assert isinstance(await resource.set_whitelist("ord_1", ["1.2.3.4"]), Proxy)
        await resource.change_protocol("ord_1", "SOCKS5")
        await resource.sync("ord_1")
        assert await resource.signatures() == ["android", "ios"]

        assert seen == [
            ("PUT", "/sdk/v1/orders/ord_1/whitelist", {"whitelisted_ips": ["1.2.3.4"]}),
            ("POST", "/sdk/v1/orders/ord_1/protocol", {"new_type": "SOCKS5"}),
            ("POST", "/sdk/v1/orders/ord_1/sync", None),
            ("GET", "/sdk/v1/orders/mobile-signatures", None),
        ]
