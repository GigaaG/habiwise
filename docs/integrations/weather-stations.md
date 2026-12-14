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
Output shows station names and provider-scoped IDs with distance, compass
sector, measurement availability and UTC timestamps. Home and station
coordinates stay internal.

If one provider fails, the CLI reports partial availability and continues
with the other provider. Exit status is 1 if every requested provider fails
and 2 for invalid configuration or options. A responding provider can still
return an empty catalogue or a snapshot with no local stations.

## Configure the selection

| Option | Default | Effect |
| --- | --- | --- |
| `--provider` | `both` | Use `knmi`, `wow` or both |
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
2. Count eligible stations inside the initial radius, including catalogue
   entries with unknown measurement availability. Expand only enough to reach
   the desired automatic minimum, or up to the configured maximum if the
   minimum cannot be reached. Report the effective radius and any shortfall.
3. Group priority by measurement availability. Stations with recent numeric
   observations come first, followed by stations with unknown measurement
   availability, then stations with observations but no recent numeric
   values. Within each group, order by distance, then provider and station
   ID. First select a station for each still-uncovered compass sector, up to
   the automatic limit. Fill remaining places in the same priority order.
   Report the selection and exclusion reasons and the sectors that remain
   uncovered.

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

## Measurement availability and freshness

Station capabilities describe reported metadata. The CLI separately reports
each variable's latest observation status and the timestamp of any earlier
recent numeric record. Zero counts as numeric. Missing records, explicitly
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

Classification, freshness and sector coverage do not establish accuracy or
representativeness. Selection applies no learned quality scores or physical
station matching. See the [KNMI EDR guide](knmi-edr.md) and [WOW guide](wow.md)
for the provider validation and access conditions.
