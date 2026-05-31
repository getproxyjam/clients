# ProxyJam Python SDK

Official Python client for the [ProxyJam API](https://docs.proxyjam.com).

## Install

```bash
pip install proxyjam
```

Requires Python 3.13+.

## Usage

```python
from client import ProxyJamClient

with ProxyJamClient(api_key="pj_live_...") as proxyjam:
    # Browse the catalog
    catalog = proxyjam.catalog.list()

    # Check wallet balances
    balances = proxyjam.wallets.list()
    usd = proxyjam.wallets.get_balance("USD")

    # List your orders
    orders = proxyjam.orders.list()
```

The client reads its key from the `PROXYJAM_API_KEY` environment variable when
constructed via `ProxyJamClient.from_env()`.

### Async

```python
import asyncio
from client import AsyncProxyJamClient


async def main() -> None:
    async with AsyncProxyJamClient(api_key="pj_live_...") as proxyjam:
        catalog = await proxyjam.catalog.list()
        print(catalog)


asyncio.run(main())
```

## Authentication

Pass your API key to the client. Keys are sent in the `X-API-Key` header. See the
[authentication guide](https://docs.proxyjam.com/overview/authentication) for how to
generate and manage keys.

## Errors

All API failures raise subclasses of `ProxyJamError` (`AuthenticationError`,
`PermissionError`, `NotFoundError`, `ConflictError`, `RateLimitError`, `ValidationError`,
`ServerError`, and the transport errors `ProxyJamConnectionError` / `ProxyJamTimeoutError`).

## Development

```bash
pip install -e ".[dev]"
pytest
```

## License

[MIT](LICENSE)
