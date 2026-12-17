# HERE Routing API v8: commute discovery (Task 028B)

Status: the discovery passed its smoke test. Task 028C builds the first
on-demand integration on it, see the [commute guide](../commute.md).
The script [`scripts/here_routing_discovery.py`](../../scripts/here_routing_discovery.py)
exists for the maintainer's local smoke test. It complements the
[NDW report](ndw-traffic.md): NDW explains *why* a road is disrupted, HERE
estimates *how long* the drive takes.

Legend: **[D]** documented by HERE (linked), **[V]** verified by the maintainer's
smoke test (see [results](#smoke-test-results)), **[?]** open. Items in the
capability tables below are documented unless the results table verifies them.

## What the script does

- One explicit run sends **at most four requests** and never retries. A fifth
  request is refused in code. Without `--live` it prints the plan only.
- It reads your origin, destination and optional waypoints from a private
  `commute.local.toml` (Git ignores `*.local.toml`) and the key
  `HABIWISE_HERE_API_KEY` from the environment or the
  [private credential file](../configuration.md#local-credentials)
  (`HABIWISE_CREDENTIALS_FILE`, or `--credentials`).
- It never prints, logs or stores the key or any coordinate. The console shows a
  **shareable summary** (durations, road numbers, counts). A **private detail
  file** (`here-discovery.local.json`, ignored by Git) adds road names and the
  response headers. Review it before sharing.
- Requests, in order:

| # | Request | Purpose |
| --- | --- | --- |
| 1 | Departure now, `alternatives=2`, polyline, spans, route labels, incidents | Current, free-flow and typical duration; alternatives; road numbers, names and direction; jam factor per span |
| 2 | Departure in 30 minutes | Time-dependent prediction |
| 3 | Departure in 60 minutes | Time-dependent prediction |
| 4 | With `via` configured: departure now through your waypoints (`passThrough=true`). Without `via`: the HERE Traffic API v7 incidents in a 50 m corridor around the route of request 1 | Whether waypoints reproduce your preferred corridor, or what HERE Traffic adds over NDW |

With `--ndw actueel_beeld.xml.gz` it also matches an NDW snapshot to the
polyline of request 1 and prints anonymous counts (see
[correlation](#correlating-ndw-events-with-the-route)). With the NDW snapshot
it costs no further HERE requests.

## Windows PowerShell instructions

Run these from the repository root. All values below are fictional.

```powershell
# 1. Install the pinned dependencies once.
uv sync --locked

# 2. Use your existing portable credential file and add the HERE key to it.
#    Do not create another file. (Without this line the script would look for
#    .local.env in the repository folder.)
$env:HABIWISE_CREDENTIALS_FILE = "$env:USERPROFILE\.habiwise\.local.env"
notepad $env:HABIWISE_CREDENTIALS_FILE   # add a line: HABIWISE_HERE_API_KEY=<your key>

# 3. Describe the commute in a private file. Replace the fictional coordinates
#    with your own; `via` is optional and may hold several points.
@'
origin = "52.00000,5.00000"
destination = "52.10000,5.10000"
via = ["52.05000,5.04000"]
timezone = "Europe/Amsterdam"
'@ | Set-Content -Encoding utf8 commute.local.toml

# 4. Dry run: prints the plan, sends nothing, needs no key.
uv run python scripts/here_routing_discovery.py --commute commute.local.toml

# 5. Optional: one NDW snapshot to correlate (about 230 KB).
Invoke-WebRequest https://opendata.ndw.nu/actueel_beeld.xml.gz -OutFile ndw.local.xml.gz

# 6. Smoke test: sends up to four requests, once. Do not repeat it needlessly.
uv run python scripts/here_routing_discovery.py --commute commute.local.toml --live --ndw ndw.local.xml.gz
```

Run it once on a weekday morning shortly before you leave, so the three
departure times fall inside the commute. The script **stops at the first
unsuccessful HTTP response or unusable route response** (no routes, or no
duration) instead of spending the remaining requests, and reports only the
status code, never the provider's error text. Fields HERE does not return are
shown as `unavailable`, not as zero. Do not rerun it in a loop. To check the transaction count (see below), note your HERE
usage in the dashboard before and after the run.

Share the "Shareable summary" block from the console. Keep
`here-discovery.local.json`, `commute.local.toml` and `ndw.local.xml.gz`
private.

## Capabilities

| Question | Documented behaviour | Script reports |
| --- | --- | --- |
| Current, typical and free-flow duration | **[D]** [`duration`, `baseDuration`, `typicalDuration`](https://docs.here.com/routing/docs/routing-v8-duration): `duration` uses live traffic, history and free-flow, `typicalDuration` the time-of-day pattern, `baseDuration` free-flow speeds. `return=summary` gives per-section totals (add `typicalDuration` explicitly). `baseDuration` can exceed `duration`, so a "delay" can be negative. | All three totals, delay (`duration - baseDuration`) and the difference with typical |
| Departure now vs 30 and 60 minutes | **[D]** [`departureTime`](https://docs.here.com/routing/docs/routing-v8-time-dependent-routing) projects the route forward in time; traffic is on by default. `departureTime=any` ("planning mode") ignores live and predicted traffic. | Requests 2 and 3; how far ahead HERE differentiates is **[?]** |
| Alternative routes | **[D]** `alternatives` is 0 to 6; `return=routeLabels` names the two roads that differentiate a route ([guide](https://docs.here.com/routing/docs/routing-v8-get-alternative-routes)). Avoid options do not guarantee alternatives. | Up to two alternatives with labels, durations and road numbers |
| Geometry | **[D]** `return=polyline` returns a [flexible polyline](https://docs.here.com/traffic-api/docs/filter-geospatial-here-traffic-api-v7-tutorials) per section. | Point count only; the script decodes it for correlation |
| Road numbers, names, direction | **[D]** [`spans`](https://docs.here.com/routing/docs/routing-v8-span) `names` and `routeNumbers` (a route number has `value`, `language`, optional cardinal `direction` and level), plus `length`, `dynamicSpeedInfo` and `segmentRef`. Spans need the polyline and are indexed by polyline offset. | Metres per road number and direction, top road names (private file), metres with jam factor of 4 or more |
| Corridor via waypoints | **[D]** `via=...!passThrough=true` passes a point without stopping, splitting the route or reversing; `passThrough` is unsupported on origin and destination. | Request 4: compares duration and road numbers against request 1 |
| Incidents on the route | **[D]** `return=incidents` lists incidents per section. | Count by type and criticality only (descriptions are not kept) |
| HERE Traffic corridor query | **[D]** [`/v7/incidents` and `/v7/flow`](https://docs.here.com/traffic-api/docs/filter-geospatial-here-traffic-api-v7-tutorials) accept `in=corridor:<flexible polyline>;r=<metres>` and require `locationReferencing`. | Request 4 when no `via` is configured; incident count |

Field names inside `dynamicSpeedInfo` (`jamFactor`) and the Traffic response
(`results[].incidentDetails`) are read defensively and are **[?]** until the
smoke test. A missing field appears as zero, never as an error.

## Correlating NDW events with the route

No HERE request is needed to *test* the idea, only the route polyline of
request 1 and an NDW snapshot:

- **Position**: the script finds the nearest route segment for every NDW
  vertex. Within 40 m counts as on the route; 40 to 150 m is reported as a
  *near miss*, the signal for a parallel road or service lane.
- **Opposite carriageway**: NDW point events carry a bearing and linear events a
  polyline order. Comparing it with the route heading classifies *same*
  (below 45 degrees), *opposite* (above 135) and *other*. The thresholds are
  starting values **[?]**.
- **Road references**: HERE `routeNumbers` and NDW AlertC codes (resolved to
  road numbers through VILD, see the [NDW report](ndw-traffic.md)) use different
  identifiers; HERE `segmentRef` points to HERE topology and cannot be joined
  with NDW. Road number plus bearing is the practical link **[A]**.

Result to expect **[A]**: geometry and direction filter well on motorways with
separate carriageways, and are weakest at interchanges, slip roads and where a
parallel road is closer than the GPS-like precision of the NDW point.

## Cost, caching and fair use

**Not verified.** Official pricing pages are rendered by script and could not be
read in this discovery; third-party summaries disagree, so no figure below is
relied on.

- **Transaction counting [?]**: HERE meters Routing v8 per request. How
  `alternatives`, `via` or `spans` change the count is not documented in the
  pages read. The Waypoints Sequence API is documented as one transaction per
  100 waypoints. Compare your dashboard before and after the smoke test.
- **Free allowance [?]**: sources quote anywhere from 2,500 to 30,000
  transactions a month and mention a payment method on file. Check your own
  plan on the [HERE pricing page](https://www.here.com/get-started/pricing).
- **Caching [?]**: the HERE Platform Terms are said to forbid caching beyond
  what HTTP cache headers allow and to cap storage at 30 days (24 hours for
  Japan). The script records `Cache-Control` and similar headers of each
  response; the smoke test reported none, which grants no caching right. The
  Platform Terms (§2.a) allow caching as the cache headers permit and, without
  one, for up to 30 days; Morning Studio keeps a derived estimate for at most
  two hours (see the [commute guide](../commute.md#map-display)). Read the current
  [Platform Terms](https://www.here.com/terms/here-platform-terms) before
  storing any HERE result.
- **Fair use**: no polling rate is published in the pages read. Habiwise should
  query on demand: only inside the configured commute window, a few departure
  times, never per page view, with a short in-memory cache. This is a design
  rule, not a HERE requirement **[A]**.

## HERE Traffic corridor versus NDW

Hypothesis **[A]**, to be tested with request 4 and `--ndw`: HERE adds a
continuous *speed-based* signal (jam factor, delay in seconds) and
queue/slowdown information on every road including municipal ones, while NDW
names the cause (accident, closure, roadworks) with validity periods and is
open data (CC0). HERE's value is the duration estimate for *your* route and
departure time; its incident list probably overlaps NDW on motorways. Judge
the overlap from the shareable summary: HERE incident count in the corridor
against NDW events matched on the route.

## EV routing (documentation only)

**[D]** The same `routes` endpoint takes `ev[...]` parameters (consumption
model, initial and maximum charge, charging curve, connector types). It can
return consumption per section, state of charge and automatically added
charging stops, see [EV routing](https://docs.here.com/routing/docs/routing-v8-ev-routing).
`arrivalTime` is not supported with EV routing. Requests with `ev` count as
"Routing EV" only when the EV fields are set, per the HERE SDK documentation
(third-party summary **[?]**). Nothing here prevents adding it later: the
request builder takes plain parameters, the response summary already totals
per section, and no Habiwise contract depends on a car type. Habiwise
does not implement EV routing.

## Smoke test results

The maintainer ran the script once (2026-12-17, one commute route, the
shareable summary only). All four requests returned HTTP 200.

| Item | Result |
| --- | --- |
| Duration now / typical / free-flow | **[V]** 2873 s / 2901 s / 2539 s for 59.053 km. Now is 28 s faster than typical and 334 s (13%) slower than free-flow. |
| Alternatives | **[V]** Two returned, 2933 s and 3502 s (60 s and 629 s slower than the fastest). |
| Departure +30 and +60 min | **[V]** 2883 s and 2890 s. At that moment the estimate barely moved (within 20 s of now). Whether it changes at the start of the peak is **[?]**. |
| HERE Traffic corridor | **[V]** The corridor query worked and returned 3 incidents. |
| NDW correlation | **[V]** 9 same-direction and 8 opposite-direction carriageway management candidates, 1 same-direction vehicle obstruction and 1 opposite-direction accident. Nearly half of the matches are on the other carriageway, so direction filtering is required. |
| Cache headers | **[V]** The responses reported no `Cache-Control` or `Expires` header. That does not grant a caching right; see below. |
| Transaction counting and allowance | **[?]** Not verified. HERE documents delayed usage reporting, and the exact subscription allowance is unknown. |
| Road numbers and directions in spans, `via` corridor versus the preferred route | Not reported in the shareable summary **[?]**. |

## Combined command, live (Task 028D)

The maintainer ran the combined command once (2026-12-17): three HERE requests
and one NDW download succeeded. Now 49 minutes, typical 48, alternatives 50 and
60 minutes, no meaningful benefit from leaving later, one same-direction
obstruction, and the advisor said *leave now* **[V]**. Transaction counting and
the allowance remain **[?]**.

## Outcome

Task 028C implemented the smallest useful step from this discovery: a
read-only, on-demand [commute estimate](../commute.md) with one request for the
fastest route (and two alternatives), one for the preferred route through
`via` waypoints, and one per later departure, with NDW events on the route
shown as candidates. The HERE Traffic corridor query is not part of it: in the
smoke test it found three incidents, and whether they add anything NDW lacks
is not established. Nothing from HERE is stored until the caching terms are
verified.
