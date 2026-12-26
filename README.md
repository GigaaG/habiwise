<h1 align="center">
  <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="480">
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong></p>

Habiwise is an early-stage, source-available project for local-first,
privacy-focused home intelligence.

## Available today

- **Habiwise as a home service (early):** `python -m habiwise.serve` keeps every
  configured source fresh on its own rhythm, shows Morning Studio on the home
  network and updates it without a reload. A phone is paired once with a code and QR
  code on the screen in the house, then opens a settings page with the solar and
  appliance wizards, home, work and news setup and the state of every source; keys
  are never entered on the phone. One install script starts it at boot on Linux
  (Raspberry Pi) or at sign-in on Windows. Tested offline and in a cloud container,
  not yet on a Raspberry Pi or by a live smoke test at home.
  [Run it at home](docs/running-at-home.md)
- **Solar Intelligence:** Calculate solar position, sunrise, sunset, twilight,
  golden and blue hours, daylight duration and daily solar paths entirely
  offline. [Explore solar geometry](docs/solar-geometry.md)
- **Solar production in Morning Studio (early):** With a local
  `--solar solar.local.toml`, the Weer scene shows the expected output under each
  hour, the best moment and the energy still to come today; the Thuis scene adds an
  hourly production chart below the electricity prices on the same time axis. It
  stays hidden without a configured installation. Modelled gross production, not
  measured; checked offline and with fixture screenshots, not yet by a live
  smoke test. [Studio guide](docs/morning-studio.md#solar-production)
- **Solar-aware appliance timing (early):** With fresh modelled production and an
  optional `planning.local.toml`, Habiwise plans the dishwasher, washing machine and, when
  you list them, a dryer and a robot vacuum together at the lowest cost of the whole
  programme. It weighs purchase prices against what feeding solar power back would pay,
  and keeps your base load, cooking and main fuse in mind so heavy appliances take
  turns. Every assumption carries its origin (*standard* or *filled*); the feed-in price
  is not yet verified with Zonneplan, and no savings are claimed. Without a fresh
  forecast the advice stays price-only. Offline checked, not yet by a live smoke test.
  [Rules](docs/morning-studio.md#solar-aware-appliance-timing)
- **Solar setup wizard (first version):** Set up your panels visually instead of
  editing a file: three steps, in Dutch or English: confirm your home, tap the
  roofs with panels, and see your solar day. In the Netherlands direction and slope
  come from 3DBAG roof data; elsewhere you turn a compass arrow. Panel and inverter
  power you do not know are estimated, marked, and changeable later. [Wizard guide](docs/solar-wizard.md)
- **Appliance setup wizard (first version):** Choose your appliances (dishwasher,
  washing machine, dryer, robot vacuum) and tell Habiwise in plain words when each
  usually runs: in the daytime with the sun, at night ready for breakfast, in the
  evening or whenever. Exact times, energy per run and your main fuse are optional;
  what you leave open stays a marked estimate. The last screen shows your day
  planned with your stored prices and the modelled solar production, or an example
  that fits the season when those are missing, and says which. Both wizards use
  iOS-style switches, lists and time pickers in light or dark ([controls](docs/wizard-controls.md)). Run from the
  terminal; checked offline, not yet by the maintainer's smoke test. Detecting
  forgotten appliances from your consumption is planned, not built.
  [Wizard guide](docs/appliance-wizard.md)
- **Solar production forecast (early, command line):** Describe your PV
  installation in a local file (any number of arrays, orientations, tilts and
  inverters; the model works anywhere, while weather coverage follows the
  configured KNMI model for the Netherlands and Belgium) and get modelled gross production for today
  and tomorrow: per hour, per array, with remaining energy today, the peak
  hour and a cloud-free reference. Built on the stored weather forecast, with
  no extra requests, no inverter and no hardware. Missing data is shown as
  unknown, never as zero, and estimated values stay labelled. Verified against
  pvlib reference calculations and offline tests only: accuracy has not been
  checked against measured production, shading is not modelled, and
  advice that uses it is planned. [Solar forecast guide](docs/solar-forecast.md)
- **Measured solar production (early, command line):** Store what your Growatt
  plant produced (daily energy and the five-minute curve) locally and compare it
  with the forecast, hour by hour. Read-only, careful with the provider's request
  limits. Offline tests only: not yet tried on a real account, and it says nothing
  about household consumption. [Growatt guide](docs/integrations/growatt.md)
- **Home Profile:** Configure your home's location and timezone, or resolve a
  Dutch address through PDOK for offline reuse. Address lookups stay on the
  documented PDOK endpoint. [Address setup](docs/integrations/pdok.md)
- **Weather Intelligence:** Live station measurements, a 48-hour forecast and a
  local archive you can query offline. [See below](#weather-intelligence)
- **Energy Intelligence (early):** Read your Zonneplan P1 meter totals,
  quarter-hour electricity prices, the daily gas price and the provider's
  sustainability score on demand, and review them offline from a local cache.
  Verified against simulated responses only: no live validation yet and the
  provider's API is unofficial. No background collection or control.
  [Zonneplan guide](docs/integrations/zonneplan.md)
- **Household Information:** Retrieve address-specific HVC waste collection
  dates. Morning Studio shows them as a card the evening before and the morning
  of a collection ("GFT buiten zetten") and, on *Thuis*, one card
  beside the charts on those two moments (nothing about waste on other days). A calendar that is out of date, from another
  address or has ended shows the same card as "Ophaaldagen onbekend" with one line on what is wrong. Standalone
  connectivity was verified for one household; automated retrieval is allowed by the
  maintainer, HVC's own conditions remain unconfirmed, the home service asks twice a day and a manual run stays opt-in
  (`--refresh-waste`, at most every 12 hours).
  [HVC integration](docs/integrations/hvc.md)
- **Network health (early, opt-in):** Every 6 hours (or 3, with the command) Habiwise
  checks that the internet is reachable, how fast connections start, how many attempts fail
  and whether name lookups work. The home service has a *Netwerk* switch (off by default) on
  the phone; Morning Studio *Thuis* shows a card only for a problem that lasts or was just
  solved. A read-only discovery command for the Ziggo SmartWifi modem exists for a first
  real check; modem data is not part of the checks yet. Verified with simulated
  measurements and imitated modem answers only. [Network health guide](docs/integrations/network-health.md), [Ziggo modem](docs/integrations/ziggo-modem.md)
- **Morning Studio prototype:** A calm, TV-style Dutch morning briefing in
  Edge. Its **Vandaag** mode shows your actual forecast, sunrise and sunset and
  Zonneplan electricity prices with clothing, umbrella, frost, dishwasher and
  washing-machine advice, each marked fresh, stale or unavailable. Travel time
  comes from your commute when configured (otherwise it stays a labelled
  demonstration). **Vandaag** follows the day: the first scene is named after the
  part of the day, commute advice disappears outside your commute window and on
  weekends and Dutch public holidays, and from 20:00 the summary looks at tomorrow.
  The **Nieuws** scene shows real headlines from the RSS feeds
  you configure (national and regional, for example NOS and NH Nieuws), with
  links to the publisher's page, and says so honestly when sources are stale or
  unavailable; without a news file it stays labelled fictional. The **Weer**
  scene shows the real KNMI rain radar for your household: the intensity now, a
  two-hour forecast, a practical statement such as "Over 20 minuten regen." and
  an animated regional map on a dark PDOK basemap (coastline, IJsselmeer, motorways
  and place names; the same map carries the **Onderweg** route; a **Bronnen & licenties** sheet lists every source and licence), after an explicit
  `--refresh-radar` (needs its own
  KNMI Open Data API key; checked offline and once against a real file, not yet
  smoke-tested live). Seven demonstration scenarios run on fictional data. News is early: photographs are off
  unless you enable them per source, no logos are shipped, and articles older
  than 24 hours (national) or 48 hours (regional) are left out.
  [Morning Studio](docs/morning-studio.md), [News feeds](docs/integrations/news-rss.md),
  [Rain radar](docs/integrations/knmi-radar.md)
- **Commute Intelligence (early, command line):** How long your drive takes now
  versus typical and free-flow, your preferred route next to the fastest, a
  later departure, and the NDW traffic events on your route in your direction.
  A deterministic advisor recommends leaving now, another route, leaving later
  or expecting delays by comparing arrival times, without inventing a cause.
  Read-only, on demand, at most four HERE requests per run. The command and
  advisor passed the maintainer's live smoke test. Morning Studio shows the
  departure advice and a true-shape route drawing after an explicit
  `--refresh-commute`; the studio smoke test passed live; the final screen layout is checked against fixtures. The Thuis scene shows a rolling 24-hour price chart.
  [Commute guide](docs/commute.md)
- **Capability Discovery:** Explore temperature, relative humidity and sensor
  availability with a fictional household simulator. No physical devices
  or accounts required. [Simulator guide](docs/integrations/simulator.md)

## Weather Intelligence

Know what the weather is doing around your home, what is coming and, in time,
what it means for you. Measurements stay on your machine and every number says
where it came from.

<p align="center">
  <img src="docs/assets/weather-outside.svg" alt="What's happening outside? Official KNMI station readings, community stations from WOW, an offline archive and nearby stations by direction, all available today." width="280">
  <img src="docs/assets/weather-next.svg" alt="What's coming next? A 48-hour hourly forecast with a freshness check and sunrise, golden hour and daylight are available today. A command-line solar production forecast is available, with Studio screens available." width="280">
  <img src="docs/assets/weather-home.svg" alt="What does it mean for your home? Your home sets the context today. A daily Morning Briefing, advice with its reasoning and energy and comfort timing are planned." width="280">
</p>

### What's happening outside?

**Available today:** read recent measurements from official KNMI stations and
community stations on WOW, choose a balanced local set and keep it in an archive
you can query offline, with corrections kept as history.
Collection and gap recovery run in bounded sessions that you start. There is no
background service yet.
[Stations](docs/integrations/weather-stations.md) ·
[Archive](docs/observation-archive.md) ·
[Collection](docs/weather-data-collection.md)

### What's coming next?

**Available today:** a 48-hour hourly forecast, checked for freshness before it
is shown, and sunrise, golden hour and daylight calculated offline for your
home. A command-line **solar production forecast** for your roof is available
and in the Studio Weer and Thuis scenes (modelled, not yet validated against
measured output); **planned:** advice that uses it.
[Forecast](docs/integrations/open-meteo.md) · [Solar geometry](docs/solar-geometry.md) · [Solar forecast](docs/solar-forecast.md)

### What does it mean for your home?

**Prototype today:** the [Morning Studio](docs/morning-studio.md) briefs you on
a TV with your actual weather and electricity prices: what to wear, whether to
take an umbrella, frost, and when to start the dishwasher and washing machine,
each with its reasoning. **Planned:** traffic, news, comfort timing and a
native app. [Product vision](docs/vision.md)

<p align="center">
  <img src="docs/assets/morning-studio/mobility-traffic.jpg" alt="Morning Studio prototype with simulated data: a fictional route drawn at true shape shows an incident adding 49 minutes and two alternative routes; the advice is to work from home first and leave at 09:15." width="720">
  <br><sub>Morning Studio prototype, simulated scenario</sub>
</p>

Your data stays on your computer, and providers are contacted only when you
ask. Provider credentials can live in one private, Git-ignored file that moves
with your installation: see [local credentials](docs/configuration.md#local-credentials). Habiwise refuses to store time-dependent data under a clock it cannot trust.
Newer safeguards are offline-tested only and await independent review: see the
[validation status](docs/validation-status.md) and
[time integrity](docs/time-integrity.md).

## Try it locally

From the repository root, after following the [installation guide](docs/getting-started.md), run the simulator with Python 3.12 and uv:

```sh
uv run --locked python -m habiwise.example integrations.example.toml
```

[Get started](docs/getting-started.md) · [Explore the simulator](docs/integrations/simulator.md)

## Where it's headed

Morning Briefing, solar-aware advice, energy optimization, device connectivity and context-aware recommendations are planned. [Read the product vision](docs/vision.md).

*Build for one, design for many. Fun is a feature.*

---

[Configuration](docs/configuration.md) · [Contributing](CONTRIBUTING.md) ·
[Changelog](CHANGELOG.md) · [Security](SECURITY.md) ·
[PolyForm Noncommercial 1.0.0](LICENSE)
