# Morning Studio prototype

Morning Studio is a calm, TV-style Dutch morning briefing. It is a visual
prototype for a future native Apple TV app. It runs locally in Microsoft Edge
and needs no network connection.

> **Status: prototype on simulated data.** Weather, traffic, tariffs, waste dates,
> news and audio are fictional demonstration data. Only the sunrise, sunset and
> daylight times can come from your own home, through an offline snapshot. The
> studio contacts no provider and controls no device.

<p align="center">
  <img src="assets/morning-studio/morning-cold.jpg" alt="Morning scene on a cold winter morning: large clock, greeting, frost warning, departure advice and clothing advice over a starry blue sky." width="860">
</p>

## Launch it in Edge

The studio is a static page. Open it straight from the checkout:

```powershell
Start-Process msedge "$PWD\prototypes\morning-studio\index.html"
```

Press **F11** for fullscreen, or press **F** inside the studio. For a dedicated
screen, start Edge in kiosk mode. Edge reads these flags only when it starts,
so close other Edge windows first. Exit with Alt+F4.

```powershell
$page = "file:///" + ((Resolve-Path prototypes\morning-studio\index.html).Path -replace '\\', '/')
Start-Process msedge -ArgumentList "--kiosk", $page, "--edge-kiosk-type=fullscreen"
```

The 1920 × 1080 canvas scales to any window and keeps a 16:9 frame.

### Use your own sunrise and sunset (optional)

Write a local snapshot from your [Home Profile](configuration.md#home-profile).
The command calculates today's solar day offline with
[solar geometry](solar-geometry.md) and contacts no provider.

```powershell
uv run --locked python -m habiwise.morning_studio household.local.toml
```

It writes `prototypes/morning-studio/data/live.local.js`, which Git ignores.
The file holds local times only, never coordinates or an address. Reload the
studio: it opens in the **Vandaag (lokaal)** mode with the real clock and
your solar times, labelled *Lokaal berekend*. Everything else stays simulated.
A snapshot from an earlier day is labelled *Verouderd*. Without coordinates
the solar block reads *Niet beschikbaar* and explains what to configure.

Without a snapshot, Edge logs one harmless "file not found" message for
`live.local.js` and the studio runs on demo data.

## Controls

The keyboard stands in for the Siri Remote. Focus and selection are separate:
moving focus never activates anything.

| Key | Siri Remote equivalent | Effect |
| --- | --- | --- |
| Arrow keys | Swipe or click the touch surface edges | Move focus. Past a scene's edge, move to the next scene. |
| Enter or Space | Click (select) | Activate the focused item: switch scene, explain advice, open an article. |
| Esc or Backspace | Back / Menu | Close a sheet, or return focus to the tab bar. |
| P or Play/Pause | Play/Pause | Pause or resume automatic scene rotation. |
| S | (demo only) | Choose a demonstration scenario. |
| F | (not needed on tvOS) | Toggle fullscreen. |

Scenes rotate every 18 seconds. Rotation waits while focus is inside a scene,
so content never disappears under the viewer, and resumes when focus returns
to the tab bar. A mouse click focuses and activates in one step.

Select an advice card to see **Waarom dit advies?**: the reasoning, its
certainty and where the data came from.

## Scenes

| Scene | Shows | Appears |
| --- | --- | --- |
| Ochtend | Clock, date, greeting, a one-line summary, up to three actionable advice cards, sunrise, sunset and daylight. | Always |
| Weer | Current conditions, feels-like temperature, expected developments, a 12-hour strip, a two-hour precipitation timeline, outdoor advice and a placeholder for the future KNMI radar. | Always |
| Onderweg | Journey time on the usual route (N242, A9, A5) against normal, a route diagram, departure advice, the alternative route, events by certainty and road surface conditions when relevant. | Office days only |
| Thuis | Dishwasher and washing machine timing from today's tariffs, waste reminders when action is needed and tariff publication status. | Always |
| Nieuws | National, regional (Schagen area) and local stories, each with a QR concept for reading on a phone. | When stories exist |

Morning audio is a concept sheet behind the music control: three playlists,
play and pause, volume steps and an optional gradual volume increase. It
plays nothing.

Traffic events keep four kinds apart: **Ongeval** (confirmed), **Werk aan de weg**
(planned), **Normale spits** (recurring) and **Mogelijke oorzaak** (suspected,
shown dashed and in italics).

### Scenarios

Press **S** to switch. Information that does not apply disappears instead of
leaving an empty card.

| Scenario | What changes |
| --- | --- |
| Normale werkdag | Grey and dry, normal traffic: relaxed departure time. |
| Zware verkeershinder | Confirmed A9 incident: work from home first and leave later. |
| Koude winterochtend | Frost, road surface below zero, gritting times, ice-scraping time added. |
| Regenachtige ochtend | Heavy showers and wind: raincoat instead of umbrella, when it turns dry. |
| Thuiswerkdag | No mobility scene; cheap midday electricity. |
| Ontspannen weekend | No mobility scene; the washing can wait for tomorrow's expected low prices. |
| Afvalophaaldag | Put the green container out before 07:30. |

Development URL parameters make a view reproducible:
`?scenario=rain&scene=weather&paused=1`. `sheet=audio`, `sheet=scenario`
and `sheet=news:<id>` open a sheet. `motion=reduce` forces reduced motion and
`seconds=<n>` changes the rotation interval.

## Advice rules

The briefing model turns inputs into advice with a kind, parameters, a reason
and a certainty. The rules are deliberately simple and explain themselves.

- **Clothing** follows the feels-like temperature, with gloves, a hat, a scarf
  or waterproofs when cold, windy or wet.
- **Umbrella or raincoat** appears when rain of at least 0.3 mm per hour with
  at least 50% probability is expected in the next ten hours. From wind force 6
  a raincoat replaces the umbrella.
- **Frost** appears when the minimum temperature or road surface is at or below
  zero. On office days it adds ten minutes for scraping the car.
- **Departure**: up to 8 minutes of delay is normal; up to 20 minutes asks for
  extra time; beyond that the studio suggests working from home first when a
  later departure is near normal and still on time, otherwise the alternative
  route or leaving now. The first calendar commitment sets the arrival time.
- **Dishwasher** runs daily. It picks the cheapest start today that finishes
  before dinner (18:00), and recommends waiting only when that saves at least
  €0.05.
- **Washing machine** may wait until tomorrow only when the expected benefit is
  at least €0.20 and 30%. Tomorrow's day-ahead tariffs are not published at
  breakfast time, so that advice is labelled as an expectation. It avoids
  overlapping the dishwasher.
- **Waste** reminders appear only on collection day, before the put-out time.

## Data and provenance

`js/briefing.js` builds one plain briefing object; the presentation only reads
it. Every data block says where it came from:

| Status | Label | Meaning |
| --- | --- | --- |
| `real` | Lokaal berekend | Calculated on this machine from your configuration. |
| `stale` | Verouderd | Real, but for an earlier date. |
| `unavailable` | Niet beschikbaar | Not configured or not built yet; the reason is shown. |
| `simulated` | Gesimuleerd | Demonstration data. |

The briefing contract (`habiwise.morning-briefing`, version `0.1.0`) is
**unstable** and evolves directly while this is a prototype. Its shape:

```text
schema, version, generatedAt, locale, timezone
context   scenarioId, mode (demo|live), date, localTime, now, dayType, workLocation
scenes    ordered ids of scenes with content
morning   headline {kind, params}, atmosphere {phase, sky}, advice[], solar
weather   provenance, current, developments[], hourly[], nowcast, advice[], radar
mobility  provenance, journey, route[], alternative, advice, events[], road | null
household provenance, tariffs {today, tomorrow}, advice[]
news      provenance, fictional, sections[] | null
audio     provenance, concept, playlists[], selected, playing, volume, ramp
advice    id, kind, tone (alert|caution|info|good), symbol, certainty
          (known|expected|suspected), params, reason {kind, params}
```

Keys are English, instants are ISO 8601 with an offset, units are explicit
(`temperatureC`, `precipitationMm`, `EUR` per `kWh`) and enums are strings.
Absent sections are `null`, never empty placeholders. Calendar information is
context only: the briefing carries the time of the first commitment, never its
title or attendees.

## From prototype to SwiftUI

The prototype keeps three layers apart so that a native tvOS client can replace
only the last one:

1. **Inputs** (`js/scenarios.js`, `data/live.local.js`): today simulated; later
   Habiwise adapters for forecasts, tariffs, traffic, waste and news.
2. **Briefing model** (`js/briefing.js`): pure rules, no DOM. This logic belongs
   in the Habiwise Python application layer once real inputs exist, serving the
   same JSON to every client.
3. **Presentation** (`js/studio.js`, `js/nl.js`, `styles/`): replaced by SwiftUI.

A native client would map the pieces like this:

| Prototype | SwiftUI and tvOS |
| --- | --- |
| Briefing JSON | `Codable` structs; `JSONDecoder` with `.iso8601` dates. Enums become `String`-backed Swift enums. |
| `nl.js` copy keys | A String Catalog with Dutch and English entries, keyed by advice kind. |
| `symbols.js` names | `Image(systemName:)` using the mapped SF Symbol names. |
| Tab bar and controls (glass) | `TabView` with the system tab bar; Liquid Glass comes from the system. |
| Advice cards | `Button` with `.buttonStyle(.card)`, which gives the tvOS lift and parallax. |
| Focus engine | The tvOS focus engine with `@FocusState`, `focusSection()` and `onMoveCommand`. |
| Play/Pause, Back | `onPlayPauseCommand` and `onExitCommand`. |
| Scene rotation | A `TimelineView` or task that pauses while focus is inside a scene. |
| Sheets | `.sheet` or `.fullScreenCover`. |
| Reduced motion | `@Environment(\.accessibilityReduceMotion)`. |
| Typography tokens | `Font.TextStyle` (`.title`, `.headline`, `.body`, `.caption`) so Dynamic Type applies. |
| Atmosphere backgrounds | Layered gradients and `Canvas` or `TimelineView` particles. |
| QR concept | `CIQRCodeGenerator` from Core Image with a real article link. |

Design tokens and their tvOS equivalents are in the
[design specification](morning-studio-design.md).

## Screenshots

All screenshots use simulated demonstration scenarios.

| | |
| --- | --- |
| ![Morning scene on a grey working day with clothing and departure advice.](assets/morning-studio/morning-workday.jpg) | ![Weather scene in heavy rain with hourly strip, two-hour precipitation timeline and radar placeholder.](assets/morning-studio/weather-rain.jpg) |
| ![Mobility scene with a confirmed A9 incident, route diagram and advice to work from home first.](assets/morning-studio/mobility-traffic.jpg) | ![Household scene on waste collection day with dishwasher timing on a tariff chart.](assets/morning-studio/household-waste.jpg) |
| ![News scene with an opened fictional regional story and a QR concept.](assets/morning-studio/news-qr.jpg) | ![Morning audio concept sheet with playlists, volume and gradual volume increase.](assets/morning-studio/audio.jpg) |

## Limitations

- All data except solar times is simulated. No forecast, tariff, traffic,
  waste, calendar or news integration feeds the studio yet.
- In **Vandaag (lokaal)** mode the clock is real but the advice is computed for
  the simulated workday morning, so in the evening the greeting and the advice
  do not match.
- The KNMI radar, real QR links, audio playback and device control are not
  implemented.
- Fonts fall back to Segoe UI Variable on Windows; SF Pro is used only where the
  system provides it. No Apple fonts or symbols are bundled.
- Checked in Microsoft Edge on Windows at 1920 × 1080. Other browsers and TV
  hardware are untested.
