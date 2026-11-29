<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="ProxyJam Python SDK — official typed sync and async client for the ProxyJam API. One module, one dependency. pip install proxyjam.">
</p>

<p align="center">
  <a href="https://pypi.org/project/proxyjam/"><img src="https://img.shields.io/pypi/v/proxyjam.svg" alt="PyPI"></a>
  <a href="https://pypi.org/project/proxyjam/"><img src="https://img.shields.io/pypi/pyversions/proxyjam.svg" alt="Python"></a>
  <a href="https://github.com/getproxyjam/clients/actions/workflows/ci.yml"><img src="https://github.com/getproxyjam/clients/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT"></a>
  <a href="https://docs.proxyjam.com"><img src="https://img.shields.io/badge/docs-docs.proxyjam.com-0066FF.svg" alt="Docs"></a>
</p>

Official Python client for the [ProxyJam API](https://docs.proxyjam.com) — buy, provision, and
manage proxies from your own code.

## Features

- **Sync and async** — `ProxyJamClient` and `AsyncProxyJamClient` expose the same surface.
- **Fully typed** — every response is a frozen `dataclass`, so editors and type checkers know your data.
- **Idempotent order creation** — pass an `idempotency_key` and retry safely.
- **Complete error hierarchy** — every HTTP and transport failure maps to a specific exception.
- **Cursor-free pagination** — simple `limit`/`offset` with a `total` count.
- **Tiny footprint** — a single module with one dependency ([`httpx`](https://www.python-httpx.org/)).
- **Bring your own HTTP client** — inject a configured `httpx.Client` / `httpx.AsyncClient` for
  proxies, custom transports, or connection pooling.

## Requirements

- Python **3.13+**
- An API key — generate one from your dashboard (see the
  [authentication guide](https://docs.proxyjam.com/overview/authentication)).

## Installation

```bash
pip install proxyjam
```

The module is imported as `proxyjam`. Releases up to 0.1.x installed it as `client`; that name
still works as a deprecated alias and will be removed in a future major release.

## Quickstart

### Synchronous

```python
from proxyjam import ProxyJamClient

with ProxyJamClient(api_key="pj_live_...") as proxyjam:
    # Browse the catalog
    catalog = proxyjam.catalog.list()

    # Check wallet balances
    balances = proxyjam.wallets.list()
    usd = proxyjam.wallets.get_balance("USD")
    print(usd.as_decimal())

    # List your orders
    orders = proxyjam.orders.list(limit=20)
    print(orders.total)
```

### Asynchronous

```python
import asyncio

from proxyjam import AsyncProxyJamClient


async def main() -> None:
    async with AsyncProxyJamClient(api_key="pj_live_...") as proxyjam:
        catalog = await proxyjam.catalog.list(kind="datacenter", country="US")
        for group in catalog.kinds:
            print(group.kind, len(group.offers))


asyncio.run(main())
```

### Load the key from the environment

`from_env()` reads `PROXYJAM_API_KEY` and forwards any extra keyword arguments to the constructor:

```python
import os

os.environ["PROXYJAM_API_KEY"] = "pj_live_..."

with ProxyJamClient.from_env(timeout=10.0) as proxyjam:
    ...
```

## Configuration

Both clients accept the same arguments:

| Argument | Default | Description |
| --- | --- | --- |
| `api_key` | _(required)_ | Your API key. Sent in the `X-API-Key` header. A blank key raises `ValueError`. |
| `base_url` | `https://api.proxyjam.com/public/v1` | API root. A trailing slash is trimmed. |
| `timeout` | `30.0` | Seconds, or an [`httpx.Timeout`](https://www.python-httpx.org/advanced/timeouts/). |
| `user_agent` | `proxyjam-python/<version>` | Value of the `User-Agent` header. |
| `default_headers` | `None` | Extra headers added to every request. |
| `http_client` | `None` | A pre-built `httpx.Client` / `httpx.AsyncClient`. When supplied, the SDK does **not** close it for you. |

Close the client with the context manager (recommended) or explicitly — `client.close()` for the
sync client, `await client.aclose()` for the async one. After closing, calling a resource method
raises `ProxyJamError`.

## Authentication

Pass your key as `api_key`; the SDK sends it in the `X-API-Key` header on every request — never in
the URL or body. See the
[authentication guide](https://docs.proxyjam.com/overview/authentication) for how to generate,
rotate, and revoke keys.

## API reference

Resources are reached as attributes of the client: `proxyjam.catalog`, `proxyjam.orders`,
`proxyjam.proxies`, `proxyjam.wallets`, `proxyjam.webhooks`, `proxyjam.ip_check`. On the async
client every method is a coroutine with an identical signature; just `await` it.

### Catalog

| Method | Returns | Description |
| --- | --- | --- |
| `catalog.list(*, kind=None, country=None, city=None, region=None, is_available=None, currency=None)` | `Catalog` | List proxy offers, optionally filtered by kind, country, availability, or `city`/`region` (usable separately or together). These narrow which ISPs are offered — orders are still placed by ISP, so the proxy comes from that ISP's pool and a specific city is never guaranteed. Needs a backend release that ships ISP/city filtering: an older server that predates `city`/`region` ignores them as unknown query params and returns the catalog unfiltered; a server that has them but has location filtering off for your account raises `PermissionError` (403). `currency` selects the price currency (`USD` or `STAR`). |

### Orders

| Method | Returns | Description |
| --- | --- | --- |
| `orders.create(*, offer_id, quantity=1, period_days=30, payment_method="wallet", payment_currency=None, promo_code=None, auto_renew=False, tarification_index=None, idempotency_key=None)` | `list[Order]` | Place an order. Returns one `Order` per provisioned unit. See [Idempotency](#idempotency). |
| `orders.list(*, limit=50, offset=0)` | `OrderList` | List your orders, most recent first. |
| `orders.get(order_id)` | `Order \| MobileProxy` | Fetch one order. Mobile rotating orders return a live `MobileProxy` snapshot. |
| `orders.set_auto_renew(order_id, enabled)` | `Proxy \| MobileProxy` | Enable or disable auto-renewal. |
| `orders.extend(order_id, *, months)` | `Proxy` | Extend the proxy's billing period. |
| `orders.buy_bandwidth(order_id, *, gigabytes)` | `Proxy` | Add bandwidth to a metered proxy. |
| `orders.traffic_usage(order_id)` | `TrafficUsage` | Traffic usage for a single order. |
| `orders.traffic_summary()` | `TrafficUsage` | Aggregated traffic usage across your account. |

```python
created = proxyjam.orders.create(
    offer_id=42,
    quantity=2,
    period_days=30,
    payment_method="wallet",
    idempotency_key="b3f1c2a4-...",
)
for order in created:
    print(order.id, order.status)
```

### Proxies

Operations on a provisioned proxy, addressed by its `order_id`. Methods that return `MobileProxy`
apply to **mobile rotating** proxies; the rest apply to other proxy types.

| Method | Returns | Description |
| --- | --- | --- |
| `proxies.reset_ip(order_id)` | `MobileProxy` | Rotate the proxy's IP now. |
| `proxies.rotate_credentials(order_id, *, ips=None, passwords=None)` | `MobileProxy` | Replace allowed IPs and/or passwords; with neither, the server issues a new random password and keeps the login. |
| `proxies.rotate_signature(order_id, signature)` | `MobileProxy` | Change the device signature. |
| `proxies.set_tags(order_id, tags)` | `MobileProxy` | Replace the proxy's tags. |
| `proxies.release(order_id)` | `MobileProxy` | Release the proxy. |
| `proxies.set_whitelist(order_id, ips)` | `Proxy` | Replace the IP allowlist. |
| `proxies.change_protocol(order_id, protocol)` | `Proxy` | Switch protocol (e.g. `HTTP`, `SOCKS5`). |
| `proxies.sync(order_id)` | `Proxy` | Re-sync proxy state from the backend. |
| `proxies.signatures()` | `list[str]` | List available mobile signatures. |
| `proxies.check(order_id, *, timeout=15.0)` | `ProxyCheck` | Send one request through the order's proxy and report the exit address and latency. |
| `proxies.check_endpoint(*, host, port, username=None, password=None, protocol="HTTP", order_id=None, timeout=15.0, http_client=None)` | `ProxyCheck` | The same check against credentials you already hold; pass `http_client` to probe with a client you routed yourself. |

#### Checking that a proxy works

`proxies.check()` reads the credentials off the order, sends one request through the proxy, and
reports the address our API saw it arrive from. The exit address is measured rather than
asserted, so a passing check is evidence the proxy carries traffic.

```python
result = proxyjam.proxies.check("ord_...")

if result.ok:
    print(result.exit_ip, result.latency_ms)
else:
    print("not usable:", result.error)
```

A proxy that does not answer comes back as `ok=False` with the reason in `error`, because a dead
proxy is the *result* of a check and not a failure of the call. Exceptions stay for your own
mistakes: an unknown order raises `NotFoundError`, an order with nothing provisioned yet raises
`ProxyJamError`, and a rejected key raises `AuthenticationError`. Credentials are never included
in `error`.

Checking a **SOCKS** proxy needs the optional extra:

```sh
pip install "proxyjam[socks]"
```

### IP checks

Scores a public address against three independent reputation sources. Billable — see
[IP reputation](https://docs.proxyjam.com/overview/ip-reputation) for the pricing and the free
allowance. This is about an address's *reputation*; to find out whether a proxy works, use
`proxies.check()` above.

| Method | Returns | Description |
| --- | --- | --- |
| `ip_check.check(ip, *, idempotency_key=None)` | `IpCheck` | Score one address. Pass a key so a retry replays the original answer instead of paying twice. |
| `ip_check.quota()` | `IpCheckQuota` | Free checks left, and what a paid one costs. |
| `ip_check.list(*, limit=50, offset=0)` | `IpCheckList` | Past checks, newest first. |
| `ip_check.get(check_id)` | `IpCheck` | One past check in full. |

```python
quota = proxyjam.ip_check.quota()
print(quota.free_available, quota.price_as_decimal())

result = proxyjam.ip_check.check("8.8.8.8", idempotency_key="b3f1c2a4-...")
print(result.verdict, result.risk_score)
```

### Wallets

| Method | Returns | Description |
| --- | --- | --- |
| `wallets.list()` | `list[WalletBalance]` | All wallet balances. |
| `wallets.get_balance(currency)` | `WalletBalance` | Balance for one currency, e.g. `"USD"`. |
| `wallets.transactions(currency, *, limit=50, offset=0)` | `TransactionList` | Paginated transaction history. |
| `wallets.get_transaction(transaction_id)` | `Transaction` | A single transaction. |

### Webhooks

| Method | Returns | Description |
| --- | --- | --- |
| `webhooks.list()` | `WebhookList` | List your webhook endpoints. |
| `webhooks.create(url, *, enabled=True)` | `WebhookEndpointWithSecret` | Register an endpoint. The signing secret is returned **once** — store it. |
| `webhooks.update(endpoint_id, *, url=None, enabled=None)` | `WebhookEndpoint` | Update an endpoint's URL or enabled flag. |
| `webhooks.delete(endpoint_id)` | `None` | Delete an endpoint. |
| `webhooks.send_test(endpoint_id)` | `WebhookTestResult` | Send a test delivery and return the attempt detail. |
| `webhooks.rotate_secret(endpoint_id, *, grace_seconds=86400)` | `WebhookEndpointWithSecret` | Issue a new signing secret, returned **once**. The old one keeps signing for `grace_seconds` (at most a day; `0` stops it at once); `previous_secret_expires_at` shows when it stops. |

```python
endpoint = proxyjam.webhooks.create("https://example.com/hooks/proxyjam")
print(endpoint.signing_secret)  # shown only at creation — persist it now
```

An endpoint that keeps failing switches itself off: `endpoint.enabled` is `False`,
`endpoint.disabled_reason` is `"auto_failures"` and `endpoint.disabled_at` says when. Turn it back
on with `webhooks.update(endpoint_id, enabled=True)` once the receiver is fixed.

## Idempotency

`orders.create()` accepts an `idempotency_key`. The SDK sends it both as the `Idempotency-Key`
header and in the request body, so a retried call with the same key returns the original result
instead of placing a second order. Reusing a key with a **different** payload raises
`ConflictError`. Use a fresh UUID per logical order:

```python
import uuid

key = str(uuid.uuid4())
order = proxyjam.orders.create(offer_id=42, idempotency_key=key)
```

See the [idempotency guide](https://docs.proxyjam.com/overview/idempotency) for the full list of
idempotent endpoints.

## Pagination

List endpoints take `limit` (default `50`) and `offset` (default `0`) and return a wrapper with a
`total` count. Page by advancing the offset:

```python
offset, page_size = 0, 100
while True:
    page = proxyjam.orders.list(limit=page_size, offset=offset)
    for order in page.orders:
        ...
    offset += page_size
    if offset >= page.total:
        break
```

## Error handling

Every failure is a subclass of `ProxyJamError`, so a single `except` can catch them all. HTTP
errors (`ProxyJamAPIError`) carry `status_code`, `code`, `request_id`, and `response_body`.

| Exception | Raised when |
| --- | --- |
| `ProxyJamError` | Base class for everything below. |
| `ProxyJamAPIError` | Any HTTP error response (base for the rows below). |
| `AuthenticationError` | `401` — missing or invalid API key. |
| `PermissionError` | `403` — authenticated but not authorized. |
| `NotFoundError` | `404` — resource does not exist. |
| `ConflictError` | `409` — idempotency mismatch or state conflict. |
| `ValidationError` | `400` / `422` — invalid request body or params. |
| `RateLimitError` | `429` — rate limit exceeded; check `.retry_after` (seconds). |
| `ServerError` | `5xx` — backend failure. |
| `ProxyJamTransportError` | Network failure — no HTTP response was received. |
| `ProxyJamTimeoutError` | The request timed out. |
| `ProxyJamConnectionError` | DNS, TCP, or TLS failure. |

```python
from proxyjam import ProxyJamClient, RateLimitError, ProxyJamAPIError

with ProxyJamClient.from_env() as proxyjam:
    try:
        proxyjam.orders.create(offer_id=42)
    except RateLimitError as e:
        print("slow down; retry after", e.retry_after)
    except ProxyJamAPIError as e:
        print(e.status_code, e.code, e.request_id)
```

## Data models

Responses are immutable `dataclass`es (`frozen`, `slots`, keyword-only). Each has a `from_dict`
constructor, and most keep the original payload on `.raw` for fields the SDK doesn't model yet.

- **Orders & proxies:** `Order`, `OrderList`, `Proxy`, `MobileProxy`, `ProxyCheck`
- **Traffic:** `TrafficUsage`, `TrafficUsageSummary`, `TrafficUsagePoint`
- **Billing:** `WalletBalance` (`.as_decimal()`), `Transaction` (`.amount_as_decimal()`), `TransactionList`
- **Catalog:** `Catalog`, `ProxyOffersByKind`, `ProxyOffer`, `OfferLocation`
- **Webhooks:** `WebhookEndpoint`, `WebhookEndpointWithSecret`, `WebhookList`, `WebhookDelivery`,
  `WebhookDeliveryAttempt`, `WebhookDeliveryDetail`, `WebhookTestResult`
- **IP checks:** `IpCheck`, `IpCheckCharge`, `IpCheckVendor`, `IpCheckSignals`, `IpCheckQuota`,
  `IpCheckSummary`, `IpCheckList`

Monetary amounts are exposed as strings and converted to `Decimal` on demand to avoid float
rounding:

```python
balance = proxyjam.wallets.get_balance("USD")
if balance.as_decimal() < 5:
    print("top up your wallet")
```

## Development

```bash
pip install -e ".[dev]"
pytest -v
```

Tests run entirely against `httpx.MockTransport` — no network access or API key required.

## Contributing

Bug reports and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Security

Found a vulnerability? Please follow the process in [SECURITY.md](SECURITY.md) — do not open a
public issue.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © proxyjam
