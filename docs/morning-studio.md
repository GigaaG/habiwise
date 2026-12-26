# Morning Studio prototype

Morning Studio is a calm, TV-style Dutch morning briefing. It is a visual
prototype for a future native Apple TV app. It runs locally in Microsoft Edge
and needs no network connection.

> **Status: prototype.** In **Vandaag (lokaal)** mode the studio shows your
> home's actual sunrise and sunset, Open-Meteo forecast and Zonneplan
> electricity prices from a [local snapshot](#local-data-snapshot), each
> labelled fresh, stale or unavailable. Travel time comes from your own commute when
> you have configured and refreshed one (otherwise it is a labelled demonstration),
> news comes from the RSS feeds you configure (otherwise it is labelled fictional), waste
> reminders are not shown, and the seven demonstration scenarios run entirely on
> fictional data. The studio itself contacts no provider and controls no device.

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
`--refresh` requests one weather forecast; the Zonneplan prices come from the
cache that [`python -m habiwise.zonneplan`](integrations/zonneplan.md) keeps.

```powershell
uv run --locked python -m habiwise.zonneplan refresh --section prices
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh
```

Reload the studio: it opens in the **Vandaag (lokaal)** mode. See
[Actual household mode](#actual-household-mode) for what it shows and
[Local data snapshot](#local-data-snapshot) for the options. Without a
snapshot, Edge logs one harmless "file not found" message for `live.local.js`
and the studio runs on demo data.

### Real-data smoke test on Windows

Run these from the repository root in PowerShell, with your own
`household.local.toml` and a Zonneplan login. Each provider command respects its
own minimum interval, so repeating a step soon after makes no new request.

```powershell
# 1. Prices: at most the requests that are due (see the Zonneplan guide).
uv run --locked python -m habiwise.zonneplan refresh --section prices
uv run --locked python -m habiwise.zonneplan show

# 2. Snapshot with one forecast request. Expect "weather: real, prices: real".
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh

# 3. Again within 15 minutes: no forecast request, the stored forecast is reused.
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh

# 4. Open the studio and check the Weer and Thuis scenes.
Start-Process msedge "$PWD\prototypes\morning-studio\index.html"

# 5. Unavailable prices: point at a cache that does not exist, then reload.
uv run --locked python -m habiwise.morning_studio household.local.toml --zonneplan-cache missing.local.json

# 6. Restore the normal snapshot.
uv run --locked python -m habiwise.morning_studio household.local.toml

# 7. Commute (optional): one bounded request set, at most every ten minutes.
#    Needs HABIWISE_HERE_API_KEY and commute.local.toml, see the commute guide.
uv run --locked python -m habiwise.morning_studio household.local.toml --commute commute.local.toml --refresh-commute --arrive-by 09:00

# 8. News (optional): one request per feed, at most every 30 minutes each.
#    Needs news.local.toml, see the news guide.
uv run --locked python -m habiwise.morning_studio household.local.toml --news news.local.toml --refresh-news

# 9. Rain radar (optional): needs HABIWISE_KNMI_OPEN_DATA_API_KEY and radar.local.toml,
#    see the radar guide. Three requests, none within 5 minutes of the last attempt.
uv sync --locked
uv run --locked python -m habiwise.morning_studio household.local.toml --radar radar.local.toml --refresh-radar
```

Step 9 prints `Radar: 25 steps from <file>, 3 request(s).`; run it again at once and
it makes no request. Open `?scene=weather` and check the statement, the chart and the
animated map against a weather source of your choice.

In step 4, check that the temperature, condition, wind and hourly strip match
the forecast, that the weather carries no provider label when fresh (the Open-Meteo credit is in *Bronnen & licenties*), that the price
chart shows the next 24 hours from the current quarter hour (including tomorrow's
prices once published), and that
intervals without published prices stay empty. Press
**S** to confirm the seven demonstration scenarios still work. In step 5 the
**Thuis** scene must read *Niet beschikbaar* with the reason, never demo prices.
After step 7, **Ochtend** shows the departure advice first and **Onderweg** the
travel time, arrival, route drawing, alternatives and later departures. Wait 16
minutes and reload: it must read *Verouderd* and the advice must say the travel
time is outdated.
After step 8, **Nieuws** shows real headlines with their publisher and age; Enter
on a story offers a link to the original page ([news guide](integrations/news-rss.md#smoke-test-on-windows)).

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

The white capsule in the tab bar always marks the scene on screen, also during
automatic rotation, and carries the rotation progress. Keyboard or remote focus
is a separate white outline. Moving focus along the tab bar never changes the
scene; Enter selects it.

Scenes rotate every 18 seconds. Inside a scene, two things rotate more
slowly: the morning advice cards and the news lead story. Rotation waits while
focus is inside a scene or a sheet is open, so content never disappears under
the viewer, and resumes when focus returns to the tab bar. With reduced motion
the cards and stories change without moving. A mouse click
focuses and activates in one step.

Select an advice card to see **Waarom dit advies?**: the reasoning, its
certainty and where the data came from. Cards do not repeat the certainty;
their wording does (*verwacht*, *mogelijk*).

## Scenes

| Scene | Shows | Appears |
| --- | --- | --- |
| Ochtend / Middag / Avond / Nacht | Clock, date, greeting, a one-line summary and three advice cards. Urgent advice stays at the top; the other cards move like a notification stack: the oldest leaves at the top, the rest move up and the next advice enters at the bottom. Appliance cards give the start time; savings are on Thuis and in the explanation. In **Vandaag** the scene follows the day, see [Day context](#day-context): its name and one-line summary change with the part of the day, and from 20:00 the summary looks at tomorrow. | Always |
| Weer | Current conditions, feels-like temperature, two advice cards, a 12-hour strip, a rolling two-hour precipitation chart with a practical statement, the day's developments with sunrise and sunset, and the regional KNMI radar map with calm animation (observed and forecast frames labelled; one still frame with reduced motion). Without radar data the demonstration shows a labelled simulated forecast and the radar says why it is unavailable. | Always |
| Onderweg | The route drawn at true shape and scale (north up) on the shared PDOK basemap with road shields, place names and an attribution line with dotted alternatives. The left column is kept short: journey time, arrival time and the difference with typical, then your route and up to two alternatives as compact rows with road shields, minutes and the difference. Later departures are compared **by arrival time** in the departure advice's explanation sheet. Reported events and road surface conditions appear only when relevant; older than 15 minutes the column is dimmed and reads *Verouderd · berekend om HH:MM*, never as current advice. In **Vandaag** it comes from your [commute](commute.md#morning-studio); the demonstration scenarios use fictional routes and say so. | Office days only (demonstrations); when a commute is configured (Vandaag) |
| Thuis | Waste, washing machine and dishwasher as equal action cards in time order, a rolling 24-hour tariff chart (plain bars; the appliance windows live on the cards, which may overlap). The window starts at the current quarter hour and moves with the studio clock without any provider request; it includes tomorrow's published prices, a dashed divider labelled *morgen* marks midnight, and the *nu* marker is always at the left edge. Bars are placed by absolute time, so midnight and daylight-saving changes need no special case. Minimum and maximum cover the visible published intervals; unknown intervals stay empty with a short note (*Vanaf HH:MM nog niet bekend*). Only complete published days are used, and a snapshot stays usable after midnight until its `validUntil`. | Always |
| Weer / Thuis (solar) | With `--solar solar.local.toml`, see [Solar production](#solar-production). | When an installation is configured |
| Nieuws | One rotating lead story followed by the next stories. On each turn the list moves up while the lead slides out to the left, and the top story becomes the new lead. In **Vandaag** with [news feeds](integrations/news-rss.md) configured the stories are real: a photo-led lead when a source allows photographs (the photograph with a dark translucent panel holding headline, publisher and age) or a typography-led lead otherwise (scope, headline, optional introduction, publisher logo or name and age), a list of upcoming stories with publisher and age, a status chip and a note when a source is unavailable. Enter on a story opens a sheet with a real link to the publisher's page. Without any configured news file, and in the demonstrations, the stories are fictional with illustrations and a QR concept, clearly labelled. | When stories exist |

Morning audio is a concept sheet behind the music control: three playlists,
play and pause, volume steps and a *Langzaam opbouwen* switch next to them.
When the switch is on, one line explains the increase (*Van 10% naar 32% in 15
minuten*); when it is off, only the switch remains. It plays nothing.

Traffic events read as one plain sentence each: *Ongeval op de A9*,
*Werk aan de weg op de N242*, *Normale spits op de A5*. A suspected cause is
phrased as a possibility (*Mogelijk drukker door omrijdend verkeer*) with a
neutral icon. Its sheet says it is not confirmed.

The route drawing is the true shape and scale of the route over the shared
[PDOK basemap](integrations/pdok-basemap.md), which the backend composes and
stores in the snapshot (`map.base`, kilometres around the route; no network
requests in the page). The route colour shows the whole journey's delay, not
delays per road section. Demonstration scenarios feed it fictional geometry and
say *Fictieve route, geen echte routering*. What HERE's terms allow is in the
[commute guide](commute.md#map-display); `base_map = false` switches the map
off.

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
- Both appliances follow [solar-aware timing](#solar-aware-appliance-timing) when
  a fresh solar forecast exists.
- **Waste** reminders (demonstration): on collection day, before the put-out time. With a real
  HVC calendar the card follows [the waste block](#waste-block) instead.

## Actual household mode

**Vandaag (lokaal)** appears when a snapshot exists. `js/briefing.js`
(`buildLive`) maps the snapshot into the same briefing shape the scenarios use.
It adds display symbols and local times but computes no advice of its own: the
weather and appliance advice come from Habiwise's Python application layer.

| Part | Source | When the source is missing |
| --- | --- | --- |
| Clock, date, greeting | This computer | — |
| Sunrise, sunset, daylight | [Solar geometry](solar-geometry.md) | *Niet beschikbaar* with the reason |
| Current weather, hourly strip, clothing, umbrella or raincoat, frost | [Open-Meteo](integrations/open-meteo.md) via the snapshot | A *Geen actuele weersverwachting* panel with the reason |
| Opening line and background | The same forecast | A neutral sky and *Er is nu geen actuele weersverwachting.* |
| Price chart, dishwasher and washing machine | [Zonneplan](integrations/zonneplan.md) cache via the snapshot | *Niet beschikbaar* with the reason |
| Two-hour precipitation, KNMI radar | [KNMI rain radar](integrations/knmi-radar.md) via the snapshot after `--refresh-radar` (own Open Data API key) | *Radar niet beschikbaar* with the reason; missing data never becomes dry weather |
| Waste: bin card on the evening before and the morning of a collection | [HVC calendar](integrations/hvc.md) via the snapshot after `--refresh-waste` | Nothing without a stored calendar; otherwise, when the calendar cannot be trusted, an "Ophaaldagen onbekend" card on *Thuis* with the reason (unreachable, too old, other address, schedule ended). Never a made-up date |
| Departure advice and traffic screen | [Commute](commute.md#morning-studio) via the snapshot (HERE Routing, NDW) after `--refresh-commute` | *Reistijd niet beschikbaar* with the reason. Without any commute configured, the labelled demonstration traffic stays |
| News | [RSS feeds](integrations/news-rss.md) you configure (`--news`, `--refresh-news`); headlines and links only unless you allow introductions; no images | Per source *Niet beschikbaar*; with no usable source *Geen nieuws beschikbaar* and the reason, never fictional news. Without any news file the labelled fictional examples stay |
| Audio | Demonstration data | Labelled *Concept*; never on the morning cards |

The studio re-checks the snapshot every minute while it is open. Weather older
than two hours turns *Verouderd* and loses its advice, and the opening line says
the forecast is outdated. Past hours disappear. Appliance advice disappears
once its recommended start has passed, because the studio cannot know whether it
was followed; postponed laundry stays until tomorrow's start. The price
marker follows the clock. After 13:00 a tomorrow without prices reads as
unknown rather than unpublished. The weather or prices become *Niet
beschikbaar* once nothing current is left. It
never falls back to a scenario. Real data carries its source as the chip label
(*Open-Meteo*, *Zonneplan*); *Lokaal berekend* marks values calculated on this
machine.

## Data and provenance

`js/briefing.js` builds one plain briefing object; the presentation only reads
it. Every data block says where it came from:

| Status | Label | Meaning |
| --- | --- | --- |
| `real` | Lokaal berekend | Calculated on this machine from your configuration. |
| `stale` | Verouderd | Real, but older than its freshness window or for an earlier date. |
| `unavailable` | Niet beschikbaar | Not configured or not built yet; the reason is shown. |
| `simulated` | Gesimuleerd | Demonstration data. |

Status and freshness stay in the snapshot, but the screens show a label only when
something needs attention: fresh (`real`) data carries no green dot or provider
label, while *Verouderd*, *Niet beschikbaar* and *Gesimuleerd* are always flagged.
The "why" sheets still name the source in full. Screens never show command-line
instructions: unavailable states read as short Dutch messages (for example *De radar
is nog niet beschikbaar.*); how to refresh is in the guides. One unavailable provider
leaves the other sections unaffected.

### Solar production

`python -m habiwise.morning_studio household.local.toml --solar solar.local.toml`
adds the `solarProduction` block (no extra request; it uses the stored weather, and
never simulated weather). It holds `provenance` (real, stale or unavailable with a
reason, or `not-configured`), `source`, `capacityWp`, `acRatingW`, `hourly[]` (start, end,
`state` estimated, night or unknown, `powerW`, `energyWh`, six `slicesWh`, clear-sky
values) and `days[]` (complete flag, full-day, covered and clear-sky Wh). Python does
all physics; `js/solar.js` only sums slices from the current clock, words the result in
Dutch and hides itself without an installation.

- **Weer:** each of the eight hours of the weather strip shows its expected output
  (W or kW with a bar scaled to the largest visible value, never enlarged; confirmed zero reads *0 W*, a missing forecast is dashed). The strip has only the rows with content: time, icon and temperature always; precipitation only when some visible hour has any; solar only when some visible hour has positive production; the day strip shows sunrise and sunset
  on one line and the solar statement on a second:
  *Meeste zonneopbrengst rond 14:00 · Vandaag nog ongeveer 2,4 kWh verwacht* (the full-day
  estimate is in the snapshot, not on this screen). Also *Nauwelijks
  zonneopbrengst verwacht*, *Vandaag geen opwekking meer verwacht* (with tomorrow), and a
  passed peak is never shown. The precipitation card keeps its full height.
- **Thuis:** the layout follows the content: advice cards only when there is advice, and the price chart and the solar chart are independent. Both available: two vertically aligned charts. Only solar: its chart takes the space (stale data stays visible and labelled *Verouderd*). An unavailable source is one compact line, and with neither the scene shows one calm line. No fictional values fill a gap. The solar chart is an hourly chart below the price chart. Its heading gives the
  modelled energy inside exactly the visible 24-hour window (*ongeveer 12,4 kWh*; with
  hours that have no forecast only *bekende uren ongeveer …*, never a guaranteed
  minimum), and the power scale is stated separately (*schaal 0 tot 5 kW*). This rolling
  total is not the calendar-day total (that stays in `days[]`). Same window, ticks, *nu* marker and midnight divider as the price chart; hourly bars are
  not turned into quarter hours; hours without
  a forecast are hatched and empty. The clear-sky reference is in the snapshot and the
  command-line report but is deliberately not drawn: on grey days it dwarfed the expected
  output. Solar is gross production, not surplus or savings.
- Stale data is dimmed and labelled; no weather gives a short reason.

### Sources and licences

The settings sheet (sliders button, or `S`) has **Bronnen & licenties**: one central
list of every source with its licence, a link and what Habiwise changed (Open-Meteo CC
BY 4.0, KNMI CC BY 4.0, Kadaster BRT via PDOK CC BY 4.0, HERE Platform Terms, NDW CC0,
Zonneplan, NOS/NH Nieuws RSS). Non-commercial use is not treated as an exemption from
attribution. Compact attributions stay on the screens that need them: Open-Meteo is credited only in this sheet (the weather screen carries no label), *Bron: KNMI · Kaartgegevens: Kadaster
(BRT), via PDOK* under the radar, *Route: © HERE · Kaartgegevens: Kadaster (BRT), via
PDOK* on the route map, and the publisher on every news item. The Zonneplan terms
check is still open (issue #77), so its attribution wording is unverified. The list
lives in `js/studio.js` (`SOURCES`); it includes the calculated solar production.

The briefing contract (`habiwise.morning-briefing`, version `0.1.0`) is
**unstable** and evolves directly while this is a prototype. Its shape:

```text
schema, version, generatedAt, locale, timezone
context   scenarioId, mode (demo|live), date, localTime, now, dayType, workLocation
scenes    ordered ids of scenes with content
morning   headline {kind, params}, atmosphere {phase, sky}, advice[]
weather   provenance, current, developments[], hourly[], nowcast, advice[],
          radar, solar
precipitation  provenance, advice {code, ...}, series[] {validAt, kind
          (observed|forecast), intensityMmPerHour}, radar {frames[], map (PDOK
          basemap in km around the household)}, source, coverage (no coordinates)
mobility  provenance, journey {minutes, normalMinutes, delayMinutes,
          arriveIfLeavingNow, typicalKnown, roads}, alternatives[] {name,
          minutes, arriveAt, sooner}, later[] {departAt, minutes, arriveAt,
          sooner, sameRoads}, advice, events[], map {fictional, routes[]
          {role, path [[x, y] metres]}, markers[]}, road | null
          (or {unavailable, provenance} for a configured commute without
          usable data)
household provenance, tariffs {currency, unit, today {status, slots[]
          {startMin, endMin, price}}, tomorrow {status}} | null, advice[], nowMin
news      demo: provenance, fictional, sections[] {items[] {..., art}} | null
          live: provenance, partial, sources[] {id, name, scope, provenance, logo},
          articles[] {id, source, headline, url, publishedAt, introduction?,
          provenance} (snapshot) / stories[] (briefing); see the news guide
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
forecast into the weather block and its advice without any I/O, and
`habiwise.energy_briefing` adds cached Zonneplan prices and appliance timing.

| Command | Provider requests |
| --- | --- |
| `python -m habiwise.morning_studio household.local.toml` | None. Solar times are calculated; the stored forecast is re-evaluated. |
| `… --refresh` | At most one Open-Meteo forecast request, and none when the previous attempt, successful or not, was less than 15 minutes ago. |
| `… --refresh-waste` | HVC calendar: address lookup, one calendar year (two from November), the stream names. At most every 12 hours, 2 hours after a failure; opt-in; the maintainer allows it, HVC's own conditions are unconfirmed (#29). |
| `… --simulate` | None. Stores a fixed demonstration forecast, labelled `simulated`. The refresh cooldown is kept, so switching between simulated and real weather never adds a request. |
| `… --output-dir DIR` | Writes to `DIR` instead of `prototypes/morning-studio/data`. |
| `… --zonneplan-cache PATH` | None. Reads prices from another Zonneplan cache file. |
| `… --news FILE` | None. Uses your [news sources](integrations/news-rss.md) for the stored news. |
| `… --radar FILE` | None. Uses your [radar configuration](integrations/knmi-radar.md) for the stored radar. |
| `… --radar FILE --refresh-radar` | At most three KNMI requests (listing, download URL, file); one when the newest file is unchanged; none when the previous attempt was less than 5 minutes ago. |
| `… --routines FILE` | None. Reads your [daily routines](#day-context) for the context block. |
| `… --news FILE --refresh-news` | At most one request per enabled feed, none for a feed requested less than 30 minutes ago (failed attempts count). |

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

### Day context

The `context` block describes the household's day without any provider request, so
the studio can follow the clock between snapshots (#85). It lists the local date, the weekday, `dayType`
(`workday` or `free`), the parts of the day as contiguous intervals with their local
start and end (`night`, `morning`, `midday`, `dinner`, `evening`), the part of the day
at the moment of the snapshot (`phase`), and `validUntil` (local midnight).
`commute.window` is the time in which commute advice is still relevant on this day
(`null` on a day that is not a workday) and `commute.relevant` says whether `now`
is inside it. Boundaries are absolute instants with the local offset, so daylight-saving
days need no special case. In **Vandaag** the studio uses it, and re-checks every minute, to:

- name the first scene after the part of the day (*Ochtend*, *Middag*, *Avond*, *Nacht*;
  the dinner and evening parts both read *Avond*);
- hide commute advice, the stale-travel card and the *Onderweg* scene outside the commute
  window, on free days and on public holidays (the demonstration traffic follows the same
  rule), instead of letting it age on screen;
- show at most three cards in the first scene, chosen for the part of the day by the policy in
  `context.cards` (`day_context.CARDS_BY_PHASE`): the morning leaves and dresses (commute,
  frost, rain, clothing, machines), the afternoon plans machines and watches the weather turn,
  the evening only keeps tonight's frost and what can run tonight or tomorrow. Clothing and
  commute advice never appear after the morning, and no card is made up when none is offered.
  When nothing remains, the clock and greeting stand alone, centred;
- let the sky follow the sun: dark before dawn and after dusk, warm around both (from sunrise
  and sunset in the snapshot, or fixed clock times when the solar block is unavailable);
- greet a free day (*Fijn weekend*, *Fijne Koningsdag*, *Fijne vrije dag*) once the weather
  has nothing more urgent to say;
- from 20:00 summarise tomorrow from the stored hourly forecast (*Morgen regen vanaf
  14:00, −2° tot 5°. Dan is het Koningsdag.*; an ordinary weekend is not mentioned). Without a forecast that covers tomorrow's
  daytime it says there is none, and it never guesses.

Advice whose own deadline has passed is dropped as before. A snapshot from another
day (past `validUntil`) or without a context block keeps the earlier behaviour: nothing is
hidden and the part of the day follows the default boundaries on the clock. Habiwise never infers that somebody is at home or at work:
commute advice is relevant by routine, not by presumed location. Public and school
holidays are not consulted yet (#27, #28), so a holiday on a workday is still a workday.

Defaults are assumptions, labelled `standard` in `origins` only for a file you supply:
workdays Monday to Friday; morning from 05:00, midday from 12:00, dinner from 17:00,
evening from 20:00; commute advice between 05:00 and 10:00. A private TOML file
changes any of them:

```toml
[routines]
workdays = ["mon", "tue", "wed", "thu", "fri"]  # mon … sun
morning_from = "05:00"
midday_from = "12:00"
dinner_from = "17:00"
evening_from = "20:00"
commute_from = "05:00"
commute_until = "10:00"
```

Times are `HH:MM` on the household's clock and must rise in the order above. An
invalid file is refused with exit status 2 before anything is written.

### Waste block

The `waste` block holds the stored HVC calendar (`stored`: dates, kinds, short names, the
fingerprint of the address, `coveredUntil`) and what the studio needs to show it
(`days`). Each day lists its items and two windows computed from the routines: the
*evening before* (from `dinner_from` until midnight) and the *same morning* (until
`midday_from`). The studio only compares the clock with these windows, so the card
appears at the right time without another snapshot:

- one card per collection day in the first scene, pinned and ahead of the other cautions:
  "GFT buiten zetten / Wordt morgen opgehaald." the evening before, "Wordt vandaag
  opgehaald." in the morning; two bins on one day share one card
  ("GFT en papier buiten zetten"). HVC publishes days, not times, so none is shown. At night and
  from midday the card is not offered (`day_context.CARDS_BY_PHASE`);
- *Thuis* shows one bin card, only in the same two windows and only for that collection (names
  large, "Wordt morgen opgehaald" below, "Zet vanavond buiten" the evening before). The price and
  solar charts then share the row with it and get narrower; on every other day they run full width
  and nothing about waste is shown;
- the calendar is `real` for seven days after it was fetched, `stale` until five weeks (the
  card says how old the schedule is) and not shown after that, because a date may have
  moved. A calendar for another address is never shown;
- `coveredUntil` is the end of the calendar HVC has published. When it is less than 21 days
  away (typically around New Year, before the next year's schedule exists) the calendar still
  works until then, and once it has passed no collection can be announced. For that case, and
  for an expired, unreachable or other-address calendar, the bin card on *Thuis* reads
  "Ophaaldagen onbekend" with one line on the problem, because silence would hide a missed
  collection. A short outage while the stored calendar is still valid stays silent. The next
  year is requested only from November, so an empty January never reads as "no collections";
- the bin names are Habiwise's for GFT, restafval and papier, and HVC's own (cut at the first
  comma) for other streams. The card shows each kind by
  shape and colour: apple core and green for GFT, cardboard box and blue for paper, bottle and can
  in orange for plastic and cans (PMD; bottle and can), a knotted bag and grey for residual, a T-shirt and violet for
  textile, the plain bin and grey for any other stream. A stream Habiwise does not recognise keeps
  HVC's own name, never becomes "restafval", and gets no "Zet vanavond buiten": the card says it is in
  the calendar, because it may be dropped off or collected on appointment. Recognised kinds and their
  evidence are listed in [the HVC guide](integrations/hvc.md#waste-kinds). Two kinds on one day
  show both icons. The colours follow what people commonly know; HVC's own bin colours could not be
  confirmed (the host is not reachable from the development environment) and vary by municipality, so the
  kind is never conveyed by colour alone. A calendar that cannot be trusted uses a calm pale-yellow warning
  triangle with a white title, never the orange of PMD; red is kept for serious faults.

### Weather block

```text
weather   provenance (real|stale|unavailable|simulated), reason (when unavailable)
          source {provider, model, attribution, url, license}, retrievedAt
          current {validAt, temperatureC, apparentTemperatureC,
                   relativeHumidityPercent, precipitationMm, windSpeedKmh,
                   windBeaufort, windDirectionDegrees, windGustKmh,
                   cloudCoverPercent, weatherCode}
          outlook {hours, until, minTemperatureC, maxTemperatureC, precipitationMm}
          hourly[] future hours only, same fields as current without windBeaufort,
                   plus globalHorizontalIrradianceWm2, directNormalIrradianceWm2 and
                   diffuseHorizontalIrradianceWm2 (W/m², preceding-hour means; the
                   studio ignores them, the solar forecast reads them)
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
so neither is produced yet. Departure advice comes from the
[commute block](commute.md#morning-studio); appliance advice from the
[household block](#household-block).

### Household block

`habiwise.energy_briefing` reads the [Zonneplan](integrations/zonneplan.md)
cache offline, exactly as `python -m habiwise.zonneplan show` does. The snapshot
command never calls the Zonneplan API, needs no Zonneplan credentials and never
writes the cache; all requests stay in `python -m habiwise.zonneplan refresh`
with its minimum intervals and `Retry-After` pause. `--zonneplan-cache PATH`
reads another cache file; by default it uses the same path as the Zonneplan CLI.
Account and connection identifiers stay in the cache.

```text
household provenance (real|stale|unavailable), reason (when unavailable)
          source {provider, section}, fetchedAt, currency, unit, taxIncluded,
          validUntil
          tariffs {today {date, intervals[] {start, end, price}},
                   tomorrow {date, status (published|not-published|unknown),
                             expectedFrom, intervals[]}}
          advice[] id, kind, tone, certainty, params, reason {kind, params}
```

| Provenance | When |
| --- | --- |
| `real` | The cache is fresh by the Zonneplan integration's own rules. |
| `stale` | A refresh is due, but a cached price still covers now. Prices already published stay valid, so the advice remains; tomorrow becomes `unknown`. |
| `unavailable` | `no-cache`, `not-selected`, `cache-invalid` (the file is left unchanged), `clock-before-cache`, or `no-current-prices`. |

Prices include tax where Zonneplan reports it. `validUntil` is the end of the
continuous published prices from now. Tomorrow counts as `published` only when
cached intervals cover the whole day; an unpublished day is never estimated.
`expectedFrom` is 13:00 local, the Zonneplan integration's own publication
assumption: from then on clients treat a missing tomorrow as `unknown`.

| Advice | Rule |
| --- | --- |
| `dishwasher-delay`, `dishwasher-anytime` | Daily. The cheapest quarter-hour start from now that finishes by 18:00; after that, the cheapest start that still finishes today. `delay` when it saves at least €0.05 against starting now. |
| `washer-today`, `washer-postpone` | The cheapest start today that finishes by 22:00 and avoids the dishwasher run. Postpone only when tomorrow's prices are published and save at least €0.20 and 30%; then the advice is `known`, with tomorrow's start. A run today that costs nothing or earns money (zero or negative prices) is never postponed. |
| `dishwasher-solar`, `washer-solar` | The planned window differs from the price-only one and the sun covers at least half of the run. |
| `dryer-today`, `robot-vacuum-today` | Planned runs of appliances listed in the planning file; they exist only through the plan. |

### Solar-aware appliance timing

Task 031C, built to the design agreed in the project (cost per whole programme, planning
together, settings with an origin). Inputs: the cached tariffs, the
snapshot's `solarProduction` block and the optional `--planning planning.local.toml`
(example: `planning.example.toml`). No request is made and no device is controlled.

- **When it runs.** Only with a *fresh* production block. Without one (no installation,
  stale, not yet refreshed) the advice is exactly the price-only advice above, and the
  dryer and robot vacuum get none. A price-only window whose production is unknown is
  kept as it is.
- **Cost of the whole programme.** Each appliance has a power profile per quarter hour
  (one flat value, or phases such as heating and spinning). For every possible start,
  each quarter draws its profile. *Possible surplus* is modelled gross production minus
  the fixed use (base load, cooking) and what earlier planned runs already use. That part is
  valued at the **feed-in price** it replaces (market price before tax, plus a surcharge,
  minus feed-in costs); the rest is bought at the **purchase price** including tax. The
  start with the lowest total wins, not merely the cheapest first quarter, and a sunny
  window loses when feeding the grid pays more than buying elsewhere does.
- **Together, within the connection.** Appliances are planned in the order that gives
  the lowest total (all orders for up to five). Net import may never exceed the main
  fuse (single phase, current × voltage) in any quarter, so heavy appliances take turns
  and stay off the cooking peak. An appliance that fits nowhere gets no card and is
  listed as `unplaced`.
- **Ties.** Starts within half a cent count as equal; then the one whose sun survives a
  30 % shortfall wins, then the one with the most spare sun (the smallest margin between the
  modelled power and the load, so one cloud does not undo it), then the cheaper, then the
  earlier. Without sun the earliest start stays.
- **After midnight.** An appliance with `finish_next_day = true` may finish by its
  `finish_by` tomorrow morning and so may start after midnight, as long as the prices and
  the production for every quarter up to that time are known. Until tomorrow's tariffs
  (around 13:00) or tomorrow's sun are known the appliance gets no planned advice and is
  listed in `household.planning.awaitingTomorrow`: nothing is claimed about the best
  moment. `params.startDay` and `params.finishDay` (`today` or `tomorrow`) say on which day
  a window begins and ends; the cards print "(morgen)" after a time that is tomorrow.
  `start_after` is a clock time today. Runs are counted in real elapsed time across the
  clock changes.
- **Postponing** the wash to tomorrow stays a price-only decision. A postponed wash is
  not planned today.
- **Quiet hours.** Washer, dryer and robot vacuum never start before 07:00. When that kept
  the run out of a cheaper night, the record carries `daytimeOnly` and the card says
  "Goedkoopst overdag"; "Goedkoopste stroom" is only used when it is true.
- **Settings and origin.** Base load, cooking (your times, assumed average), fuse,
  feed-in rules and appliance profiles come from the planning file; each carries
  `standard` (an assumption) or `filled`; `learned` is reserved for measured profiles
  later. The snapshot's `household.planning` lists them for the explanation. Defaults:
  base load 300 W, cooking 17:30 to 19:30 at 2.5 kW, 1×25 A at 230 V, feed-in = market
  price + €0.02 + 10 % of a positive price with no feed-in costs (**not verified with
  Zonneplan**), dishwasher 1.05 kWh over 165 minutes (ready by 18:00), washing machine
  1.4 kWh over 120 minutes (22:00), and, only when listed, dryer 2.5 kW for 75 minutes
  (22:00, assumed condensing) and robot vacuum 50 W for an hour (17:00). Where the
  market price is missing the feed-in value is unknown, the plan says so
  (`feedInKnown: false`) and solar power counts as free.
- **No savings claims.** Cards name a start and finish and, when the sun covers at least
  half of the run, say so (*grotendeels op zonnestroom*, shown as *zon* in the planning
  card). The *Waarom* text explains the method and that production is modelled and the
  feed-in price an assumption.
- **Planning card.** With three or more planned appliances the cards merge into one
  *Dagplanning* card ordered by start time; waste and a postponed wash keep their cards.
- **Not built yet.** A *Gestart* button and detecting a running appliance from
  consumption, a P1 or Growatt source, and electric-car charging.

Appliance profiles are assumptions, not measurements. A run is only proposed where
every quarter hour has a published price.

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
| Route drawing | MapKit `Map` with a `MapPolyline` from the snapshot's local metres, anchored from the client's own private configuration. Whether HERE geometry may be drawn on MapKit is unresolved, see the [commute guide](commute.md#map-display). |
| News lead | The article's own image, with an `AsyncImage` placeholder. |
| QR concept | `CIQRCodeGenerator` from Core Image with a real article link. |

Design tokens and their tvOS equivalents are in the
[design specification](morning-studio-design.md).

## Screenshots

The first row and the demonstration traffic screen use simulated scenarios. The commute screens below are rendered from fixture snapshots built through the real command with fictional routes, not from a live run.

| | |
| --- | --- |
| ![Morning scene on a grey working day with clothing and departure advice.](assets/morning-studio/morning-workday.jpg) | ![Weather scene in heavy rain with hourly strip, two-hour precipitation timeline and radar placeholder.](assets/morning-studio/weather-rain.jpg) |
| ![Demonstration traffic screen with fictional data: an incident adds 49 minutes on a fictional route drawn at true shape, two dotted alternatives and advice to work from home first.](assets/morning-studio/mobility-traffic.jpg) | ![Household scene on waste collection day with waste, washing machine and dishwasher actions above a tariff chart.](assets/morning-studio/household-waste.jpg) |
| ![Traffic screen from a commute fixture: 75 minutes against 48 typical, two accidents and a jam reported on the route, the true-shape route drawing, and advice to take an alternative that arrives 18 minutes sooner.](assets/morning-studio/commute-live-alternative.jpg) | ![Traffic screen from a commute fixture where leaving now is advised: 49 minutes against 48 typical, later departures arrive later, one reported obstruction with no noticeable delay.](assets/morning-studio/commute-live-leave-now.jpg) |
| ![Rain now: observed intensity, chart and radar.](assets/morning-studio/radar-raining.jpg) | ![Rain expected: statement, chart and forecast frame.](assets/morning-studio/radar-rain-expected.jpg) |
| ![Dry, from a real KNMI file with a fictional household.](assets/morning-studio/radar-dry.jpg) | ![Stale radar: no advice.](assets/morning-studio/radar-stale.jpg) |
| ![Incomplete data: only what the complete steps support.](assets/morning-studio/radar-missing-data.jpg) | ![Radar unavailable with reason.](assets/morning-studio/radar-unavailable.jpg) |
| ![Onderweg on the shared PDOK basemap, fictional route, alternative and incident.](assets/morning-studio/onderweg-map.jpg) | ![Bronnen & licenties sheet listing every source, licence and modification.](assets/morning-studio/bronnen-licenties.jpg) |
| ![Morning scene with the departure advice first and pinned.](assets/morning-studio/commute-live-morning.jpg) | ![Traffic screen 40 minutes after the request: marked stale, the advice replaced by a note that the travel time is outdated.](assets/morning-studio/commute-live-stale.jpg) |
| ![Traffic screen when the stored estimate has expired: no numbers, only the reason.](assets/morning-studio/commute-live-unavailable.jpg) | ![News scene with a rotating fictional lead story, its illustration, summary and source, and the next stories.](assets/morning-studio/news.jpg) |
| ![News scene with a photo-led lead from fictional feeds and an original fixture photograph: a dark translucent panel over the lower part holds the headline, publisher and age.](assets/morning-studio/news-live.jpg) | ![News scene without a photograph: the intentional typography-led lead, the next stories from a national and a regional source and a status chip.](assets/morning-studio/news-text-only.jpg) |
| ![News scene when no source is usable: an honest unavailable state with the reason.](assets/morning-studio/news-unavailable.jpg) | ![Morning audio concept sheet with playlists, volume and the gradual volume increase switch with its one-line explanation.](assets/morning-studio/audio.jpg) |

## Limitations

- Calendar has no real source in the studio yet. Waste comes from HVC only after
  `--refresh-waste`, and checking it against the official calendar around holidays is
  still open (#29). News is real only for feeds you configure and
  has no photographs unless a source sets `photos = true`, and no publisher
  logos unless you supply a logo you may use, because reuse rights beyond
  headlines are not established; see the
  [news guide](integrations/news-rss.md#usage-conditions). The news scene was
  checked offline with fictional feeds and passed the maintainer's live smoke
  test with NOS and NH Nieuws (headlines and, where enabled, photographs).
- The commute screens were checked offline with fixture snapshots in headless
  Chromium. The combined command passed a live smoke test, but the studio has
  not yet displayed a live result. The basemap shows only the larger places, motorways and main roads (issue #88).
- The weather has no precipitation probability, road surface
  temperature or expected developments; the radar rain statement is not yet an
  advice card; the hourly strip shows model
  precipitation for the hour that ends at the label.
- Appliance profiles, the 18:00 dinner deadline and the 22:00 washing deadline
  are fixed; there is no configuration for them yet.
- The live mapping and display states were checked offline in headless
  Chromium with fixture snapshots; `--refresh` and the Zonneplan cache path
  were tested with fake providers only. The maintainer smoke test above
  covers the real sources.
- The radar screens were checked with fixture snapshots (the dry one from a real KNMI file with a fictional household) in headless Chromium; the maintainer's live check is pending. Real QR links, audio playback and device control are not
  implemented. Demonstration news illustrations are drawn placeholders.
- Gas prices and a solar generation forecast are not shown. They are planned
  as separate increments, gas on its own card in EUR/m³.
- Background animation is unchanged; improvements are tracked in
  [issue #80](https://github.com/GigaaG/habiwise/issues/80).
- Fonts fall back to Segoe UI Variable on Windows; SF Pro is used only where the
  system provides it. No Apple fonts or symbols are bundled.
- Checked in Microsoft Edge on Windows at 1920 × 1080. Other browsers and TV
  hardware are untested.
