# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/getproxyjam/clients/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/getproxyjam/clients/releases/tag/v0.2.0
[0.1.0]: https://github.com/getproxyjam/clients/releases/tag/v0.1.0
