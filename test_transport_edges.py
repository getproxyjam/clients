"""The transport's less-travelled branches: odd error bodies, header merging,
and the async twin's failure paths."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from proxyjam import (
    ProxyJamAPIError,
    ProxyJamConnectionError,
    ProxyJamTimeoutError,
    RateLimitError,
    _AsyncTransport,  # type: ignore[attr-defined]
    _Transport,  # type: ignore[attr-defined]
)


def _transport(handler: Any, **kwargs: Any) -> _Transport:
    return _Transport(
        api_key="pj",
        base_url="https://api.test/public/v1",
        user_agent=kwargs.pop("user_agent", "ua/1"),
        default_headers=kwargs.pop("default_headers", None),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _async_transport(handler: Any) -> _AsyncTransport:
    return _AsyncTransport(
        api_key="pj",
        base_url="https://api.test/public/v1",
        user_agent="ua/1",
        default_headers={"X-Team": "sdk"},
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


class TestErrorBodies:
    def test_a_non_numeric_retry_after_is_ignored(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429, headers={"Retry-After": "later"}, json={"detail": "slow"}
            )

        with pytest.raises(RateLimitError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert excinfo.value.retry_after is None

    def test_a_json_content_type_with_a_broken_body_falls_back_to_text(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                500, headers={"Content-Type": "application/json"}, content=b"{oops"
            )

        with pytest.raises(ProxyJamAPIError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert excinfo.value.response_body == "{oops"
        assert str(excinfo.value) == "{oops"

    def test_an_empty_broken_json_body_reports_the_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                500, headers={"Content-Type": "application/json"}, content=b""
            )

        with pytest.raises(ProxyJamAPIError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert excinfo.value.response_body is None
        assert str(excinfo.value) == "HTTP 500"

    def test_a_non_string_code_is_dropped(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"detail": "bad", "code": 42})

        with pytest.raises(ProxyJamAPIError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert excinfo.value.code is None
        assert str(excinfo.value) == "bad"

    def test_a_json_body_that_is_not_an_object_reports_the_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json=["not", "an", "object"])

        with pytest.raises(ProxyJamAPIError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert excinfo.value.response_body == ["not", "an", "object"]
        assert str(excinfo.value) == "HTTP 400"

    def test_a_dict_body_without_a_message_reports_the_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"code": "weird"})

        with pytest.raises(ProxyJamAPIError) as excinfo:
            _transport(handler).request("GET", "/orders")

        assert str(excinfo.value) == "HTTP 400"
        assert excinfo.value.code == "weird"


class TestHeaders:
    def test_per_call_headers_win_over_defaults(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(request.headers)
            return httpx.Response(200, json={})

        _transport(handler, default_headers={"X-Team": "sdk"}).request(
            "GET", "/orders", headers={"X-Team": "call", "X-Extra": "1"}
        )

        assert seen["x-team"] == "call"
        assert seen["x-extra"] == "1"
        assert seen["user-agent"] == "ua/1"

    def test_an_empty_user_agent_is_not_sent(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(request.headers)
            return httpx.Response(200, json={})

        _transport(handler, user_agent="").request("GET", "/orders")

        assert seen["user-agent"].startswith("python-httpx")


@pytest.mark.asyncio
class TestAsyncTransport:
    async def test_sends_the_idempotency_key_and_merges_headers(self) -> None:
        seen: dict[str, str] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen.update(request.headers)
            return httpx.Response(200, json={"ok": True})

        await _async_transport(handler).request(
            "POST", "/orders", headers={"X-Extra": "1"}, idempotency_key="key-9"
        )

        assert seen["idempotency-key"] == "key-9"
        assert seen["x-team"] == "sdk"
        assert seen["x-extra"] == "1"

    async def test_a_timeout_is_a_timeout_error(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        with pytest.raises(ProxyJamTimeoutError):
            await _async_transport(handler).request("GET", "/orders")

    async def test_a_connection_failure_is_a_connection_error(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with pytest.raises(ProxyJamConnectionError):
            await _async_transport(handler).request("GET", "/orders")

    async def test_an_empty_answer_is_none(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(204)

        assert await _async_transport(handler).request("DELETE", "/webhooks/x") is None
