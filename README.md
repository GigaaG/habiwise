<h1 align="center">
  <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="480">
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong></p>

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence.

## Available today

Try read-only capability discovery from the command line. The simulator
reports temperature and relative humidity for a fictional household and
shows when a configured sensor is unavailable. The demo runs locally with
no devices or accounts.

You can also configure a local home profile with a timezone and coordinates,
or resolve a Dutch address for offline reuse. [Address setup](docs/integrations/pdok.md)

An HVC waste collection calendar is implemented and tested with mocked
responses. Standalone access and acceptable automated use still need
verification before household use. [HVC integration](docs/integrations/hvc.md)

## Try it locally

From the repository root with Python 3.12 and uv, run:

```sh
uv run --locked python -m habiwise.example integrations.example.toml
```

[Get started](docs/getting-started.md) · [Explore the simulator](docs/integrations/simulator.md)

## Where it's headed

Device connectivity, forecasts and recommendations are planned. [Read the product vision](docs/vision.md).

*Build for one, design for many. Fun is a feature.*

---

[Configuration](docs/configuration.md) · [Contributing](CONTRIBUTING.md) ·
[Changelog](CHANGELOG.md) · [Security](SECURITY.md) ·
[PolyForm Noncommercial 1.0.0](LICENSE)
