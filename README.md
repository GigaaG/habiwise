<h1 align="center">
  <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="480">
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong></p>

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence.

## What it does today

Habiwise turns weather, energy, solar, traffic and household information into
calm, explained advice. Everything runs on your own computer; providers are
contacted only when you ask. Each line below is a summary: the
[feature guide](docs/features.md) holds the full detail, limits and validation
status, and the [system overview](docs/system-overview.md) shows how the parts fit.

| Area | In short | Status |
| --- | --- | --- |
| **Morning Studio** | A TV-style Dutch morning briefing in the browser: weather, rain radar, electricity prices, commute, news and waste, with advice and its reasoning. | Prototype, partly live-tested |
| **Weather** | Official KNMI and community station readings, a 48-hour forecast and an offline archive you can query. | Live-tested |
| **Solar** | Offline sun position, a modelled production forecast for your roof and a visual setup wizard. | Early, offline-checked |
| **Energy and appliances** | Zonneplan prices and a joint plan for dishwasher, washing machine and more, set up with a wizard. | Early, offline-checked |
| **Commute** | Drive time, route alternatives, traffic events and a leave-now-or-later advisor. | Live-tested |
| **Household** | HVC waste collection dates and a home profile with Dutch address lookup. | Early |
| **Simulator** | Try capability discovery on a fictional household, with no devices or accounts. | Available |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/system-overview-dark.svg">
    <img src="docs/assets/system-overview-light.svg" alt="How Habiwise fits together: data comes in only when you ask, is worked out and kept on your computer, and shows up in Morning Studio, the setup wizards and the command line." width="480">
  </picture>
  <br><sub><a href="docs/system-overview.md">System overview</a>: which box is which code</sub>
</p>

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
