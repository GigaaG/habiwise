# System overview

How Habiwise is built **today**, on `main`. The picture is meant for a first
look; the table below it maps each box to the code. The rules behind it are in
the [architecture charter](architecture.md), what each part can do is in the
[feature guide](features.md).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark) and (max-width: 640px)" srcset="assets/system-overview-narrow-dark.svg">
    <source media="(max-width: 640px)" srcset="assets/system-overview-narrow-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="assets/system-overview-dark.svg">
    <img src="assets/system-overview-light.svg" alt="Habiwise today. Providers deliver data only when you ask. On your computer, a rain nowcast, weather advice, a solar forecast, an appliance planner, a departure advisor, a waste calendar and news turn it into short advice that Morning Studio shows. The solar forecast feeds the appliance planner. A station archive is kept separately for offline queries." width="1000">
  </picture>
</p>

*As of PR #107 (HVC waste calendar in Morning Studio), 2026-12-27.*

## Boxes and code

Habiwise is a modular monolith with hexagonal boundaries: adapters translate
providers into neutral values, the core holds rules and advice without I/O,
and entry points start bounded work. Everything lives in `src/habiwise/`.
Colour follows the domain: blue weather, orange solar and energy, green
mobility, purple household.

| Box | Modules |
| --- | --- |
| Rain nowcast | `knmi_radar`, `precipitation`, `precipitation_briefing`, `basemap`, `pdok_brt` (map) |
| Weather advice | `open_meteo`, `weather`, `weather_briefing`, `home` |
| Solar forecast | `solar_installation`, `solar_model`, `solar_geometry`, `solar_forecast`, `solar_briefing` |
| Appliance planner | `zonneplan_api`, `zonneplan_cache`, `energy`, `energy_briefing`, `appliance_planner`, `planning_settings`, `solar_advice`, `planned_advice` |
| Departure advisor | `here_routing`, `ndw_situations`, `commute`, `departure_advisor`, `commute_briefing`, `geometry` |
| Waste calendar | `hvc`, `waste`, `waste_briefing` |
| News | `rss_news`, `news`, `news_briefing` |
| Morning Studio | `morning_studio` writes the snapshot `live.local.json`; the page is `prototypes/morning-studio/`; `day_context` sets the part of the day |
| Station archive | `knmi_edr`, `knmi_notifications`, `wow`, `knmi_refresh`, `provider_refresh`, `recovery`, `collection_session`, `event_collection`, `observation_archive`; `time_integrity` refuses to save under a clock it cannot trust |
| Setup wizards (panels, appliances) | `solar_wizard`, `solar_setup`, `solar_roof`, `pdok_aerial`, `pdok_parcel`, `bag3d`, `appliance_wizard`, `planning_preview`, `planning_setup` |
| Your home (settings you chose) | `startup` loads the household file into `home` (address, coordinates, time zone); `solar_installation` (panels); `planning_settings` (appliances and habits); the commute file read by `commute` (route and arrival); `day_context` `Routines` (daily routines); `news` sources |
| Not drawn | `pdok` address lookup, `local_credentials` and the `*_cli.py` entry points |

## The links in the picture

Each arrow is an import or data hand-over on `main`; the last column names
where to check it.

| Link | Check |
| --- | --- |
| Providers to their module | The adapter modules in the table above |
| Open-Meteo forecast to weather advice and to the solar forecast | `weather_briefing` and `solar_forecast` both take the `weather` forecast values |
| Panels to the solar forecast | `solar_installation` is read by `solar_forecast`; `solar_setup` writes that file |
| Solar forecast to the appliance planner | `solar_briefing` puts production into the snapshot; `solar_advice` reads it for `planned_advice` |
| Prices and appliances to the planner | `zonneplan_cache` through `energy_briefing`; `planning_settings` written by `planning_setup` |
| HERE and NDW to the departure advisor | `commute_briefing` and `departure_advisor` use `commute`, `here_routing` and `ndw_situations` |
| Address to rain, weather, solar and waste | `home` coordinates reach `precipitation_briefing` (radar region), `weather_briefing`, `solar_geometry` and `waste_briefing` (address) through `morning_studio` |
| Routines to departure advice and waste | `day_context` sets the commute window and `waste_briefing` takes the dinner and midday times from `Routines` |
| Panels, appliances, commute route and feeds | Read respectively by `solar_forecast`, `planned_advice`, `commute_briefing` and `news_briefing` |
| Every module to Morning Studio | `morning_studio` imports each `*_briefing` module |
| Station archive apart from Studio | Nothing in `morning_studio` imports `observation_archive` |

## What the picture claims

- Everything Habiwise stores stays on your computer. Providers are contacted
  only by a command you run, each with its own cooldown and request budget, and
  receive only what the request needs: coordinates (Open-Meteo), origin and
  destination (HERE), postcode and house number (PDOK), a BAG identifier (HVC)
  and your login (Zonneplan). The KNMI radar file, NDW and the news feeds are plain downloads without household data. Nothing runs in the background.
- Nothing controls a device. Habiwise observes, advises and plans.
- Missing data stays unknown, never zero, from provider to screen.
- The picture shows the main links, not every import. Settings you chose are drawn as icon badges, not as arrows; address lookup is not drawn.
- Not on `main` yet and therefore not drawn: a long-running home service with
  phone settings, a network check and a Growatt inverter connection.

## Keeping this picture current

[`assets/system-overview.svg`](assets/system-overview.svg) (wide) and
[`assets/system-overview-narrow.svg`](assets/system-overview-narrow.svg) (phones) are
the only sources: plain SVG text with light and dark colours, edited by hand. After editing run
`python scripts/build_system_overview.py`, which writes the light and dark files
that the pages show (`--check` compares them). At **every merge**
check this page: confirm each box and arrow still matches `main`, adjust the
picture and the table when it does not, and always refresh the "As of" line with
the PR number and date, even when nothing changed. The rule is in
[AGENTS.md](../AGENTS.md#documentation-policy).
