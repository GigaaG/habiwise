# Geographic weather station discovery

Discover official and community weather stations near the configured Home
Profile and select a network for inspection. Station measurements describe
conditions at each station. Forecast-derived conditions for the home are
available through the [weather forecast CLI](open-meteo.md).

## Run on demand

Configure [manual coordinates or a cached address resolution](../configuration.md#home-profile).
Discovery reads the local configuration and cache. It never requests an
address lookup. Set up [KNMI EDR credentials](knmi-edr.md) to use the official
catalogue. WOW works without credentials.

```sh
uv run --locked python -m habiwise.weather_stations_cli household.local.toml
uv run --locked python -m habiwise.weather_stations_cli household.local.toml --provider wow
```

A combined invocation requests the KNMI EDR catalogue at most once and the
WOW snapshot at most once. It uses the observations bundled with WOW and
makes zero KNMI station measurement requests. Filtering takes place locally
without transmitting home coordinates, addresses or station preferences.
The compact output shows selected stations, provider-scoped IDs,
classification, distance, sector, measurement counts and selection reasons.
Use `--verbose` for per-variable statuses, UTC timestamps and exclusion
diagnostics. Home and station coordinates stay internal.

If one provider fails, the CLI reports partial availability and continues
with the other provider. Exit status is 1 if every requested provider fails
and 2 for invalid configuration or options. A responding provider can still
return an empty catalogue or a snapshot with no local stations.

## Configure the selection

| Option | Default | Effect |
| --- | --- | --- |
| `--provider` | `both` | Use `knmi`, `wow` or both |
| `--verbose` | Off | Show per-variable details and exclusion diagnostics |
| `--radius-km` | 15 | Initial radius in kilometres |
| `--max-radius-km` | 50 | Maximum automatic search radius in kilometres |
| `--min-stations` | 6 | Desired minimum number of automatic selections |
| `--max-stations` | 12 | Maximum number of automatic selections |
| `--max-age-minutes` | 30 | Inclusive cutoff for recent numeric observations |
| `--include PROVIDER:STATION_ID` | None | Add an exact provider-scoped identity |
| `--exclude PROVIDER:STATION_ID` | None | Remove an exact provider-scoped identity |

These defaults are initial product settings. To use a fixed radius, pass the
same value for both radius options. Repeat the preference flags for multiple
IDs. The namespaces are case-sensitive (`KNMI` and `WOW`). When both flags
name the same ID, exclusion takes precedence. An ID absent from the returned
catalogues is reported and skipped. A manual addition can extend beyond the
effective radius or carry unknown, missing or stale measurements. Its
reported availability stays the same. Manual stations are additional to the
automatic minimum and limit and count toward the displayed sector coverage.

## How automatic selection works

1. Keep provider-scoped identities distinct. When the retrieved KNMI EDR
   catalogue contains official stations, only KNMI EDR official stations are
   eligible for automatic selection among the official class. This applies
   even if the KNMI stations lie outside the search radius. When KNMI EDR
   is unavailable, omitted or has no official entries, WOW official stations
   are eligible. WOW community stations remain eligible either way. Manual
   inclusion can override the official-catalogue preference.
2. Start the local core with the nearest eligible stations inside the
   initial radius, up to the automatic limit. Break distance ties by
   provider and station ID.
3. Reserve a place for the nearest eligible official station within the
   maximum radius. It can be inside or outside the local core. If needed,
   reserve its place by dropping the farthest station from the truncated
   core. A manual selection satisfies this step if it meets the official
   provider policy and is within the maximum radius.
4. If eligible local stations exceed the available automatic slots after the
   official reservation, consider local candidates in sectors missing from
   the automatic and manual selections. For each gap, replace the farthest
   redundant automatic pick if possible. Keep the closest automatic pick,
   the official reference and at least one station in each already
   represented sector. A pick with an undefined bearing contributes no sector
   coverage and can be redundant. Replacements are labeled
   `geographic coverage` and the adjusted automatic list is ordered by
   distance, provider and station ID.
5. If automatic slots remain, add one candidate for each still-uncovered
   compass sector, up to the automatic limit and maximum radius.
6. If the automatic selection is below the desired minimum, add further
   eligible candidates in the same order. Stop when the goals are met or
   the limits or available candidates prevent further additions.

For coverage and minimum-fill choices, prefer recent or unknown availability
over known availability without a recent numeric value. Within those groups,
prefer shorter distance. Break remaining ties by recent availability,
provider and station ID.

The effective radius is the initial radius or the distance to the farthest
automatic selection, whichever is greater. Candidates can be considered up
to the configured maximum. Manual selections outside the effective radius
are labeled separately and do not increase it. The CLI reports both the
sectors represented by selected stations and the sectors represented by a
station with at least one recent numeric observation. The latter can vary
by measurement variable. Both views include manual selections and report
any remaining gaps.

The calculation uses the Haversine formula on a sphere with a mean Earth
radius of 6,371.0088 km. Initial bearings use true north and fall into eight
45° sectors centered on the compass directions. Boundaries belong to the
clockwise sector. Longitude differences wrap at the antimeridian. Coincident
and antipodal points have no unique bearing. At an exact home pole, the
true-north reference depends on the meridian, so the bearing stays undefined.
Undefined bearings contribute no sector coverage. These are surface
approximations on a sphere. WGS84 is ellipsoidal, so the distance and bearing
can differ from geodetic results, including near a radius or sector boundary.
Elevation and terrain are omitted.

### Dense-network comparison

The [fictional regression networks](../../tests/test_weather_stations.py)
were run at the Task 020 base (`817f73d`) and with the local replacement
policy. Distances are in kilometres. Arrows mark changes between the two runs.

| Network | Automatic / total | Geographic sectors | Sectors with recent values | Official | Automatic min / median / max | Max selected | Effective radius |
| --- | ---: | --- | --- | --- | --- | ---: | ---: |
| Clustered, official outside 15 km | 12 / 12 | N, NW → N, E, S, W, NW | N → N, S | Included | 0.556 / 3.614 / 26.733 | 26.733 | 26.733 |
| Clustered with manual additions and exclusion | 12 / 14 | N, E, S, NW | N | Included | 0.556 / 3.614 / 26.733 | 66.717 | 26.733 |
| Balanced dense | 12 / 12 | All eight | None | Unavailable | 1.668 / 1.887 / 5.560 | 5.560 | 15.000 |
| Sparse, configured minimum of two | 2 / 2 | N | None | Unavailable | 11.120 / 15.567 / 20.015 | 20.015 | 20.015 |
| Equal distances, configured cap of two | 2 / 2 | N | None | Unavailable | 3.336 / 3.336 / 3.336 | 3.336 | 15.000 |

In the clustered case, three northern picks at 5.004, 5.560 and 6.116 km
gave way to eastern, southern and western picks at 8.896, 10.008 and
11.120 km. The eastern pick had unknown availability and won an
equal-distance tie by station ID. The southern pick had a recent value.
The western pick had a stale value and contributed geographic coverage.
A recent northeast pick outside 15 km stayed out of the full network.
Selection and decision ordering were identical under input reversal for
each policy and network.

The rule trades some proximity for local directional coverage when a
redundant slot is available. The initial radius bounds that tradeoff and
the official reservation can still extend the effective radius. Recent
measurement coverage depends on the selected stations and can differ from
the geographic result. Directional diversity alone supplies no evidence
about forecast accuracy or station reliability.

## Measurement availability and freshness

Station capabilities describe reported metadata. The CLI separately reports
each variable's latest observation status and the timestamp of any earlier
recent numeric record in verbose mode. The compact recent count includes
those earlier records, so a variable can count as both recent and currently
missing. Zero counts as numeric. Missing records, explicitly
invalid values and future timestamps cannot qualify as recent. A catalogue
entry with no retrieved observations has unknown current availability. An
explicit null in an observation represents a missing value. Freshness
applies separately to each variable.

KNMI observations, when supplied to the discovery API, can be timestamped
at the end of a measurement interval. The WOW snapshot reports the start of
its five-minute bucket, which discovery uses as a conservative age reference.
A WOW bucket can already contain values before its end. Its end does not
establish the time of the latest native sensor reading. Retrieval time is
separate from the source timestamp. The CLI supplies the UTC reference time
after fetching the requested sources.

This selection policy is an initial product heuristic. Classification,
freshness and sector coverage do not establish meteorological accuracy or
representativeness. Selection applies no learned quality scores or physical
station matching. See the [KNMI EDR guide](knmi-edr.md) and [WOW guide](wow.md)
for the provider validation and access conditions.

## Maintainer live validation

On 2026-12-14, the maintainer ran 340 tests on Windows in 1.91 seconds and
successfully ran combined KNMI EDR and WOW discovery with the refined
selection policy. The run selected nine stations, represented eight of eight
geographic sectors, and confirmed recent measurements in five of eight
sectors. This live result is for the pre-hardening baseline (`1865170`). The
subsequent QA corrections were validated with offline tests and fictional
station records.
