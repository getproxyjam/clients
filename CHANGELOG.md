# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `ProxyJamAPIError.code` and the exception message are now read from the API's error body,
  `{"error": {"code", "message", ...}}`. `code` used to be `None` for every API error and the
  message was the printed `error` object. `response_body` is still the whole body.

### Changed

- `proxies.rotate_credentials(order_id)` with neither `ips` nor `passwords` now gets a new random
  password from the server (the login stays); it used to be refused with a 422.

## [0.5.0] - 2026-09-22

### Changed

- `proxies.check(order_id)` no longer accepts `http_client`. It reads the credentials off the
  order and opens its own client through that proxy, so a client routed elsewhere could only
  misreport; `proxies.check_endpoint(...)` keeps `http_client` for a client you routed yourself.
  `timeout` now bounds the whole probe in both.
- Credentials are redacted from `ProxyCheck.error` in their percent-encoded form as well as raw.

### Removed

- `ProxyOffer.city` and `ProxyOffer.region` are gone. Every offer now carries
  `locations: list[OfferLocation]`, the `{region, city}` pairs its ISP serves. The order is still
  placed by ISP (`offer_id`), so a location narrows which ISP you choose between but never pins the
  proxy's IP to that city.

### Added

- `catalog.list()` accepts `region`, usable together with or separately from `city`, to narrow the
  offered ISPs by location. Raises `PermissionError` (403) while location filtering is not enabled
  for the account.
- `OfferLocation` type, exported from the package root.

### Requires

- `proxies.check()`, `proxies.check_endpoint()` and `ip_check.*` need the backend release that
  ships the IP-check endpoints. Against an older server `check()` reports `ok=False` with
  `answered 404`, and `ip_check.*` raise `NotFoundError`.
- `catalog.list(region=..., city=...)` needs the backend release that ships ISP/city filtering to
  have any effect. Against an older server that predates the params, `region`/`city` are unknown
  query keys and are silently ignored — the catalog comes back unfiltered, not an error. Against a
  server that has the params but has `isp.city.enable` off for your account, both raise
  `PermissionError` (403).

## [0.4.0] - 2026-09-03

### Added

- `proxies.check(order_id)` and `proxies.check_endpoint(...)` send one request through a proxy and
  report the measured exit address, the latency and whether it worked. A proxy that does not answer
  returns `ok=False` with the reason in `error` rather than raising, since a dead proxy is the
  result of a check. Credentials never appear in the returned error.
- `ProxyCheck` result type, exported from the package root.
- Optional `socks` extra (`pip install "proxyjam[socks]"`), needed only to check a SOCKS proxy.

### Documentation

- The README now documents `ip_check`, which has been present since 0.3.0 but went unlisted in the
  API reference and the data models.

## [0.3.0] - 2026-09-01

### Added

- `ProxyOffer` exposes `city` and `region`. A `city` of `None` means the offer is not
  pinned to one and the provider picks a location within the country.
- `catalog.list()` accepts `city` to return only offers pinned to that city.

## [0.2.0] - 2026-08-22

### Changed

- The SDK module is now imported as `proxyjam`, matching the package name on PyPI and the
  examples in the documentation. `from client import ...` keeps working through a deprecated
  re-export shim, which will be removed in a future major release.

### Added

- `catalog.list()` accepts `currency` (`USD` or `STAR`) to pick the price currency to render.

## [0.1.0] - 2026-06-13

### Added

- Synchronous `ProxyJamClient` and asynchronous `AsyncProxyJamClient`, with `from_env()` and
  context-manager support.
- Resources: `catalog`, `orders`, `proxies`, `wallets`, `webhooks`.
- Fully typed, immutable response models with `from_dict` parsing and `Decimal` helpers for money.
- Idempotency support on order creation and `limit`/`offset` pagination on list endpoints.
- Complete exception hierarchy for API and transport errors.

[Unreleased]: https://github.com/getproxyjam/clients/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/getproxyjam/clients/releases/tag/v0.5.0
[0.4.0]: https://github.com/getproxyjam/clients/releases/tag/v0.4.0
[0.3.0]: https://github.com/getproxyjam/clients/releases/tag/v0.3.0
[0.2.0]: https://github.com/getproxyjam/clients/releases/tag/v0.2.0
[0.1.0]: https://github.com/getproxyjam/clients/releases/tag/v0.1.0
