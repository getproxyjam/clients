"""The IP reputation check resource: ``ip_check.*``, sync and async."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from proxyjam import AsyncProxyJamClient, IpCheckVendor, ProxyJamClient

_IP_CHECK_BODY = {
    "id": "9f1b0c2e-0000-4000-8000-000000000001",
    "checked_at": "2026-08-23T10:00:00+00:00",
    "ip": "8.8.8.8",
    "verdict": "clean",
    "risk_score": 12,
    "charge": {"amount": "0.10", "currency": "USD", "free": False},
    "signals": {"datacenter": True, "blocklists": []},
    "vendors": [
        {
            "vendor": "scamalytics",
            "label": "Scamalytics",
            "status": "ok",
            "band": "clean",
            "score": 12,
            "risk": "low",
            "score_metric": "scamalytics_score",
            "risk_metric": "scamalytics_risk",
            "score_derived": False,
        },
        {
            "vendor": "ipdata",
            "label": "ipdata.co",
            "status": "unavailable",
            "band": None,
            "score": None,
            "risk": None,
            "score_metric": None,
            "risk_metric": None,
            "score_derived": True,
        },
    ],
    "cached": False,
    "partial": True,
}

_SOURCES_BODY = {
    "ip": "1.10.16.42",
    "checked_at": "2026-09-09T06:29:30+00:00",
    "listings": [
        {
            "source": "spamhaus_drop",
            "label": "Spamhaus DROP",
            "claim": "blocklist",
            "listed": True,
            "network": "1.10.16.0/20",
            "attribution": "The Spamhaus Project",
            "synced_at": "2026-09-09T06:29:30+00:00",
        },
        {
            "source": "tor_exits",
            "label": "Tor exit nodes",
            "claim": "tor_exit",
            "listed": False,
            "network": None,
            "attribution": "The Tor Project, via FireHOL IP Lists",
            "synced_at": None,
        },
    ],
    "cached_check": None,
}

_QUOTA_BODY = {
    "entitled": 3,
    "used": 1,
    "free_available": 2,
    "price": "0.10",
    "currency": "USD",
}

_HISTORY_BODY = {
    "checks": [
        {
            "id": "9f1b0c2e-0000-4000-8000-000000000001",
            "checked_at": "2026-08-23T10:00:00+00:00",
            "ip": "8.8.8.8",
            "verdict": "clean",
            "risk_score": 12,
            "charge": {"amount": "0.10", "currency": "USD", "free": False},
            "partial": False,
        }
    ],
    "total": 42,
}


def _client(handler: Any) -> ProxyJamClient:
    return ProxyJamClient(
        api_key="pj_live_x",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _async_client(handler: Any) -> AsyncProxyJamClient:
    return AsyncProxyJamClient(
        api_key="pj_live_x",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_check_parses_the_verdict_and_the_sources() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/ip-check")
        assert json.loads(request.content) == {"ip": "8.8.8.8"}
        return httpx.Response(200, json=_IP_CHECK_BODY)

    with _client(handler) as client:
        result = client.ip_check.check("8.8.8.8")

    assert result.verdict == "clean"
    assert result.risk_score == 12
    assert result.partial is True
    assert [v.status for v in result.vendors] == ["ok", "unavailable"]
    assert result.signals.datacenter is True


def test_check_keeps_the_price_exact() -> None:
    """The amount arrives as a string; parsing it as a float would round."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_IP_CHECK_BODY)

    with _client(handler) as client:
        result = client.ip_check.check("8.8.8.8")

    assert result.charge.amount == "0.10"
    assert result.charge.as_decimal() == Decimal("0.10")


def test_check_sends_the_idempotency_key() -> None:
    """It is a billable POST — without the header a retry pays twice."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(200, json=_IP_CHECK_BODY)

    with _client(handler) as client:
        client.ip_check.check("8.8.8.8", idempotency_key="key-1")

    assert seen["idempotency-key"] == "key-1"


def test_check_reports_a_cached_answer_as_having_no_id() -> None:
    """A reused answer stores no row, so there is nothing to fetch later."""
    body = {**_IP_CHECK_BODY, "id": None, "cached": True}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with _client(handler) as client:
        result = client.ip_check.check("8.8.8.8")

    assert result.cached is True
    assert result.id is None


def test_quota() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/ip-check/quota")
        return httpx.Response(200, json=_QUOTA_BODY)

    with _client(handler) as client:
        quota = client.ip_check.quota()

    assert quota.free_available == 2
    assert quota.price_as_decimal() == Decimal("0.10")


def test_history_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["limit"] == "10"
        assert request.url.params["offset"] == "20"
        return httpx.Response(200, json=_HISTORY_BODY)

    with _client(handler) as client:
        page = client.ip_check.list(limit=10, offset=20)

    assert page.total == 42
    assert page.checks[0].ip == "8.8.8.8"


def test_get_by_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(
            "/ip-check/9f1b0c2e-0000-4000-8000-000000000001"
        )
        return httpx.Response(200, json=_IP_CHECK_BODY)

    with _client(handler) as client:
        result = client.ip_check.get("9f1b0c2e-0000-4000-8000-000000000001")

    assert result.id == "9f1b0c2e-0000-4000-8000-000000000001"


@pytest.mark.asyncio
async def test_async_resource_mirrors_the_sync_one() -> None:
    seen: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path.endswith("/quota"):
            return httpx.Response(200, json=_QUOTA_BODY)
        if request.method == "GET" and request.url.path.endswith("/ip-check"):
            return httpx.Response(200, json=_HISTORY_BODY)
        return httpx.Response(200, json=_IP_CHECK_BODY)

    async with _async_client(handler) as client:
        checked = await client.ip_check.check("8.8.8.8", idempotency_key="k")
        quota = await client.ip_check.quota()
        page = await client.ip_check.list(limit=5, offset=0)
        fetched = await client.ip_check.get("9f1b0c2e-0000-4000-8000-000000000001")

    assert checked.verdict == "clean"
    assert quota.entitled == 3
    assert page.total == 42
    assert fetched.id == "9f1b0c2e-0000-4000-8000-000000000001"
    assert [m for m, _ in seen] == ["POST", "GET", "GET", "GET"]


class TestVendorMetricDescriptors:
    """The three fields that say what a source's numbers actually are.

    Worth a test of their own: a caller putting sources side by side reads
    these to decide whether the comparison is meaningful at all, and a
    silently dropped field turns an honest table into a misleading one.
    """

    def test_descriptors_are_parsed(self) -> None:
        measured, derived = (
            IpCheckVendor.from_dict(entry) for entry in _IP_CHECK_BODY["vendors"]
        )

        assert (measured.score_metric, measured.risk_metric) == (
            "scamalytics_score",
            "scamalytics_risk",
        )
        assert measured.score_derived is False
        assert derived.score_derived is True
        assert derived.score_metric is None

    def test_a_body_without_them_still_parses(self) -> None:
        """The SDK is pinned by callers and outlives the API it was cut for."""
        vendor = IpCheckVendor.from_dict(
            {"vendor": "ipdata", "label": "ipdata.co", "status": "unavailable"}
        )

        assert (vendor.score_metric, vendor.risk_metric) == (None, None)
        assert vendor.score_derived is False


def test_sources_reports_every_list_including_the_silent_ones() -> None:
    """A table of hits alone cannot be told from a corpus that never loaded."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/ip-check/sources")
        assert json.loads(request.content) == {"ip": "1.10.16.42"}
        return httpx.Response(200, json=_SOURCES_BODY)

    with _client(handler) as client:
        survey = client.ip_check.sources("1.10.16.42")

    listed, silent = survey.listings
    assert (listed.source, listed.listed, listed.network) == (
        "spamhaus_drop",
        True,
        "1.10.16.0/20",
    )
    assert listed.claim == "blocklist"
    assert listed.attribution == "The Spamhaus Project"
    assert listed.synced_at is not None
    # Silent, and honest about never having loaded.
    assert (silent.listed, silent.network, silent.synced_at) == (False, None, None)


def test_sources_says_when_no_vendor_rows_were_available() -> None:
    """Absent because nothing was asked, not because all three failed."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_SOURCES_BODY)

    with _client(handler) as client:
        survey = client.ip_check.sources("1.10.16.42")

    assert survey.cached_check is None


def test_sources_carries_cached_vendor_rows_when_they_exist() -> None:
    warm = {
        **_SOURCES_BODY,
        "cached_check": {
            "vendors": _IP_CHECK_BODY["vendors"],
            "verdict": "risky",
            "risk_score": 75,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=warm)

    with _client(handler) as client:
        survey = client.ip_check.sources("1.10.16.42")

    assert survey.cached_check is not None
    assert survey.cached_check.risk_score == 75
    assert [v.vendor for v in survey.cached_check.vendors] == ["scamalytics", "ipdata"]


@pytest.mark.asyncio
async def test_sources_async() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/ip-check/sources")
        return httpx.Response(200, json=_SOURCES_BODY)

    async with _async_client(handler) as client:
        survey = await client.ip_check.sources("1.10.16.42")

    assert survey.ip == "1.10.16.42"
    assert len(survey.listings) == 2
