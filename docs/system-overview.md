# System overview

How Habiwise is built **today**, on `main`. The picture is meant for a first
look; the table below it maps each box to the code. The rules behind it are in
the [architecture charter](architecture.md), what each part can do is in the
[feature guide](features.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/system-overview-dark.svg">
    <img src="assets/system-overview-light.svg" alt="Data from weather, electricity, traffic and home sources reaches your computer only when you ask. On your computer Habiwise works out weather and rain, solar production, appliance timing, commute advice, waste and news, and sun and daylight, and keeps a station archive, provider caches, settings and keys, and a studio snapshot. You see the result in Morning Studio, the setup wizards and the command line." width="520">
  </picture>
</p>

*As of PR #107 (HVC waste calendar in Morning Studio), 2026-12-27.*

## Boxes and code

Habiwise is a modular monolith with hexagonal boundaries: adapters translate
providers into neutral values, the core holds rules and advice without I/O,
and entry points start bounded work. Everything lives in `src/habiwise/`.

| Box | Modules |
| --- | --- |
| Weather and rain (source) | `knmi_edr`, `knmi_notifications`, `knmi_radar`, `open_meteo`, `wow` |
| Electricity (source) | `zonneplan_api` |
| Traffic (source) | `here_routing`, `ndw_situations` |
| Home, maps and news (source) | `hvc`, `pdok`, `pdok_aerial`, `pdok_brt`, `pdok_parcel`, `bag3d`, `rss_news` |
| Weather and rain | `weather_observations`, `weather`, `weather_briefing`, `precipitation`, `precipitation_briefing` |
| Solar production | `solar_installation`, `solar_model`, `solar_forecast`, `solar_roof`, `solar_briefing` |
| Appliance timing | `energy`, `energy_briefing`, `appliance_planner`, `planning_settings`, `planned_advice` |
| Commute advice | `commute`, `departure_advisor`, `commute_briefing`, `geometry` |
| Waste and news | `waste`, `waste_briefing`, `news`, `news_briefing`, `day_context` |
| Sun and daylight | `home`, `solar_geometry` |
| Station archive | `observation_archive`, `provider_refresh`, `recovery`, `collection_session`, `event_collection` |
| Provider caches | `zonneplan_cache`, `home_cache`, `pdok_brt` (cached map tiles) |
| Settings and keys | household and provider TOML files, `local_credentials`, `startup` |
| Studio snapshot | `morning_studio` writes `live.local.json` for the page in `prototypes/morning-studio/` |
| Setup wizards | `solar_wizard`, `appliance_wizard`, `solar_setup`, `planning_setup`, `prototypes/` |
| Command line | `*_cli.py` modules and `python -m habiwise.<name>` |
| Not drawn (guard) | `time_integrity` refuses to stamp stored data under a clock it cannot trust |

## What the picture claims

- Everything Habiwise stores stays on your computer. Providers are contacted
  only by a command you run, each with its own cooldown and request budget, and
  receive only what the request needs: coordinates (Open-Meteo), origin and
  destination (HERE), postcode and house number (PDOK), a BAG identifier (HVC)
  and your login (Zonneplan). The KNMI radar file, NDW and the news feeds are plain downloads without household data. Nothing runs in the background.
- Nothing controls a device. Habiwise observes, advises and plans.
- Missing data stays unknown, never zero, from provider to screen.
- Not on `main` yet and therefore not drawn: a long-running home service with
  phone settings, a network check and a Growatt inverter connection.

## Keeping this picture current

[`assets/system-overview.svg`](assets/system-overview.svg) is the only source:
plain SVG text with light and dark colours, edited by hand. After editing it run
`python scripts/build_system_overview.py`, which writes the light and dark files
that the pages show (`--check` compares them). At **every merge**
check this page: confirm each box and arrow still matches `main`, adjust the
picture and the table when it does not, and always refresh the "As of" line with
the PR number and date, even when nothing changed. The rule is in
[AGENTS.md](../AGENTS.md#documentation-policy).
