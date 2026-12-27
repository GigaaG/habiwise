# System overview

How Habiwise is built **today**, on `main`. The picture is meant for a first
look; the table below it maps it to the code. The rules behind it are in
the [architecture charter](architecture.md), what each part can do is in the
[feature guide](features.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark) and (max-width: 640px)" srcset="assets/system-overview-narrow-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/system-overview-narrow-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/system-overview-dark.svg">
    <img src="assets/system-overview-light.svg" alt="Habiwise today. Data is fetched only when you ask: weather services, energy prices, routes and traffic, a waste calendar and news feeds. On your computer, weather and prices together decide when to run appliances, using your address, panels and appliances. Morning Studio shows the result in short lines." width="1000">
  </picture>
</p>

*As of PR #107 (HVC waste calendar in Morning Studio), 2026-12-27.*

## The picture and the code

Habiwise is a modular monolith with hexagonal boundaries: adapters translate
providers into neutral values, the core holds rules and advice without I/O,
and entry points start bounded work. Everything lives in `src/habiwise/`.
The picture is kept simple on purpose; this table holds the detail.

| In the picture | Providers today | Modules |
| --- | --- | --- |
| Weather | KNMI, Open-Meteo (KNMI model, Netherlands and Belgium) | `knmi_radar`, `precipitation`, `precipitation_briefing`, `basemap`, `pdok_brt` (map), `open_meteo`, `weather`, `weather_briefing` |
| Energy | Zonneplan; the forecast from Open-Meteo | `zonneplan_api`, `zonneplan_cache`, `energy`, `energy_briefing`, `solar_installation`, `solar_model`, `solar_geometry`, `solar_forecast`, `solar_briefing`, `solar_advice`, `planning_settings`, `appliance_planner`, `planned_advice` |
| Commute | HERE, NDW | `here_routing`, `ndw_situations`, `commute`, `departure_advisor`, `commute_briefing`, `geometry` |
| Household | HVC | `hvc`, `waste`, `waste_briefing` |
| News | your RSS feeds | `rss_news`, `news`, `news_briefing` |
| Your address, panels and appliances | your own files | `home` through `startup`, `solar_installation`, `planning_settings` |
| Morning Studio | none; interface Dutch for now | `morning_studio` writes the snapshot `live.local.json`; the page is `prototypes/morning-studio/` |
| Not drawn | PDOK, WOW, 3DBAG | Station archive and its command lines (`knmi_edr`, `knmi_notifications`, `wow`, `provider_refresh`, `observation_archive` and related), setup wizards (`solar_wizard`, `appliance_wizard`, `pdok_aerial`, `pdok_parcel`, `bag3d`), daily routines (`day_context`), address lookup (`pdok`), `time_integrity`, `local_credentials` |

The one link drawn between areas, from weather to energy, is the solar
forecast: `solar_forecast` takes the Open-Meteo forecast and your panels,
`solar_briefing` puts production into the snapshot, and `solar_advice` reads it
so `planned_advice` can weigh sun against Zonneplan prices.

## What the picture claims

- Everything Habiwise stores stays on your computer. Providers are contacted
  only by a command you run, each with its own cooldown and request budget, and
  receive only what the request needs: coordinates (Open-Meteo), origin and
  destination (HERE), postcode and house number (PDOK), a BAG identifier (HVC)
  and your login (Zonneplan). The KNMI radar file, NDW and the news feeds are plain downloads without household data. Nothing runs in the background.
- Nothing controls a device. Habiwise observes, advises and plans.
- Missing data stays unknown, never zero, from provider to screen.
- The picture shows the main flow, not every import or setting.
- Not on `main` yet and therefore not drawn: a long-running home service with
  phone settings, a network check and a Growatt inverter connection.

## Keeping this picture current

[`assets/system-overview.svg`](assets/system-overview.svg) (wide) and
[`assets/system-overview-narrow.svg`](assets/system-overview-narrow.svg) (phones) are
the only sources: plain SVG text with light and dark colours, edited by hand. After editing run
`python scripts/build_system_overview.py`, which writes the light and dark files
that the pages show (`--check` compares them). With **every pull request**
check this page: confirm each box and arrow still matches `main` plus the change, adjust the
picture and the table when it does not, and always refresh the "As of" line with
the PR number and date, even when nothing changed. The rule is in
[AGENTS.md](../AGENTS.md#documentation-policy).
