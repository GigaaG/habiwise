# Morning Studio prototype

Morning Studio is a calm, TV-style Dutch morning briefing. It is a visual
prototype for a future native Apple TV app. It runs locally in Microsoft Edge
and needs no network connection.

> **Status: prototype on simulated data.** Weather, traffic, tariffs, waste dates,
> news and audio in the studio are fictional demonstration data. Only the
> sunrise, sunset and daylight times can come from your own home. A
> [local snapshot](#local-data-snapshot) also holds a real forecast with advice,
> ready for clients, but the studio does not display it yet. The studio itself
> contacts no provider and controls no device.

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

### Use your own data (optional)

Write a local snapshot from your [Home Profile](configuration.md#home-profile).
Without options the command works offline: it calculates today's solar day
with [solar geometry](solar-geometry.md) and reuses the forecast already stored
in the snapshot.

```powershell
uv run --locked python -m habiwise.morning_studio household.local.toml
```

Reload the studio: it opens in the **Vandaag (lokaal)** mode with the real
clock and your solar times in the weather scene, labelled *Lokaal berekend*.
Everything else stays simulated. A snapshot from an earlier day is labelled
*Verouderd*. Without coordinates the solar block reads *Niet beschikbaar* and
explains what to configure. Without a snapshot, Edge logs one harmless "file
not found" message for `live.local.js` and the studio runs on demo data.

See [Local data snapshot](#local-data-snapshot) for the weather options.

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

Scenes rotate every 18 seconds. Inside a scene, two things rotate more
slowly: the morning advice cards and the news lead story. Rotation waits while
focus is inside a scene or a sheet is open, so content never disappears under
the viewer, and resumes when focus returns to the tab bar. A mouse click
focuses and activates in one step.

Select an advice card to see **Waarom dit advies?**: the reasoning, its
certainty and where the data came from. Cards do not repeat the certainty;
their wording does (*verwacht*, *mogelijk*).

## Scenes

| Scene | Shows | Appears |
| --- | --- | --- |
| Ochtend | Clock, date, greeting, a one-line summary and three advice cards. Urgent advice stays; the other cards rotate through the remaining relevant advice, one at a time. | Always |
| Weer | Current conditions, feels-like temperature, two advice cards, a 12-hour strip, a two-hour precipitation timeline, the day's developments with sunrise and sunset, daylight and a placeholder for the future KNMI radar. | Always |
| Onderweg | A simplified map with the usual route (N242, A9, A5) coloured by traffic, Dutch road shields, two dotted alternative routes with travel times, the journey time against normal, departure advice, events and road surface conditions when relevant. | Office days only |
| Thuis | Waste, washing machine and dishwasher as equal action cards in time order, a tariff chart with each appliance's window and tariff publication status. | Always |
| Nieuws | One rotating lead story with an illustration, headline, short summary and source, followed by the next stories. Each opens with a QR concept for reading on a phone. | When stories exist |

Morning audio is a concept sheet behind the music control: three playlists,
play and pause, volume steps and an optional gradual volume increase. It
plays nothing.

Traffic events read as one plain sentence each: *Ongeval op de A9*,
*Werk aan de weg op de N242*, *Normale spits op de A5*. A suspected cause is
phrased as a possibility (*Mogelijk drukker door omrijdend verkeer*) with a
neutral icon. Its sheet says it is not confirmed.

The map is a hand-drawn, simplified sketch of North Holland. Its lines are
approximate, not survey data, and the alternatives are fixed demonstration
routes, not routing results. It is labelled *Gesimuleerde kaart, geen echte
routering*. A native client would draw it with MapKit and real routing.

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
`seconds=<n>` changes the scene rotation interval and `cards=<n>` the
advice and lead story interval (default 6 seconds).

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
morning   headline {kind, params}, atmosphere {phase, sky}, advice[]
weather   provenance, current, developments[], hourly[], nowcast, advice[],
          radar, solar
mobility  provenance, journey, route[] {road, ..., path}, alternatives[]
          {id, name, minutes, deltaMinutes, segments[]}, advice, events[],
          road | null
household provenance, tariffs {today, tomorrow}, advice[]
news      provenance, fictional, sections[] {items[] {..., art}} | null
audio     provenance, concept, playlists[], selected, playing, volume, ramp
advice    id, kind, tone (alert|caution|info|good), symbol, certainty
          (known|expected|suspected), params, reason {kind, params},
          pinned (morning advice only)
```

Keys are English, instants are ISO 8601 with an offset, units are explicit
(`temperatureC`, `precipitationMm`, `EUR` per `kWh`) and enums are strings.
Absent sections are `null`, never empty placeholders. `morning.advice` holds
all relevant advice, most urgent first; `pinned` marks advice a client must keep
visible. Household advice is ordered by time of action. A route `path` is a
list of approximate `[longitude, latitude]` points for drawing, and `art` names
a fictional illustration. Calendar information is
context only: the briefing carries the time of the first commitment, never its
title or attendees.

## Local data snapshot

`python -m habiwise.morning_studio` writes one presentation-neutral snapshot for
the studio and for future iOS, tvOS and e-ink clients. Its Python application
layer reuses the existing [Open-Meteo forecast adapter](integrations/open-meteo.md)
and [solar geometry](solar-geometry.md); `habiwise.weather_briefing` turns the
forecast into the weather block and its advice without any I/O.

| Command | Provider requests |
| --- | --- |
| `python -m habiwise.morning_studio household.local.toml` | None. Solar times are calculated; the stored forecast is re-evaluated. |
| `… --refresh` | At most one Open-Meteo forecast request, and none when the previous attempt, successful or not, was less than 15 minutes ago. |
| `… --simulate` | None. Stores a fixed demonstration forecast, labelled `simulated`. The refresh cooldown is kept, so switching between simulated and real weather never adds a request. |
| `… --output-dir DIR` | Writes to `DIR` instead of `prototypes/morning-studio/data`. |

The command writes two Git-ignored files with the same content:
`live.local.json`, which is also the store for the next run, and
`live.local.js`, which wraps it as `window.HABIWISE_LIVE` so the studio can load
it from `file://`. Writes replace each file atomically. After a successful
refresh it also writes `live.home.local.json`, a local-only SHA-256 fingerprint
of the coordinates used; it is not part of the client contract and should not
be served. When the profile's coordinates no longer match, or are missing, the
stored forecast is not shown and the weather reads `home-changed` or
`missing-coordinates` until the next refresh. The cooldown still applies. The snapshot holds
local times and model values only, never coordinates, the grid cell or an
address. A stored file of another schema, version or shape is refused with
exit status 2 and left unchanged. Exit status 1 means the provider failed: the
snapshot is still written and keeps the previous forecast.

`--refresh` uses the effective home coordinates exactly as
`python -m habiwise.weather_forecast` does and needs no credentials. It is
meant to be run by hand, or at most every 15 minutes by a task you schedule
yourself; Habiwise adds no scheduler. Open-Meteo's terms, attribution and
privacy notes in the [integration guide](integrations/open-meteo.md#privacy-usage-and-attribution)
apply, and the snapshot carries the attribution and licence with the data.

### Weather block

```text
weather   provenance (real|stale|unavailable|simulated), reason (when unavailable)
          source {provider, model, attribution, url, license}, retrievedAt
          current {validAt, temperatureC, apparentTemperatureC,
                   relativeHumidityPercent, precipitationMm, windSpeedKmh,
                   windBeaufort, windDirectionDegrees, windGustKmh,
                   cloudCoverPercent, weatherCode}
          outlook {hours, until, minTemperatureC, maxTemperatureC, precipitationMm}
          hourly[] future hours only, same fields as current without windBeaufort
          advice[] id, kind, tone, certainty, params, reason {kind, params}
          lastRefresh {attemptedAt, result (stored|provider-error)}
```

Instants carry the home timezone's offset. Missing model values are `null`.
Hourly precipitation is the sum over the hour that ends at `validAt`; current
precipitation covers 15 minutes. The outlook covers the next 12 forecast hours.

| Provenance | When |
| --- | --- |
| `real` | Retrieved from Open-Meteo at most two hours ago. |
| `stale` | Retrieved longer ago, or the clock is earlier than the retrieval. Kept for reference without advice. A snapshot is evaluated after its own request, so a new forecast is not stale. |
| `unavailable` | `missing-home`, `missing-coordinates`, `not-refreshed`, `home-changed`, or `expired` once every forecast hour has passed. |
| `simulated` | Written by `--simulate`; it stays simulated, never real. |

### Weather advice

Advice uses the same kinds and parameter names as the studio's
[advice rules](#advice-rules), adapted to the deterministic model forecast.
It is given for real and simulated weather only.

| Kind | Rule | Not supported by the data |
| --- | --- | --- |
| `clothing` | Feels-like level and extras, as in the studio; waterproofs when an hour in the next 3 has at least 0.3 mm. | — |
| `umbrella`, `raincoat` | An hour in the next 10 with at least 0.3 mm; a raincoat from Beaufort 6. `from` and `until` are instants. | Precipitation probability needs ensemble data, so `reason.params.probability` is `unavailable`. |
| `frost` | The coldest air temperature in the next 12 hours is at or below 0 °C. | No road surface temperature: `surfaceTemperatureC` is `null` and `slipperyRisk` is `possible`. |

`dry-from` needs a precipitation nowcast and `outdoor-window` a probability,
so neither is produced yet. Departure and household advice need traffic and
tariff data.

### Next: Zonneplan tariffs

The [Zonneplan integration](https://github.com/GigaaG/habiwise/pull/78) is not
merged yet, so the snapshot has no tariff block. Once it is, the minimal path
reuses it without a second client or cache:

1. Keep all Zonneplan requests in `python -m habiwise.zonneplan refresh`, with
   its own minimum intervals, shared cache and `Retry-After` pause. The snapshot
   command never calls the Zonneplan API and needs no Zonneplan credentials.
2. Have the snapshot read the cache offline, as `show` does, through
   `habiwise.zonneplan_cache`, and map today's and any published tomorrow's
   `TariffInterval` records to a `household.tariffs` block in EUR per kWh with
   instants in the home timezone.
3. Label the block `real` while the cache is fresh, `stale` when `show` would,
   and `unavailable` with a reason when nothing is cached or no household is
   selected. Account identifiers stay in the cache.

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
| Route map | MapKit `Map` with `MapPolyline` overlays and real routing; road shields as custom annotations. |
| News lead | The article's own image, with an `AsyncImage` placeholder. |
| QR concept | `CIQRCodeGenerator` from Core Image with a real article link. |

Design tokens and their tvOS equivalents are in the
[design specification](morning-studio-design.md).

## Screenshots

All screenshots use simulated demonstration scenarios.

| | |
| --- | --- |
| ![Morning scene on a grey working day with clothing and departure advice.](assets/morning-studio/morning-workday.jpg) | ![Weather scene in heavy rain with hourly strip, two-hour precipitation timeline and radar placeholder.](assets/morning-studio/weather-rain.jpg) |
| ![Mobility scene with a confirmed A9 incident on a simplified map with road shields, two alternative routes and advice to work from home first.](assets/morning-studio/mobility-traffic.jpg) | ![Household scene on waste collection day with waste, washing machine and dishwasher actions above a tariff chart.](assets/morning-studio/household-waste.jpg) |
| ![News scene with a rotating fictional lead story, its illustration, summary and source, and the next stories.](assets/morning-studio/news.jpg) | ![Morning audio concept sheet with playlists, volume and gradual volume increase.](assets/morning-studio/audio.jpg) |

## Limitations

- The studio shows simulated data except solar times. The snapshot's weather
  block is not yet mapped into the studio's briefing model; no tariff, traffic,
  waste, calendar or news integration feeds the studio yet.
- `--refresh` was tested offline with a fake provider only.
- In **Vandaag (lokaal)** mode the clock is real but the advice is computed for
  the simulated workday morning, so in the evening the greeting and the advice
  do not match.
- The KNMI radar, real QR links, audio playback and device control are not
  implemented. News illustrations are drawn placeholders, not article images.
- The route map is a sketch with approximate geometry, not a map service.
- Background animation is unchanged; improvements are tracked in
  [issue #80](https://github.com/GigaaG/habiwise/issues/80).
- Fonts fall back to Segoe UI Variable on Windows; SF Pro is used only where the
  system provides it. No Apple fonts or symbols are bundled.
- Checked in Microsoft Edge on Windows at 1920 × 1080. Other browsers and TV
  hardware are untested.
