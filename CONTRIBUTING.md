# Contributing

Thanks for your interest in improving the ProxyJam Python SDK.

This repository is the published, canonical home of the SDK. We develop it upstream and mirror
releases here. Issues and pull requests are welcome — a maintainer reviews them and syncs accepted
changes upstream so they flow back on the next publish.

## Ground rules

The SDK is intentionally a **single self-contained module** (`proxyjam.py`) with **one runtime
dependency**, `httpx`. Please keep it that way:

- No imports outside the standard library and `httpx`.
- No new runtime dependencies.
- Full type hints on all public functions, methods, and dataclasses.

## Development setup

Requires Python **3.13+**.

```bash
pip install -e ".[dev]"
pytest -v
```

Tests run against `httpx.MockTransport`, so they need no network access and no API key. CI runs the
same `pytest -v` on every push and pull request to `main`.

## Making a change

1. Fork the repo and create a branch from `main`.
2. Make your change in `proxyjam.py` and add or update tests in `test_client.py`.
3. Keep the style consistent with the surrounding code (PEP 8, ruff defaults). Format and type-check
   before pushing:
   ```bash
   ruff format . && ruff check . && mypy proxyjam.py
   ```
4. Make sure the suite is green: `pytest -v`.
5. Update `README.md` if you changed the public surface, and add an entry to `CHANGELOG.md` under
   `Unreleased`.
6. Open a pull request with a clear description of what changed and why.

## Releases

Maintainers publish to PyPI. A release bumps `__version__` in `proxyjam.py`, tags the commit
`vX.Y.Z`, and publishes a GitHub Release; the `Release` workflow then verifies the tag matches the
package version, runs the tests, builds the distribution, and uploads it to PyPI via trusted
publishing. Contributors do not need to publish anything.
