# WOW station observations

Habiwise can retrieve a recent bundled snapshot from Weather Observations
Website (WOW), the Dutch and Belgian weather-station network. Source
attribution is WOW-NL / WOW-BE, operated by KNMI and KMI/IRM, and the
stations that contribute the observations. No Home Profile or credentials
are required for this command.

## Run on demand

From the repository root with Python 3.12 and uv, run:

```sh
uv sync --locked
uv run --locked python -m habiwise.wow_cli
```

The summary includes the retrieval time in UTC, station counts by
classification, normalized observation counts, variable coverage, missing
and skipped data counts, and the time range of available measurements.
Coverage counts stations with numeric values out of stations retained from
the snapshot. To inspect an exact WOW site ID you already know, use:

```sh
uv run --locked python -m habiwise.wow_cli --station "<WOW_SITE_ID>"
```

Each CLI invocation makes one bundled request. Station inspection selects
from that response locally. Output contains fixed labels, normalized numbers
and timestamps. Provider station labels, IDs, coordinates, raw payloads and
exception bodies stay out of terminal output. Station names and coordinates
remain available in the returned domain records for local processing.

## Endpoint and evidence

The adapter uses the fixed endpoint
`GET https://wow.meteo.be/api/v2/observation` with no query parameters.
The maintainer observed a GeoJSON response from this route in the WOW map.
The source inspection used [KMI-IRM/wowbe at
`15b43d8167fc50689d5cd9d04c48634508cbd297`][upstream].

- [API version routing][routing], [v2 routes][v2], the [v2 observation
  controller][observation] and [MapLibre presentation][map] connect the
  browser map to the bundled GeoJSON route. The source selects the newest
  five-minute aggregate per station in the preceding 30 minutes when
  called without parameters. The deployment can evolve independently of this
  source revision.
- The [v1 routes][v1] and [v1 observation controller][observation-v1] show
  the legacy shape and its ten-minute lookback. The adapter targets v2.
- The [station model][site], [station resource][site-resource],
  [observation resource][observation-resource] and [geometry helper][geometry]
  establish the station fields and longitude, latitude, altitude order.
  The bundled controller constructs its own subset of these fields.
- The [aggregate model][aggregate-model], [five-minute aggregation job][aggregate],
  [upload measurement definitions][upload], [ingest controller][ingest] and
  [pressure helper][pressure] establish the bucket timestamps, units and
  pressure reduction. The browser presentation corroborates °C, km/h,
  degrees, percent and hPa. The geometry altitude is in metres.

The response and measurement mappings below were verified against the pinned
upstream implementation. The maintainer also validated a live snapshot on
Windows. The recurring live-access conditions and download limits remain
unconfirmed ([issue #51](https://github.com/GigaaG/habiwise/issues/51)). The
[upstream README][upstream-readme] documents an upload limit of 20 requests
per minute per site for send endpoints.

## Published historical data

RMI publishes monthly raw observations from the WOW-BE and WOW-NL community
from May 2025 onward, as received and without quality control. Habiwise imports
selected observations from a local monthly gzip file. The publisher README
defines UTF-8 CSV with a header, quoted fields and UTC dates without offsets.
The importer reads columns by name and accepts additional columns. The file
name identifies the export month. A specific release DOI requires separate
evidence. The supplied May 2025 artifact has no verified version DOI.
[WOW-BE open data][be] · [WOW-NL open data][nl] · [Local import guide](../observation-archive.md#import-historical-wow-records)

Reyniers, M. *WOW-BE personal weather station network: raw data*. Royal
Meteorological Institute of Belgium. Zenodo. Licence CC BY 4.0. Cite the
concept DOI, add the version DOI when verified for the artifact, and identify
changes when sharing derived data. [Concept DOI][history] · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

Historical `site_id` is the UUID of the same upstream Site used in the live
GeoJSON. Each raw observation also has its own `id` UUID. `dateutc` is the
station-reported validity. `created_at` is receipt by WOW-BE and `updated_at`
is the last modification by WOW-BE. Late uploads retain all three times.
Habiwise acquisition and dataset publication are separate optional timestamps.
The importer preserves finite reported coordinates within WGS84 bounds and
reported altitude in metres on each source row. Missing or invalid location
fields stay unknown, and a later location does not change older records.
The raw file supplies no verified station name, reporting interval or sensor
metadata. [Upstream observation model][raw-observation] · [Live controller][observation]

| Source column | Archive variable | Conversion and aggregation |
| --- | --- | --- |
| `tempf`, `dewptf` | `temperature`, `dew_point` | (°F − 32) × 5/9 to °C. Aggregation unknown. |
| `humidity` | `relative_humidity` | Percent. Aggregation unknown. |
| `baromin`, `absbaromin` | `pressure_msl`, `surface_pressure` | inHg × 33.86389 to hPa. Aggregation unknown. |
| `windspeedmph` | `wind_speed` | mph × 1.609344 to km/h. Instantaneous. |
| `windgustmph` | `wind_gust` | mph × 1.609344 to km/h. Aggregation and duration unknown. |
| `winddir` | `wind_direction` | Degrees. Instantaneous. |
| `dailyrainin` | `cumulative_precipitation` | in × 25.4 to mm. Station-defined cumulative counter with uncertain reset time. |
| `solarradiation` | `solar_irradiance` | W/m². Generic irradiance with unknown aggregation. |

Empty values and numeric `-9999` become explicit missing measurements. Finite
values, including zero and unusual readings, keep unknown quality. The source
can have incorrect timestamps, coordinates, units and zeros. No cadence or
five-minute aggregation is assigned to raw rows. The importer leaves `rainin`
out because upload software disagrees on its meaning. Visibility has ambiguous
units. Soil moisture, soil temperature, gust direction and any other unmapped
columns are outside the current historical mapping.
[NIST pressure conversions](https://www.nist.gov/pml/owm/metric-si/unit-conversion/pressure-and-gas-flow-unit-conversions)

## Measurements and timestamps

The v2 controller applies the same mapping to official and community
stations. Its `timestamp` is the UTC start of the selected five-minute
bucket. The aggregation job floors submitted UTC timestamps to five-minute
boundaries and groups rows in the half-open interval from the bucket start
to five minutes later. Habiwise preserves each station's timestamp as
`valid_at` and stores retrieval time separately. A usable observation has a
bucket start at or before retrieval. The nominal bucket end can be later
than retrieval because the bounds describe how WOW groups submitted values.
A station's native sampling, averaging and reporting intervals are unknown.
The reported five- and
ten-minute cadences from browser inspection do not establish native
measurement intervals or distinct aggregation rules by station class.

| Key | Quantity | Source → canonical unit | Upstream aggregation and duration |
| --- | --- | --- | --- |
| `dt` | Air temperature | °C → °C | Arithmetic mean of readings in the five-minute bucket |
| `dpt` | Dew point | °C → °C | Arithmetic mean of readings in the five-minute bucket |
| `dws` | Wind speed | km/h → km/h | Arithmetic mean of readings in the five-minute bucket |
| `dwd` | Wind direction | ° → ° | Arithmetic mean of reported angles in the five-minute bucket. Treat results near the 0°/360° boundary with care. |
| `drr` | Precipitation intensity | mm/h → mm/h | Arithmetic mean of reported rates in the five-minute bucket. Native rate duration is unknown. |
| `dra` | Daily accumulated precipitation | mm → mm | Maximum reported daily counter sampled within the bucket. Counter start, reset and accumulation duration are unknown. |
| `dm` | Sea-level-adjusted pressure | hPa → hPa | Arithmetic mean in the five-minute bucket. WOW uses reported relative pressure or reduces absolute station pressure using temperature and altitude. |
| `dh` | Relative humidity | % → % | Arithmetic mean of readings in the five-minute bucket |
| `dsr` | Solar irradiance | W/m² → W/m² | Arithmetic mean in the five-minute bucket. Sensor orientation and radiation component are unspecified. |

WOW performs the upload-unit conversions before publishing these values,
including Fahrenheit to Celsius, mph to km/h, inches of rainfall to mm,
inches/hour to mm/h and inches of mercury to hPa. Habiwise keeps the
published metric values in their canonical units. It represents the daily
counter with cumulative aggregation and an unknown measurement interval.
It maps `dm` to the sea-level pressure quantity based on the verified
relative-pressure reduction. The bundle does not supply raw station pressure.
It maps `dsr` to generic solar irradiance. Global horizontal irradiance and
accumulated radiation energy require further source evidence.

Unsupported fields include raw station pressure, wind gusts, interval
rainfall totals and other measurement keys outside the table. The daily
counter and rain intensity remain separate. The bundle contains no quality
flags or reliable cross-provider identifier. Numeric values from either
station class have unknown quality. Community observations are not
independently validated by KNMI or KMI. WOW applies its own aggregation
filters before publication. Habiwise keeps structurally valid finite numbers,
including zero and suspect readings, without additional plausibility filters.

## Snapshot validation and failure isolation

- Invalid JSON, an unexpected collection envelope, or an explicit legacy
  CRS makes the request fail. An empty feature list is valid.
- A station record needs the `Feature` type, matching `id` and
  `properties.site_id` strings, a nonblank name and a valid WGS84 `Point`.
  Positions accept longitude and latitude with optional numeric altitude.
  Invalid feature records are counted and skipped.
- IDs remain opaque in the `WOW` namespace. Every feature with a repeated,
  structurally identified station ID is skipped, including those whose station
  metadata would otherwise be invalid. A boolean `isOfficial` gives official
  or community classification. Other values give unknown classification.
  WOW and KNMI EDR may carry the same physical station with different IDs.
  Station reconciliation is deferred, and the adapter does not fetch station
  owners' metadata.
- A station with a missing or invalid timezone-aware timestamp, a bucket start
  after retrieval or a non-object `primary` is kept with no measurements.
  Its measurement record is counted as unusable. Within a usable measurement
  record, omitted fields and JSON
  null produce missing observations. Non-numeric, nonfinite and unrepresentable
  values are skipped and counted as invalid. Extra keys in `primary` are
  counted as unsupported without recording their names or values.
- The result is immutable and in memory. An invalid station or measurement
  leaves the rest of the snapshot available.

## Responsible access and live status

The HTTPS request uses normal certificate verification, a 10-second socket
timeout and an 8 MiB body limit. Redirects fail, and the client makes a
single attempt. HTTP 429 is a provider error with safe `Retry-After` delay
seconds or a canonical UTC HTTP date when supplied. Habiwise sends no
household data, station selections or credentials to WOW.

The adapter is covered by offline tests with fictional station records. On
2026-12-14 the maintainer ran 303 automated tests on Windows in 2.72 seconds
and retrieved one live snapshot at 14:52:20 UTC. All 1,282 station features
were normalized, including 95 official and 1,187 community stations. The
11,538 normalized observations comprised 10,100 numeric values and 1,438
missing values. The reported measurement timestamps ranged from 14:25 to
14:50 UTC. The adapter reported zero invalid features, duplicate features,
invalid values, unsupported fields or unusable measurement records.

The live check verified retrieval and normalization. Sensor accuracy,
endpoint stability and permission for recurring access remain unverified.
[Geographic station discovery](weather-stations.md) uses the same on-demand
snapshot to select nearby stations locally. The [observation archive](../observation-archive.md)
can save explicitly selected records from one snapshot. Polling and upstream
historical retrieval remain deferred.

[upstream]: https://github.com/KMI-IRM/wowbe/tree/15b43d8167fc50689d5cd9d04c48634508cbd297
[upstream-readme]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/README.md#rate-limiting
[routing]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/routes/api.php
[v2]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/routes/api/v2.php
[v1]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/routes/api/v1.php
[observation]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Controllers/API/ObservationController.php
[raw-observation]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Models/Observation.php
[observation-v1]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Controllers/API/V1/ObservationController.php
[map]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/resources/js/components/MapLibre.vue
[site]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Models/Site.php
[site-resource]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Resources/SiteResource.php
[observation-resource]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Resources/ObservationResource.php
[geometry]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Helpers/SiteHelper.php
[aggregate]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Jobs/AggregateObservations5min.php
[aggregate-model]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Models/FiveMinutesAggregate.php
[upload]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Requests/API/SendRequest.php
[ingest]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Http/Controllers/API/SendController.php
[pressure]: https://github.com/KMI-IRM/wowbe/blob/15b43d8167fc50689d5cd9d04c48634508cbd297/app/Helpers/ObservationHelper.php
[nl]: https://wow.knmi.nl/over-wow-nl/
[be]: https://wow.meteo.be/
[history]: https://doi.org/10.5281/zenodo.23597544
