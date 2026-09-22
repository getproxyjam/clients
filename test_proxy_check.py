"""The proxy self-check: ``proxies.check`` and ``proxies.check_endpoint``.

The probe is observed two ways. ``check_endpoint`` accepts a routed client,
so a ``MockTransport`` stands in for the proxy. ``check`` opens its own
client through the order's proxy, so ``httpx.Client`` is replaced with a
factory that records what it was asked to route through and answers with a
mock — that is how the proxy URL, the credentials in it and the timeout
are seen without a proxy on the machine running the tests.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from proxyjam import (
    AsyncProxiesResource,
    AsyncProxyJamClient,
    AuthenticationError,
    ProxiesResource,
    ProxyCheck,
    ProxyJamClient,
    ProxyJamError,
    _AsyncTransport,  # type: ignore[attr-defined]
    _Transport,  # type: ignore[attr-defined]
)
from proxyjam import PermissionError as ProxyJamPermissionError

_ECHO_PATH = "/ip-check/echo"
_BASE_URL = "https://api.test/public/v1"

# Captured before any test replaces the module attributes with a factory,
# so the recording subclasses below still derive from the real clients.
_RealClient = httpx.Client
_RealAsyncClient = httpx.AsyncClient

Handler = Callable[[httpx.Request], httpx.Response]


def _order_with_proxy(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "ord_1",
        "status": "active",
        "total_usd": 4.3,
        "total_amount": "4.30",
        "currency": "USD",
        "quantity": 1,
        "proxy_type": "residential",
        "ip_version": "IPv4",
        "protocol": "HTTP",
        "country": "US",
        "period_days": 30,
        "auto_renew": False,
        "proxy_host": "gw.example.com",
        "proxy_port": 7777,
        "proxy_username": "user_abc",
        "proxy_password": "s3cr3t",
        "proxy_protocol": "HTTP",
        "proxy_status": "active",
    }
    body.update(overrides)
    return body


def _mobile_order() -> dict[str, Any]:
    return {
        "type": "mobile",
        "id": "ord_1",
        "status": "active",
        "host": "gw.example.com",
        "port": 24534,
        "username": "pj_abc",
        "password": "secret",
        "protocol": "SOCKS5",
    }


def _mock_client(handler: Handler) -> httpx.Client:
    return _RealClient(transport=httpx.MockTransport(handler))


def _resource(order_body: dict[str, Any] | None) -> ProxiesResource:
    """A sync resource whose API transport serves ``order_body``."""

    def api_handler(request: httpx.Request) -> httpx.Response:
        assert order_body is not None
        return httpx.Response(200, json=order_body)

    return ProxiesResource(
        _Transport(
            api_key="pj",
            base_url=_BASE_URL,
            user_agent="",
            default_headers=None,
            http_client=_mock_client(api_handler),
        )
    )


def _async_resource(order_body: dict[str, Any] | None) -> AsyncProxiesResource:
    async def api_handler(request: httpx.Request) -> httpx.Response:
        assert order_body is not None
        return httpx.Response(200, json=order_body)

    return AsyncProxiesResource(
        _AsyncTransport(
            api_key="pj",
            base_url=_BASE_URL,
            user_agent="ua/1",
            default_headers=None,
            http_client=_RealAsyncClient(transport=httpx.MockTransport(api_handler)),
        )
    )


class _ClientFactory:
    """Stands in for ``httpx.Client``: records the kwargs, answers with a mock."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.closed = 0

    def __call__(self, **kwargs: Any) -> httpx.Client:
        self.calls.append(kwargs)
        factory = self

        class _Recording(_RealClient):
            def close(self) -> None:
                factory.closed += 1
                super().close()

        return _Recording(transport=httpx.MockTransport(self.handler))


class _AsyncClientFactory:
    def __init__(self, handler: Callable[[httpx.Request], Any]) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.closed = 0

    def __call__(self, **kwargs: Any) -> httpx.AsyncClient:
        self.calls.append(kwargs)
        factory = self

        class _Recording(_RealAsyncClient):
            async def aclose(self) -> None:
                factory.closed += 1
                await super().aclose()

        return _Recording(transport=httpx.MockTransport(self.handler))


def _echo(ip: str) -> Handler:
    def probe(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(_ECHO_PATH)
        assert request.headers["X-API-Key"] == "pj"
        return httpx.Response(200, json={"ip": ip})

    return probe


# --------------------------------------------------------------------------- #
# check(): reads the order, opens its own client through the proxy
# --------------------------------------------------------------------------- #


class TestCheckOpensItsOwnClient:
    def test_routes_through_the_orders_proxy_with_its_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        factory = _ClientFactory(_echo("203.0.113.7"))
        monkeypatch.setattr(httpx, "Client", factory)

        result = _resource(_order_with_proxy()).check("ord_1")

        assert isinstance(result, ProxyCheck)
        assert result.ok is True
        assert result.exit_ip == "203.0.113.7"
        assert result.order_id == "ord_1"
        assert (result.proxy_host, result.proxy_port) == ("gw.example.com", 7777)
        assert result.latency_ms is not None
        (call,) = factory.calls
        assert call["proxy"] == "http://user_abc:s3cr3t@gw.example.com:7777"
        assert factory.closed == 1

    def test_honours_the_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        factory = _ClientFactory(_echo("203.0.113.7"))
        monkeypatch.setattr(httpx, "Client", factory)

        _resource(_order_with_proxy()).check("ord_1", timeout=3.5)

        assert factory.calls[0]["timeout"] == 3.5

    def test_a_mobile_order_reads_its_own_field_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Mobile orders answer with ``host``/``port``, not ``proxy_host``,
        and a SOCKS order is reached over a socks URL."""
        factory = _ClientFactory(_echo("203.0.113.9"))
        monkeypatch.setattr(httpx, "Client", factory)

        result = _resource(_mobile_order()).check("ord_1")

        assert result.ok is True
        assert (result.proxy_host, result.proxy_port) == ("gw.example.com", 24534)
        assert result.protocol == "SOCKS5"
        assert (
            factory.calls[0]["proxy"] == "socks5://pj_abc:secret@gw.example.com:24534"
        )

    def test_credentials_are_url_encoded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        factory = _ClientFactory(_echo("203.0.113.7"))
        monkeypatch.setattr(httpx, "Client", factory)
        order = _order_with_proxy(proxy_username="us er", proxy_password="p@ss:w/rd")

        _resource(order).check("ord_1")

        assert factory.calls[0]["proxy"] == (
            f"http://{quote('us er', safe='')}:{quote('p@ss:w/rd', safe='')}"
            "@gw.example.com:7777"
        )

    def test_a_username_without_a_password_and_no_credentials_at_all(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        factory = _ClientFactory(_echo("203.0.113.7"))
        monkeypatch.setattr(httpx, "Client", factory)

        _resource(_order_with_proxy(proxy_password=None)).check("ord_1")
        _resource(_order_with_proxy(proxy_username=None, proxy_password=None)).check(
            "ord_1"
        )

        assert factory.calls[0]["proxy"] == "http://user_abc@gw.example.com:7777"
        assert factory.calls[1]["proxy"] == "http://gw.example.com:7777"

    def test_the_client_is_closed_even_when_the_proxy_is_dead(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        factory = _ClientFactory(probe)
        monkeypatch.setattr(httpx, "Client", factory)

        result = _resource(_order_with_proxy()).check("ord_1")

        assert result.ok is False
        assert factory.closed == 1

    def test_a_socks_proxy_without_the_extra_says_what_to_install(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _no_socks(**kwargs: Any) -> httpx.Client:
            raise ImportError("socksio is not installed")

        monkeypatch.setattr(httpx, "Client", _no_socks)

        with pytest.raises(ProxyJamError, match=r"proxyjam\[socks\]"):
            _resource(_mobile_order()).check("ord_1")

    def test_an_order_with_nothing_provisioned_is_the_callers_mistake(self) -> None:
        resource = _resource(
            _order_with_proxy(
                proxy_host=None, proxy_port=None, status="awaiting_payment"
            )
        )

        with pytest.raises(ProxyJamError, match="no proxy to check yet"):
            resource.check("ord_1")

    def test_an_order_payload_that_is_not_an_object_is_refused(self) -> None:
        def api_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=["not", "an", "order"])

        resource = ProxiesResource(
            _Transport(
                api_key="pj",
                base_url=_BASE_URL,
                user_agent="",
                default_headers=None,
                http_client=_mock_client(api_handler),
            )
        )

        with pytest.raises(ProxyJamError, match="no connection details"):
            resource.check("ord_1")


# --------------------------------------------------------------------------- #
# check_endpoint(): the verdicts, observed through a routed client
# --------------------------------------------------------------------------- #


def _probe_with(handler: Handler, **target: Any) -> ProxyCheck:
    defaults: dict[str, Any] = {
        "host": "gw.example.com",
        "port": 7777,
        "username": "user_abc",
        "password": "s3cr3t",
        "order_id": "ord_1",
    }
    defaults.update(target)
    return _resource(None).check_endpoint(http_client=_mock_client(handler), **defaults)


class TestVerdicts:
    def test_a_dead_proxy_is_a_result_not_an_exception(self) -> None:
        """The whole point of the call is to find this out. Raising would
        make the answer indistinguishable from a broken SDK call."""

        def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        result = _probe_with(probe)

        assert result.ok is False
        assert result.exit_ip is None
        assert result.error is not None
        assert "ConnectTimeout" in result.error

    def test_the_password_never_reaches_the_error(self) -> None:
        """httpx puts URLs in exception text and the proxy URL carries the
        password, so a returned error is where one would leak."""

        def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ProxyError(
                "cannot reach socks5://user_abc:s3cr3t@gw.example.com:7777",
                request=request,
            )

        result = _probe_with(probe)

        assert result.error is not None
        assert "s3cr3t" not in result.error
        assert "user_abc" not in result.error
        assert "s3cr3t" not in repr(result)

    def test_the_encoded_password_never_reaches_the_error_either(self) -> None:
        """A password with ``@`` or ``/`` in it travels percent-encoded, and
        httpx quotes it back the same way."""
        password = "p@ss:w/rd"
        encoded = quote(password, safe="")

        def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ProxyError(
                f"cannot reach http://user_abc:{encoded}@gw.example.com:7777",
                request=request,
            )

        result = _probe_with(probe, password=password)

        assert result.error is not None
        assert encoded not in result.error
        assert password not in result.error
        assert "***" in result.error

    def test_a_rejected_api_key_is_raised_not_reported(self) -> None:
        """401 says the credential is wrong, which is the caller's problem,
        not evidence about the proxy."""

        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "invalid api key"})

        with pytest.raises(AuthenticationError):
            _probe_with(probe)

    def test_a_forbidden_key_is_raised_too(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"detail": "scope missing"})

        with pytest.raises(ProxyJamPermissionError):
            _probe_with(probe)

    def test_proxy_authentication_failure_is_reported(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(407, text="Proxy Authentication Required")

        result = _probe_with(probe)

        assert result.ok is False
        assert result.error is not None
        assert "407" in result.error

    def test_any_other_status_is_reported_with_its_code(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(502, text="bad gateway")

        result = _probe_with(probe)

        assert result.ok is False
        assert result.error == "the request went through but answered 502"

    def test_an_intercepted_answer_is_not_a_pass(self) -> None:
        """A captive portal answers 200 with its own page. Without the
        address, the check has proved nothing."""

        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html>sign in to continue</html>")

        result = _probe_with(probe)

        assert result.ok is False
        assert result.exit_ip is None
        assert result.error is not None
        assert "intercepted" in result.error

    def test_an_answer_without_the_field_is_not_a_pass(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"hello": "world"})

        assert _probe_with(probe).ok is False

    def test_check_endpoint_works_without_an_order(self) -> None:
        result = _probe_with(_echo("198.51.100.2"), order_id=None)

        assert result.ok is True
        assert result.exit_ip == "198.51.100.2"
        assert result.order_id is None

    def test_a_routed_client_is_left_open_for_its_owner(self) -> None:
        client = _mock_client(_echo("198.51.100.2"))

        _resource(None).check_endpoint(
            host="gw.example.com", port=7777, http_client=client
        )

        assert client.is_closed is False
        client.close()

    def test_an_unsupported_protocol_is_refused_before_any_request(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("must not probe an unsupported protocol")

        with pytest.raises(ProxyJamError, match="cannot check a 'QUIC' proxy"):
            _probe_with(probe, protocol="QUIC")

    def test_the_user_agent_is_sent_when_the_client_has_one(self) -> None:
        seen: dict[str, str] = {}

        def probe(request: httpx.Request) -> httpx.Response:
            seen.update(request.headers)
            return httpx.Response(200, json={"ip": "198.51.100.2"})

        with ProxyJamClient(
            api_key="pj",
            base_url=_BASE_URL,
            http_client=_mock_client(lambda r: httpx.Response(200, json={})),
        ) as client:
            client.proxies.check_endpoint(
                host="gw.example.com", port=7777, http_client=_mock_client(probe)
            )

        assert seen["user-agent"].startswith("proxyjam-python/")


# --------------------------------------------------------------------------- #
# The async twin behaves identically
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
class TestAsync:
    async def test_check_opens_its_own_client_through_the_proxy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def probe(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith(_ECHO_PATH)
            assert request.headers["User-Agent"] == "ua/1"
            return httpx.Response(200, json={"ip": "203.0.113.7"})

        factory = _AsyncClientFactory(probe)
        monkeypatch.setattr(httpx, "AsyncClient", factory)

        result = await _async_resource(_order_with_proxy()).check("ord_1", timeout=2.0)

        assert result.ok is True
        assert result.exit_ip == "203.0.113.7"
        assert factory.calls[0]["proxy"] == "http://user_abc:s3cr3t@gw.example.com:7777"
        assert factory.calls[0]["timeout"] == 2.0
        assert factory.closed == 1

    async def test_a_dead_proxy_is_reported_and_the_client_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        factory = _AsyncClientFactory(probe)
        monkeypatch.setattr(httpx, "AsyncClient", factory)

        result = await _async_resource(_order_with_proxy()).check("ord_1")

        assert result.ok is False
        assert result.error is not None
        assert "ConnectError" in result.error
        assert factory.closed == 1

    async def test_a_socks_proxy_without_the_extra_says_what_to_install(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _no_socks(**kwargs: Any) -> httpx.AsyncClient:
            raise ImportError("socksio is not installed")

        monkeypatch.setattr(httpx, "AsyncClient", _no_socks)

        with pytest.raises(ProxyJamError, match=r"proxyjam\[socks\]"):
            await _async_resource(_mobile_order()).check("ord_1")

    async def test_check_endpoint_with_a_routed_client(self) -> None:
        async def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ip": "198.51.100.2"})

        routed = httpx.AsyncClient(transport=httpx.MockTransport(probe))
        result = await _async_resource(None).check_endpoint(
            host="gw.example.com", port=7777, http_client=routed
        )
        assert routed.is_closed is False
        await routed.aclose()

        assert result.ok is True
        assert result.exit_ip == "198.51.100.2"

    async def test_a_rejected_api_key_is_raised(self) -> None:
        async def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "invalid api key"})

        routed = httpx.AsyncClient(transport=httpx.MockTransport(probe))
        try:
            with pytest.raises(AuthenticationError):
                await _async_resource(None).check_endpoint(
                    host="gw.example.com", port=7777, http_client=routed
                )
        finally:
            await routed.aclose()

    async def test_through_the_facade(self) -> None:
        async def api_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_order_with_proxy())

        async def probe(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ip": "203.0.113.7"})

        async with AsyncProxyJamClient(
            api_key="pj_live_x",
            http_client=_RealAsyncClient(transport=httpx.MockTransport(api_handler)),
        ) as client:
            routed = httpx.AsyncClient(transport=httpx.MockTransport(probe))
            result = await client.proxies.check_endpoint(
                host="gw.example.com", port=7777, order_id="ord_1", http_client=routed
            )
            await routed.aclose()

        assert result.ok is True
        assert result.order_id == "ord_1"


class TestRedactionWithoutCredentials:
    def test_a_failure_on_an_open_proxy_has_nothing_to_hide(self) -> None:
        def probe(request: httpx.Request) -> httpx.Response:
            raise httpx.ProxyError(
                "cannot reach http://gw.example.com:7777", request=request
            )

        result = _probe_with(probe, username=None, password=None)

        assert result.ok is False
        assert result.error == "ProxyError: cannot reach http://gw.example.com:7777"
