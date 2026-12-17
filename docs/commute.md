# Commute intelligence (early, read-only)

Ask how long your drive takes now, how that compares with normal, and which
traffic events lie on your route. It is an explicit command you run: no
background service, scheduler, database or Morning Studio card yet.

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
- **No stored HERE data**: nothing from HERE is cached or written; the
  [terms are not verified](integrations/here-routing.md#cost-caching-and-fair-use).
  Transaction counting and your allowance are also unverified.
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

## Validation

Offline tests with fictional responses cover the model, both adapters, the
advisor (including the maintainer's verified 028B smoke-test numbers as an
offline example, which advise *leave now*) and the command. The HERE request shape was verified live by the maintainer in Task
028B; the combined command has not been run live yet.
