# Habiwise

**habiwise.**

Your home. Your data. Your intelligence.

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence. The repository currently provides a Python
development foundation. Device connectivity, forecasts and recommendations are
part of the [product vision](docs/vision.md).

Build for one, design for many. Fun is a feature.

The brand palette pairs dark green `#152820` with mint `#A7E1CA`.

## Development

Use Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/)
0.13.9. The initial targets are Linux and 64-bit Raspberry Pi OS. From the
repository root, install from the committed lockfile and run the same checks
as CI.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

See the [contribution guide](CONTRIBUTING.md) for change and compatibility
policies, the [security policy](SECURITY.md) for private reporting, and the
[changelog](CHANGELOG.md) for project changes.

Habiwise is licensed under [PolyForm Noncommercial 1.0.0](LICENSE).
