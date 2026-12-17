# Commute intelligence (early, read-only)

Ask how long your drive takes now, how that compares with normal, and which
traffic events lie on your route. It is an explicit command you run: no
background service, scheduler or database. [Morning Studio](#morning-studio)
shows the result when you ask for a refresh.

```powershell
uv run python -m habiwise.commute_cli --commute commute.local.toml --later 30 60
uv run python -m habiwise.commute_cli --commute commute.local.toml --later 30 60 --live --fetch-ndw --arrive-by 09:00
```

Without `--live` it prints how many requests it would send and nothing else.
Windows setup of the key and the private commute file is in the
[HERE guide](integrations/here-routing.md#windows-powershell-instructions).

## What you get

- **A recommendation** (see [the advisor](#departure-advisor)): leave now, take
  the alternative route, work from home first and leave later, or expect
  significant delays, with the arrival time of every option compared.
- **Fastest route**: duration now, typical for this time of day, free-flow, the
  difference with each, length and road numbers, plus up to two alternatives.
- **Preferred route**: when `via` waypoints are in your commute file, a second
  request pins the route through them (`passThrough`), so your habit is shown
  next to the fastest route. Without waypoints it says so; it never guesses.
- **Later departures**: `--later 30 60` estimates leaving in 30 and 60 minutes
  along the preferred route (else the fastest).
- **Traffic situations on the route** (`--fetch-ndw`, or `--ndw FILE` for a saved
  copy): NDW jams, accidents, obstructions, closures, lane restrictions, speed
  limits and roadworks within 40 m of the route and valid between departure and
  arrival. Those travelling in your direction are listed as *confirmed*. Those
  whose direction is unknown are listed separately and never counted as causes.
  Opposite-carriageway and crossing situations are only counted. Records of one
  NDW situation (for example both carriageways of roadworks, or a lane closure
  plus its speed limit) are shown once. The summary calls them *candidates*:
  proximity does not prove an event causes a delay.

Every missing value is shown as `unavailable`, never as zero.

## Departure advisor

`habiwise.departure_advisor.advise` is deterministic and provider independent. It
compares **estimated arrival times** (departure plus duration), because a shorter
predicted drive after a later start is not an earlier arrival. `--arrive-by
HH:MM` sets an optional latest arrival (local time, today; a time that has passed is reported as missed, never moved to tomorrow).

| Recommendation | When |
| --- | --- |
| Take the alternative route | An alternative (or, with `via` waypoints, the fastest route) arrives at least **5 min** sooner than your route now, and no later start does better. |
| Work from home first and leave later | A later departure arrives at least 5 min sooner, **or** your drive now is significantly delayed and waiting cuts the drive by at least **15 min and 25%**, while still leaving **5 min** spare before your latest arrival if you set one. When the arrival is not earlier, the advice says so. |
| Expect significant delays | Your drive now is significantly delayed, or misses your latest arrival, and nothing is better. |
| Leave now | Otherwise. |

A drive is *significantly delayed* when it is at least **15 min and 20%** slower
than typical (free-flow when typical is unavailable). These thresholds are
pragmatic starting values, not provider facts, kept as named constants in the
module. With no estimate it says so instead of advising; without a typical or
free-flow duration it states that the delay cannot be judged.

**Causes are never invented.** A delay of 5 min or more is followed by what NDW
*reported* on your route in your direction, the subset that is a *possible*
cause (jam, accident, obstruction, closure, lane restriction, roadwork; speed
limits are reported only), or "cause unknown". Unconfirmed-direction situations
and an unavailable feed are stated as such.

## Limits and rules

- **Requests**: at most four HERE requests per run (fastest, preferred if
  configured, one per later departure), no retries, stop at the first failure
  or unusable response. NDW adds one download of the national feed (about
  230 KB) and only when asked.
- **Stored HERE data**: the command itself writes nothing. The Morning Studio
  snapshot keeps the derived estimate and a route drawing for at most two hours
  (see [below](#morning-studio)), in a local, Git-ignored file. Transaction
  counting and your allowance are unverified.
- **Privacy**: your origin, destination and waypoints live only in
  `commute.local.toml` (ignored by Git). Output contains no coordinates, street
  names, key or provider error text; only the HTTP status is shown.
- **Trust**: NDW data is open (CC0) but as-is; events missing from the feed are
  not proof of a clear road. Provincial roads may be under-covered, see the
  [NDW report](integrations/ndw-traffic.md).

## Design

`habiwise.commute` holds the neutral model, the event filter and the summary.
`habiwise.here_routing` and `habiwise.ndw_situations` translate the two
providers into it and are the only places that know their formats.
`habiwise.geometry` provides the distance and direction maths without a new
dependency. The command is `habiwise.commute_cli`.

Event kinds are `jam`, `accident`, `obstruction`, `closure`, `lane_restriction`,
`speed_limit` and `roadwork`. Uncertain (`probable`) records, rerouting,
general network measures and hard-shoulder running are not events. Reading
NDW's unspecified lane measure as a lane restriction is an assumption.

## Morning Studio

```powershell
uv run python -m habiwise.morning_studio household.local.toml --commute commute.local.toml --refresh-commute --arrive-by 09:00
```

`--refresh-commute` is the only thing that contacts HERE and NDW: one bounded
request set (at most four HERE requests, `--later` defaults to 30 and 60, one NDW
download), at most every ten minutes whatever the previous outcome. The studio
never makes a request: not per scene, rotation or page view, and the HERE key is
read from your private credentials by the command and is never in the snapshot
or the page (the page's Content Security Policy forbids all network access).
Without the flag the command only re-labels what is stored.

The snapshot's `commute` block (display neutral, produced by
`habiwise.commute_briefing` from the same model and advisor as the command)
holds the durations, arrival times, the advice and its cause **as codes** (the
studio writes the Dutch words), reported situations and a route drawing.

| State | Shown as | Rule |
| --- | --- | --- |
| Real | Berekend om HH:MM | Up to 15 minutes after the request. |
| Stale | Verouderd, berekend om HH:MM | Up to two hours. The figures stay visible, but the departure advice is replaced by "Reistijd verouderd": advice is for the moment it was calculated. |
| Unavailable | Reason shown, no numbers | Older than two hours (the block is then discarded when the snapshot is next written), not yet requested, or a clock before the request. |
| Simulated | Gesimuleerd | Only the fictional demonstration scenarios, and Vandaag when **no** commute is configured. A configured commute is never replaced by simulated traffic. |

On the morning screen the departure advice comes first (pinned when it changes
your plan or warns of delays). The traffic screen shows the travel time,
expected arrival, typical duration, your route (or the fastest when no `via`
waypoints are configured), alternatives and later departures **by arrival time**
(*niet eerder* when a shorter drive does not arrive sooner), and reported
situations only when they are in your direction and can slow traffic. They are
worded "gemeld", with a possible cause only when there is a delay to explain,
never as proven. A later departure is routed afresh, so it says *route kan
afwijken* when its roads differ (it is no longer labelled "same route"). A
latest arrival that has passed is shown as missed, never moved to tomorrow.

**Privacy of the drawing.** The snapshot holds metres east and north of the
middle of your routes, simplified to about 25 m, never latitude and longitude.
The shape and scale are true and north is up, so the file reveals no address,
but the shape of a long route is still personal: keep the file local (it is
Git-ignored).

### Map display

The drawing has no base map. The studio loads no images and makes no network
requests, and HERE's terms leave showing HERE results on another provider's map
unresolved, so the geographically correct part is the route itself, on scale
with a grid and scale bar. What was investigated (2026-12-17, primary sources
only; the HERE pricing pages did not show figures):

| Option | Findings |
| --- | --- |
| **Draw the route shape (implemented)** | No tiles, no key in the page, no terms question about third-party maps. Distances and the shape are correct; there are no place names or roads. |
| **HERE Raster Tile or Maps API for JavaScript** | Intended pairing with HERE routes. The [Platform Terms](https://www.here.com/en-gb/terms/here-platform-terms) allow layering non-HERE content over HERE content with attribution. HERE recommends caching tiles for at most 24 hours, forbids building a repository of location assets and serving one request to several viewers. It needs the key in the browser or a proxy, and the studio would need network access: a change to its offline design. Price and allowance **unverified**. |
| **HERE results on another map (MapKit, OpenStreetMap)** | The terms I read allow layering *your own* content over HERE content and forbid distributing Results to third parties except through your application. They neither mention MapKit nor say whether HERE geometry may be drawn on another provider's map. **Unresolved**: ask HERE or check your subscription before relying on it. |
| **Native tvOS client** | Would draw MapKit and anchor the drawing from its own private configuration (the snapshot is deliberately not georeferenced). Either HERE confirms drawing its geometry on MapKit, or the client draws a MapKit route for display while Habiwise keeps using HERE only for durations. Apple's terms and costs were not researched. |

Caching terms read: results may be cached as the response's cache headers allow;
without such a header up to 30 days (Positioning 24 hours, satellite imagery not
at all), longer only during the subscription term. The smoke test reported no
cache headers. The snapshot keeps the data for two hours at most, locally, and
shows no HERE data to anyone else (no sharing, no second viewer). These are
quotes from a page summarised by a tool: re-read §2.a and §3.c of the terms
before changing the lifetime or showing the data beyond your household.

## Validation

**Task 028D, live (maintainer, 2026-12-17):** three HERE requests and a
successful NDW download. The journey now took 49 minutes against 48 typical,
alternatives took 50 and 60 minutes, and leaving later brought no meaningful
benefit. The advisor recommended *leave now*, and NDW reported one
same-direction obstruction. That run is the first live validation of the
combined command and the advisor.

**Task 028E/028F, live Morning Studio (maintainer, 2026-12-17):** the full
studio smoke test succeeded with weather, Zonneplan prices, HERE routing, NDW
and departure advice. The briefly missing weather was caused by the test
worktree lacking the PDOK address-resolution cache; copying that cache fixed
it, and no weather defect remains.

**Expiry semantics.** The two-hour limit controls what the studio *displays*
and when the commute block is *removed on the next snapshot rewrite*. It is not
a guarantee that the file is physically cleaned two hours after the request:
until the snapshot is rewritten, the stored block remains on disk, though the
studio shows it as unavailable.

Offline tests with fictional responses cover the model, both adapters, the
advisor (including the maintainer's verified 028B smoke-test numbers as an
offline example, which advise *leave now*), the command, the studio block (ageing,
cooldown, bounded requests, no coordinates) and the refresh. The HERE request
shape was verified live in Task 028B and the combined command and advisor in
Task 028D. The studio integration itself has been checked offline with fixture
snapshots only.
