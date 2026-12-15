<h1 align="center">
  <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="480">
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong></p>

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence.

## Available today

- **Solar Intelligence:** Calculate solar position, sunrise, sunset, twilight,
  golden and blue hours, daylight duration and daily solar paths entirely
  offline. [Explore solar geometry](docs/solar-geometry.md)
- **Home Profile:** Configure your home's location and timezone, or resolve a
  Dutch address through PDOK for offline reuse. Address lookups stay on the
  documented PDOK endpoint. [Address setup](docs/integrations/pdok.md)
- **Weather Intelligence:** Request model-derived current conditions and a
  48-hour hourly forecast from Open-Meteo using KNMI HARMONIE AROME Netherlands.
  The CLI checks freshness before displaying a forecast.
  [Weather forecast guide](docs/integrations/open-meteo.md)
  List official KNMI stations and inspect recent station measurements on demand
  with an EDR API key. The maintainer verified catalogue retrieval and nine
  Berkhout measurement parameters on Windows on 2026-12-14.
  [KNMI observations guide](docs/integrations/knmi-edr.md)
  Retrieve one recent snapshot of community and official stations from WOW
  on demand. The maintainer verified a live snapshot of 1,282 WOW stations
  on Windows on 2026-12-14. [WOW integration guide](docs/integrations/wow.md)
  Select a local weather-station network with an official reference where
  available, directional coverage in dense local networks and a separate
  view of recent measurements.
  The maintainer verified combined KNMI EDR and WOW discovery on Windows at the
  pre-hardening baseline. [Station discovery guide](docs/integrations/weather-stations.md)
  Archive explicitly selected recent KNMI and WOW station measurements in local
  SQLite, query their retrieval and revision history offline, and use
  lightweight counts for a quick archive summary. The original archive was
  verified with live KNMI and WOW data on Windows on 2026-12-14.
  Preview and resume bounded historical KNMI EDR imports, validated live by
  the maintainer on Windows. Stream selected historical WOW observations from
  local gzip files and query their provenance offline.
  Preview or explicitly run a bounded KNMI station refresh. It reuses recent
  archived measurements and reports freshness, provider failures and when
  another request is allowed. The maintainer verified this workflow with live
  KNMI EDR data on Windows.
  [KNMI refresh guide](docs/integrations/knmi-edr.md#refresh-selected-observations)
  · [Observation archive guide](docs/observation-archive.md)
  Preview the KNMI MQTT subscription offline or explicitly listen for a small
  sample of file events. The maintainer received both event types on Windows
  and verified the filename validity against the source file and EDR.
  [KNMI notification guide](docs/integrations/knmi-notifications.md)
  Receive KNMI file events into the archive in an explicit, bounded session,
  then fetch only the announced windows for selected stations. Updates are
  combined, corrections are revisited, and temporary outages leave work queued.
  The managed `refresh-knmi`, `process-knmi` and `import-knmi` commands share
  one request gate per archive. Tested offline and validated live on Windows
  with one station: two broker sessions, one resumed, two genuine events, and
  event and recovery acquisition through three EDR requests. Broker redelivery,
  expired-session recovery and Raspberry Pi operation are not yet verified.
  Bounded `collect-knmi` sessions reconnect with limited backoff and
  retain reconciliation work for established selections after broker session
  loss. `recover-knmi` previews and queues missing recent ticks and eligible
  revisits offline. Acquisition uses the same request gate. There is no
  background service yet.
  [How weather data collection works](docs/weather-data-collection.md)
- **Household Information:** Retrieve address-specific HVC waste collection
  dates. Standalone connectivity was verified for one household; recurring
  automated use remains pending provider clarification. [HVC integration](docs/integrations/hvc.md)
- **Capability Discovery:** Explore temperature, relative humidity and sensor
  availability with a fictional household simulator. No physical devices
  or accounts required. [Simulator guide](docs/integrations/simulator.md)

## Try it locally

From the repository root, after following the [installation guide](docs/getting-started.md), run the simulator with Python 3.12 and uv:

```sh
uv run --locked python -m habiwise.example integrations.example.toml
```

[Get started](docs/getting-started.md) · [Explore the simulator](docs/integrations/simulator.md)

## Where it's headed

Morning Briefing, solar production forecasts, energy optimization, device connectivity and context-aware recommendations are planned. [Read the product vision](docs/vision.md).

*Build for one, design for many. Fun is a feature.*

---

[Configuration](docs/configuration.md) · [Contributing](CONTRIBUTING.md) ·
[Changelog](CHANGELOG.md) · [Security](SECURITY.md) ·
[PolyForm Noncommercial 1.0.0](LICENSE)
