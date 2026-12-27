<h1 align="center">
  <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="480">
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong></p>

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence.

## What it does today

Habiwise turns weather, energy, solar, traffic and household information into
calm, explained advice, and Morning Studio puts it on one screen. Everything
runs on your own computer; providers are contacted only when you ask. The
picture shows what is built and how the parts feed each other; the
[feature guide](docs/features.md) holds the detail, limits and validation
status of each, and the [system overview](docs/system-overview.md) maps every
box to its code.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark) and (max-width: 640px)" srcset="docs/assets/system-overview-narrow-dark.svg">
    <source media="(max-width: 640px)" srcset="docs/assets/system-overview-narrow-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/system-overview-dark.svg">
    <img src="docs/assets/system-overview-light.svg" alt="Habiwise today. Providers deliver data only when you ask. On your computer, a rain nowcast, weather advice, a solar forecast, an appliance planner, a departure advisor, a waste calendar and news turn it, together with settings you chose such as your address, panels and appliances, into short advice that Morning Studio shows. The solar forecast feeds the appliance planner. A station archive is kept separately for offline queries." width="1000">
  </picture>
</p>

| Area | Status |
| --- | --- |
| Morning Studio, a TV-style Dutch briefing in the browser | Prototype, partly live-tested |
| Weather, with station readings, a 48-hour forecast and an offline archive | Live-tested |
| Commute: drive time, alternatives and traffic | Live-tested |
| Solar, energy and appliance timing, with two setup wizards | Early, offline-checked |
| Household: waste dates, address lookup, a fictional simulator | Early |

Not built yet: controlling devices, a background service, native apps and
advice that learns from your history. See [where it's headed](docs/vision.md).

<p align="center">
  <img src="docs/assets/morning-studio/mobility-traffic.jpg" alt="Morning Studio prototype with simulated data: a fictional route drawn at true shape shows an incident adding 49 minutes and two alternative routes; the advice is to work from home first and leave at 09:15." width="720">
  <br><sub>Morning Studio prototype, simulated scenario</sub>
</p>

## Your data stays yours

Measurements, archives and settings are stored on your computer. A provider
receives only what a request needs (a location for the forecast, a route for
traffic, an address for address and waste lookups, your own login for
Zonneplan) and only when you ask. Credentials can live in one private,
Git-ignored file ([local credentials](docs/configuration.md#local-credentials)).
Habiwise refuses to store time-dependent data under a clock it cannot trust.
Newer safeguards are offline-tested only: see the
[validation status](docs/validation-status.md) and [time integrity](docs/time-integrity.md).

## Try it locally

From the repository root, after following the [installation guide](docs/getting-started.md), run the simulator with Python 3.12 and uv:

```sh
uv run --locked python -m habiwise.example integrations.example.toml
```

[Get started](docs/getting-started.md) · [Explore the simulator](docs/integrations/simulator.md) · [Run Morning Studio](docs/morning-studio.md)

*Build for one, design for many. Fun is a feature.*

---

[Features](docs/features.md) · [System overview](docs/system-overview.md) ·
[Architecture](docs/architecture.md) · [Configuration](docs/configuration.md) ·
[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) ·
[Security](SECURITY.md) · [PolyForm Noncommercial 1.0.0](LICENSE)
