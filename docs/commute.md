# Commute intelligence (early, read-only)

Ask how long your drive takes now, how that compares with normal, and which
traffic events lie on your route. It is an explicit command you run: no
background service, scheduler, database or Morning Studio card yet.

```powershell
uv run python -m habiwise.commute_cli --commute commute.local.toml --later 30 60
uv run python -m habiwise.commute_cli --commute commute.local.toml --later 30 60 --live --fetch-ndw
```

Without `--live` it prints how many requests it would send and nothing else.
Windows setup of the key and the private commute file is in the
[HERE guide](integrations/here-routing.md#windows-powershell-instructions).

## What you get

- **Fastest route**: duration now, typical for this time of day, free-flow, the
  difference with each, length and road numbers, plus up to two alternatives.
- **Preferred route**: when `via` waypoints are in your commute file, a second
  request pins the route through them (`passThrough`), so your habit is shown
  next to the fastest route. Without waypoints it says so; it never guesses.
- **Later departures**: `--later 30 60` estimates leaving in 30 and 60 minutes
  along the preferred route (else the fastest).
- **Traffic events on the route** (`--fetch-ndw`, or `--ndw FILE` for a saved
  copy): NDW jams, accidents, obstructions, closures, lane restrictions, speed
  limits and roadworks that are within 40 m of the route, valid between
  departure and arrival, and travelling in your direction. Events on the opposite
  carriageway are counted but not listed. The summary calls them *candidates*:
  proximity does not prove an event causes a delay.

Every missing value is shown as `unavailable`, never as zero.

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

Offline tests with fictional responses cover the model, both adapters and the
command. The HERE request shape was verified live by the maintainer in Task
028B; the combined command has not been run live yet.
