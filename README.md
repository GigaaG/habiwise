# Habiwise

**habiwise.**

Your home. Your data. Your intelligence.

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence. The first read-only slice discovers
configured measurement capabilities from simulated sources. Device
connectivity, forecasts and recommendations are part of the
[product vision](docs/vision.md).

Build for one, design for many. Fun is a feature.

The brand palette pairs dark green `#152820` with mint `#A7E1CA`.

## Capability discovery example

From the repository root, run the example with Python 3.12 and uv.

```sh
uv run --locked python -m habiwise.example
```

The simulated multisensor reports indoor and garden temperatures and living
room humidity. A separate hall sensor also reports temperature, and the offline
attic sensor remains listed as unavailable. The disabled spare channel is
filtered out. The example uses fixed measurements and timestamps and runs
locally without hardware or credentials. See the [discovery contract](docs/architecture.md#read-only-capability-discovery).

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
