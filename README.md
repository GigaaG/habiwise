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
- **Weather Intelligence:** Live station measurements, a 48-hour forecast and a
  local archive you can query offline. [See below](#weather-intelligence)
- **Household Information:** Retrieve address-specific HVC waste collection
  dates. Standalone connectivity was verified for one household; recurring
  automated use remains pending provider clarification. [HVC integration](docs/integrations/hvc.md)
- **Capability Discovery:** Explore temperature, relative humidity and sensor
  availability with a fictional household simulator. No physical devices
  or accounts required. [Simulator guide](docs/integrations/simulator.md)

## Weather Intelligence

Know what the weather is doing around your home, what is coming and, in time,
what it means for you. Measurements stay on your machine and every number says
where it came from.

<p align="center">
  <img src="docs/assets/weather-outside.svg" alt="What's happening outside? Official KNMI station readings, community stations from WOW, an offline archive and nearby stations by direction, all available today." width="280">
  <img src="docs/assets/weather-next.svg" alt="What's coming next? A 48-hour hourly forecast with a freshness check and sunrise, golden hour and daylight are available today. Solar production forecasts are planned." width="280">
  <img src="docs/assets/weather-home.svg" alt="What does it mean for your home? Your home sets the context today. A daily Morning Briefing, advice with its reasoning and energy and comfort timing are planned." width="280">
</p>

### What's happening outside?

- **Look at the stations around you.** Read recent measurements from official
  KNMI stations and from community stations on WOW. Habiwise can choose a local
  set with an official reference where one exists and spread it by direction, so
  one dense street does not drown out the rest.
  [Station discovery](docs/integrations/weather-stations.md) ·
  [KNMI observations](docs/integrations/knmi-edr.md) ·
  [WOW](docs/integrations/wow.md)
- **Keep what you chose.** Archive selected stations in local SQLite and ask
  later what was known, and when. Corrections are kept as history, not
  overwritten. Import bounded KNMI history, or your own WOW files, with the
  same provenance. [Observation archive](docs/observation-archive.md)
- **Stay current without polling.** Listen for KNMI file notifications in an
  explicit, bounded session and fetch only the announced windows. Updates are
  combined, corrections are revisited and missed ticks from the last seven
  days are recovered. All commands share one request gate per archive, to
  respect the provider's limits. There is no background service
  yet. [How collection works](docs/weather-data-collection.md) ·
  [Gap recovery](docs/weather-data-recovery.md)

### What's coming next?

- **A 48-hour forecast.** Current conditions and an hourly forecast from
  Open-Meteo using KNMI HARMONIE AROME Netherlands. Habiwise checks freshness
  before it shows anything. [Forecast guide](docs/integrations/open-meteo.md)
- **Light, to the minute.** Sunrise, sunset, twilight, golden and blue hours
  and daylight duration, calculated offline for your home.
  [Solar geometry](docs/solar-geometry.md)
- **Planned:** solar production forecasts for your roof.

### What does it mean for your home?

Your home's location and timezone already shape the solar and forecast
calculations. Turning
weather into advice you can act on is the next step and is **planned, not
available yet**: a daily Morning Briefing, recommendations that explain their
reasoning and uncertainty, and energy and comfort timing. See the
[product vision](docs/vision.md).

### Built to be trusted

- **Explicit and bounded.** Commands that contact a provider preview first,
  run on request and stay within documented request and time limits.
- **Honest about time.** If the computer's clock looks wrong, Habiwise refuses
  to write time-dependent data instead of storing it under the wrong time.
  `time-status` shows why. [Time integrity](docs/time-integrity.md)
- **Careful with your keys.** Your KNMI keys stay in the environment, are
  rejected as station options and are redacted in output.
- **Confirm what you fetch.** `process-knmi --expect-group` makes a request only
  for the group you reviewed in the preview.

### Validation status

| Capability | Status |
| --- | --- |
| Station catalogue, nine Berkhout parameters, WOW snapshot (1,282 stations) | Verified live by the maintainer on Windows, 2026-12-14 |
| Combined KNMI EDR and WOW station discovery | Verified live on Windows at the pre-hardening baseline |
| KNMI notification sample | Both event types received on Windows; filename validity matched the source file and EDR |
| Local archive (KNMI and WOW), historical KNMI import, bounded refresh | Verified live on Windows; the original archive on 2026-12-14 |
| KNMI event collection and gap recovery | Verified live on Windows with one station: two broker sessions, two genuine events, three EDR requests |
| Reconnect backoff and session-loss reconciliation in `collect-knmi` | Offline tests only |
| Time integrity, group confirmation, credential protection, one message limit | Offline tests only. Awaiting independent review |
| Broker redelivery, expired-session recovery, provider rate limits, Raspberry Pi operation | Not verified |

Windows validation does not establish Raspberry Pi reliability.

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
