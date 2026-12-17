# KNMI weather observations

Read actual station measurements on demand through the KNMI Environmental
Data Retrieval (EDR) API. The adapter uses the
`10-minute-in-situ-meteorological-observations` collection. Each command makes
one HTTPS request. Listing stations and querying measurements are separate
operations, and both work without a Home Profile. The measurement request
sends the selected station ID, parameter IDs and UTC window.

For nearby station selection, the [geographic discovery CLI](weather-stations.md)
uses the EDR catalogue with the local Home Profile. Its KNMI entries show
catalogue metadata and unknown current measurement availability. Use the
station inspection command below to request a measurement series.
Use the [observation archive](../observation-archive.md) to save a bounded
recent series and its selected station catalogue metadata locally, or to
explicitly import historical measurements for selected stations.

## Configuration and CLI

Set `HABIWISE_KNMI_EDR_API_KEY` in the local environment used to launch
Habiwise, or in the optional [credential file](../configuration.md#local-credentials)
(an environment variable that is already set wins). Use an EDR API key from the KNMI Data Platform. The HTTPS request
uses the key directly in the Authorization header. Keep the key out of TOML
files and shell transcripts. Habiwise rejects a station option that contains a
configured KNMI key and redacts both keys in output, but it cannot hide a key
typed on a command line from the operating system or shell history. [KNMI EDR API](https://developer.dataplatform.knmi.nl/edr-api)
· [KNMI fair use](https://developer.dataplatform.knmi.nl/fair-use)

Commands that write acquisitions (`process-knmi --execute`, `refresh-knmi
--execute`, the imports and `collect-knmi --execute`) need a trusted clock, or an
operator attestation with `--trust-clock` for the invocation, and stop with exit
status 3 otherwise. Each provider request is preceded by a durable reservation
that checks the clock again, and a response that arrives after the clock stopped
being trustworthy is not stored. See [Time integrity](../time-integrity.md).

```sh
uv run --locked python -m habiwise.weather_observations_cli --list-stations
uv run --locked python -m habiwise.weather_observations_cli --station <location-id> --hours 2
uv run --locked python -m habiwise.weather_observations_cli --station <location-id> --parameters ta,ff
```

Replace `<location-id>` with the exact ID returned by the catalogue.
The default window is the last two hours. The CLI accepts whole hours from
1 through 24 and defaults to `ta,dd,ff,gff`. The catalogue shows each
station's provider ID, name, classification and available elevation.
Public WGS84 station coordinates are kept in the adapter's results for
Python callers. A station-specific `parameter-name` list, when
reported, supplies any supported quantities it identifies unambiguously.
Country, region and station-specific reporting cadence remain unknown.
The ten-minute collection cadence describes the reporting grid.

Measurement output includes the selected station ID, UTC retrieval and valid
times, units, aggregation, known duration, quality and recognized companion
flags. Free-text fields are redacted for reflections of the configured key
and escaped for terminal display. Printable Unicode is preserved when the
output encoding supports it. Other characters are displayed as escapes.
A row is printed for each returned value, including explicit nulls. The CLI lists
requested parameters omitted by KNMI separately. A request can return no
values for a station and window. The CLI labels the latest populated
measurement stale when its age exceeds 30 minutes at retrieval. Older
values within the window keep their timestamps. The adapter requires each
validity timestamp to be within the inclusive query bounds and at or before
retrieval. A preceding measurement interval can start before the query
window. Timestamps must use `Z` or a signed `HH:MM` offset
with hours from 00 to 23 and minutes from 00 to 59 before UTC normalization.

The CLI exits with status 2 for invalid arguments or local configuration
and 1 for provider errors. It uses a ten-second socket timeout and a
2 MiB response limit. Redirects fail, and the CLI issues no retries.
For rate limits it displays a usable `Retry-After` delay or UTC date
when supplied. [KNMI OpenAPI](https://api.dataplatform.knmi.nl/edr/v1/openapi.json)

## Parameters and semantics

The adapter checks each returned parameter's observed quantity and unit.
Additional selectable IDs are conditional on what the station returns
and whether the response metadata confirms the mapping.

| CLI parameter ID | Quantity | Canonical unit | Windows live result |
| --- | --- | --- | --- |
| `ta` | Air temperature | °C | Preceding one-minute mean |
| `dd` | Wind direction | ° | Preceding ten-minute mean |
| `ff` | Wind speed | km/h | Preceding ten-minute mean |
| `gff` | Wind gust speed | km/h | Preceding ten-minute maximum |
| `rh` | Relative humidity | % | Preceding one-minute mean |
| `td` | Dew point | °C | Preceding one-minute mean |
| `p0`, `pp` | Surface or mean sea-level pressure, classified by the reported observed property | hPa | Omitted at Berkhout and unverified live |
| `rg` | Precipitation intensity | mm/h | Preceding ten-minute mean |
| `R1H` | Precipitation amount | mm | Preceding one-hour sum |
| `qg` | Global horizontal irradiance | W/m² | Preceding ten-minute mean |

Wind in m/s is multiplied by 3.6. The adapter takes aggregation and
duration from `measurementType`. A negative duration identifies the interval
ending at the reported valid time. The collection's ten-minute reporting
cadence is independent of these per-parameter measurement intervals.
When timing metadata is unavailable the corresponding fields remain
unknown. Precipitation rates and rolling sums retain their individual
units and meanings. Irradiance accepts power per area. Cumulative
precipitation, radiation energy and energy-to-power conversion are
outside the supported mappings.

Null measurements carry missing quality, and numeric measurements carry
unknown quality. The available KNMI sample contains no quality flags.
An explicitly grouped CoverageJSON `_q` companion declared as a quality
flag can retain its original aligned values, with no KNMI code-to-quality
mapping established. Official status is station classification.
[CoverageJSON standard](https://docs.ogc.org/cs/21-069r2/21-069r2.html)
· [ECA&D example of grouped quality flags](https://github.com/ECA-D/ecad_demo_ogc_edr_api/blob/e427e66526fcaa16b216c897c1768d9a4a296c1c/1_nonblended_api_discovery.ipynb)

## Sources and validation

The current KNMI CoverageJSON structure and the four default parameter
definitions were checked against a public capture. Independent trimmed KNMI
captures corroborate location IDs, ranges and omitted station parameters.
The GeoJSON parser follows the EDR locations contract and a published
reconstruction of KNMI station catalogue records. Automated tests use
fictional records and a fake key. [KNMI CoverageJSON capture](https://github.com/boodschapjesalert/KiteSurf/blob/414c9df9ff19b491a8a2b9a80afd8870d6954bdd/test/fixtures/knmi-waarnemingen-hoekvanholland.json)
· [Captured range structure](https://github.com/earthobservations/wetterdienst/blob/0647289dd22ed617e6e8eeff51b4eb770b6d454a/tests/provider/knmi/observation/edr_stub.py)
· [Station catalogue evidence](https://github.com/earthobservations/wetterdienst/blob/0647289dd22ed617e6e8eeff51b4eb770b6d454a/tests/provider/knmi/observation/catalogue.py)
· [OGC API – EDR](https://docs.ogc.org/is/19-086r9/19-086r9.html)

On 2026-12-14 the maintainer used an authenticated EDR key on Windows.
The catalogue returned IDs, names, WGS84 coordinates and elevation
metadata for Berkhout, De Kooy Airport, Wijdenes, Wijk aan Zee and
Stavoren. Berkhout (`0-20000-0-06249`) returned 48 observations for the
four default parameters and 108 for nine of eleven requested parameters,
across twelve consecutive ten-minute reporting timestamps. All returned
measurements had numeric values and unknown source quality. The wind
speed and gust values were normalized to km/h. The maintainer integrated
`rg` over two non-overlapping hours and found agreement with the
corresponding `R1H` amounts of 0.589 mm and 0.149 mm.

The Windows run verifies that the observed catalogue records and the
nine measurement mappings worked for that request. Sensor accuracy,
catalogue completeness and KNMI quality codes remain unverified.
[KNMI dataset](https://dataplatform.knmi.nl/dataset/10-minute-in-situ-meteorological-observations-1-0)
· [KNMI dataset variable reference](https://dataplatform.knmi.nl/dataset/docs/10-minute-in-situ-meteorological-observations-1-0)

## Refresh selected observations

The archive CLI previews, runs and reports one KNMI refresh cycle. Initialize
a fresh private archive and use exact station IDs from the existing catalogue
or station discovery. Each invocation accepts up to four selected stations
and a nonempty selection from `ta,dd,ff,gff`. Repeat `--station` to select
more than one. The cycle reuses usable local observations from this KNMI
collection, including those from manual or historical ingestion. Each
eligible station request asks for the previous hour of data in one EDR
location query. The query contains the selected station ID, parameters and
UTC window. Catalogue lookups and home coordinates are unnecessary.

The refresh uses a ten-minute reporting grid, a 15-minute freshness target,
a 30-minute stale threshold and at most three requests per cycle with one
attempt per station. It spaces attempts for one station by ten minutes and
requests for this source by ten seconds. The least recently attempted
eligible station goes first, and a station still waiting for its time gate is
deferred to another cycle. Freshness allows five minutes for publication,
because KNMI describes a delay of a few minutes and possible longer station
delays. Failures back off from ten minutes to one hour or a later valid
`Retry-After`. The cycle never sleeps or retries a failed request. The [configuration reference](../weather-data-collection.md#configuration-reference)
lists every default with its rationale.

KNMI documents a registered EDR limit of 200 requests per second and an hourly
quota of 1,000 per key. Its fair-use policy calls for polling no more often
than the data is updated and for exponential backoff on HTTP 429 and 5xx.
Habiwise uses the station reporting grid for minimum station spacing and
allows additional time for publication when assessing freshness.
[KNMI EDR API](https://developer.dataplatform.knmi.nl/edr-api)
· [KNMI fair use](https://developer.dataplatform.knmi.nl/fair-use)
· [KNMI dataset](https://dataplatform.knmi.nl/dataset/10-minute-in-situ-meteorological-observations-1-0)

**Fresh** means every selected parameter has a usable reading within 15 minutes.
**Delayed** means some usable data exists, the oldest latest usable reading is
within 30 minutes, and freshness or completeness falls short. **Stale** means
at least one of the latest usable readings is more than 30 minutes old.
**Unavailable** means the archive has zero usable readings for the selection.
Status shows each parameter's validity and archive availability. Zero is
usable. Null, suspect and invalid readings cannot establish freshness.
Observations acquired just now can still be stale.

Source health and the last result for the exact station and parameter selection
are reported separately. An accepted empty response establishes provider
health and records the response time. It contributes zero measurements. An
accepted response with explicit null readings can store those readings
without establishing usable coverage. Provider failures preserve earlier
observations. A failed archive transaction can record an accepted provider
response alongside an archive error, with zero observations from the failed
transaction committed. The request gate shows the earliest time allowed by
spacing, reservations and backoff. Fresh observations can still suppress a
request after the gate opens. Without a local EDR key, refresh is disabled and
status still shows archived readings.

The source identity includes the EDR endpoint generation, collection and
dataset version. The station scope uses the exact ID and sorted parameter
IDs. This slice uses a fixed freshness target and lookback. Equivalent
callers share the same scope, and overlapping scopes can reuse suitable
readings. SQLite timestamps the reservation after acquiring the write lock
and before provider I/O, so separate processes opening the same archive
coordinate during an active attempt.
An unresolved attempt stays reserved for two minutes and then appears
interrupted. Normal request spacing still applies. A process that outlives
its reservation may overlap a later request. After a later claim takes over,
the earlier process cannot publish its result. The archive stores timestamps,
scope IDs and structured outcomes. The key stays in the local environment.

Rate limits, timeouts, network errors, server failures, credential and access
failures, and failed HTTP requests with a valid `Retry-After` defer this source
across stations in the archive. Other HTTP and invalid response failures
back off for the selected scope. The same-station spacing still applies
across parameter selections. `refresh-knmi`, `process-knmi` and `import-knmi`
on the same archive share the source gate. Manual
`ingest-knmi`, other archives and other applications can share the same key
without sharing it. The gate therefore coordinates this archive and cannot
account for total key usage.
[Shared request coordination](../weather-data-collection.md#shared-request-coordination)

Event-driven collection fetches the windows announced by KNMI file events and
revisits corrected windows. See [weather data collection](../weather-data-collection.md).
Gap recovery after missed events is described in
[gap recovery](../weather-data-recovery.md). Forecast run-aware
refresh is tracked by [#58](https://github.com/GigaaG/habiwise/issues/58)
and recurring WOW access by [#51](https://github.com/GigaaG/habiwise/issues/51).
The current workflow runs on a local Windows or Linux machine with no
household hardware or background service.

### Windows maintainer validation

For Task 022, the maintainer ran native Windows validation at
`eb44669e8c91af23e23ea44938d4847665f2e62b`. The automated suite passed
489 tests in 6.82 seconds. The live Berkhout `ta,ff` workflow used
0 / 1 / 0 / 0 provider requests for preview, execution, immediate repeat
and status. The archive contained 12 observations and 12 receipts, reported
freshness `fresh` and provider health `ok`, and preserved refresh state
across separate CLI processes. Schema 1 and SQLite integrity checks passed.

Run from the repository root in PowerShell with the existing
`HABIWISE_KNMI_EDR_API_KEY` available privately in the environment. Use one
exact KNMI station ID with verified recent temperature and wind data, such
as the station already used for EDR validation. Each command launches a new
process. The first run should report zero provider requests in preview, one
on the first execution, and zero on the immediate repeat and status check.

```powershell
$db = Join-Path $env:LOCALAPPDATA ("Habiwise\refresh-validation-{0}.sqlite3" -f [guid]::NewGuid())
$station = Read-Host "Exact KNMI EDR location ID"
$archive = @("--database", $db)
$selection = @("--station", $station, "--parameters", "ta,ff")
uv run --locked python -m habiwise.observation_archive_cli @archive init
uv run --locked python -m habiwise.observation_archive_cli @archive refresh-knmi @selection
uv run --locked python -m habiwise.observation_archive_cli @archive refresh-knmi @selection --execute
uv run --locked python -m habiwise.observation_archive_cli @archive refresh-knmi @selection --execute
uv run --locked python -m habiwise.observation_archive_cli @archive refresh-status @selection
uv run --locked python -m habiwise.observation_archive_cli @archive stats --lightweight
$start = [DateTime]::UtcNow.AddHours(-1).ToString("o")
$end = [DateTime]::UtcNow.AddMinutes(1).ToString("o")
uv run --locked python -m habiwise.observation_archive_cli @archive query --provider KNMI --station "$station" --start "$start" --end "$end" --limit 8
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).absolute().as_uri() + "?mode=ro", uri=True)) as db:
    assert db.execute("PRAGMA user_version").fetchone() == (1,)
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
print("Schema 1, SQLite integrity and foreign keys verified.")
'@ | uv run --locked python - "$db"
```

Check that the query shows the selected station and normalized observations
with their UTC validity and retrieval times. Compare those times with the
per-parameter status. The immediate repeat should report `fresh` when both
parameters are current or defer when observations are delayed, partial or
absent. Check the persisted last attempt, accepted response and last result
in the new status process. If the first attempt reports an empty response
or a failure, retain the archive and inspect the reported state before
considering another live attempt. Rate-limit and failure scenarios are
covered by offline tests.

### Linux workflow

Run in a POSIX shell from the checkout with the same private key setup.
Supply one known KNMI location ID when prompted.

```sh
db="$(mktemp -d)/observations.sqlite3"
printf 'Exact KNMI EDR location ID: '
read -r station
uv run --locked python -m habiwise.observation_archive_cli --database "$db" init
uv run --locked python -m habiwise.observation_archive_cli --database "$db" refresh-knmi --station "$station" --parameters 'ta,ff'
uv run --locked python -m habiwise.observation_archive_cli --database "$db" refresh-knmi --station "$station" --parameters 'ta,ff' --execute
uv run --locked python -m habiwise.observation_archive_cli --database "$db" refresh-knmi --station "$station" --parameters 'ta,ff' --execute
uv run --locked python -m habiwise.observation_archive_cli --database "$db" refresh-status --station "$station" --parameters 'ta,ff'
uv run --locked python -m habiwise.observation_archive_cli --database "$db" stats --lightweight
```

## Historical EDR imports

The archive imports the KNMI ten-minute in-situ dataset v1.0 using explicit
station and parameter queries. The archive begins on 2012-01-01. The
Caribbean Netherlands series starts on 2024-02-02. Historical station and
parameter availability varies. The dataset preserves the near-real-time
product, which is incomplete and has no manual validation. Validity is the
UTC interval end, and the per-variable measurement type supplies its own
aggregation and duration when available. The importer keeps the existing
unit and flag mappings and leaves historical station metadata unknown.
[KNMI technical documentation](https://dataplatform.knmi.nl/dataset/docs/10-minute-in-situ-meteorological-observations-1-0)

KNMI documents closed historical intervals for EDR location queries. Habiwise
uses one station and up to 12 hours per request. It sends adjacent chunks as
disjoint sets of ten-minute ticks and uses a single timestamp for one tick.
Selective EDR queries avoid downloading nationwide NetCDF files. The registered
EDR quota is 1,000 requests per hour and the documented rate limit is 200 per
second. Habiwise sends serial requests through the archive's shared KNMI
request gate, at least ten seconds apart, together with refresh and event
processing. The maintainer validated a historical request on native Windows
at `a85d1f2`, when requests were paced four seconds apart within one run.
[KNMI EDR API](https://developer.dataplatform.knmi.nl/edr-api)
· [Historical import and Windows validation evidence](../observation-archive.md#windows-historical-knmi-validation)

The collection is licensed under CC BY 4.0. Credit KNMI, link the dataset and
license, and identify any changes when sharing the normalized data. The
publication date in the catalogue dates the dataset entry. Individual EDR
responses do not establish when the returned historical readings were first
published, so the import publication timestamp remains unknown.
[KNMI dataset](https://dataplatform.knmi.nl/dataset/10-minute-in-situ-meteorological-observations-1-0)
· [KNMI fair use and attribution](https://developer.dataplatform.knmi.nl/fair-use)

## HTTP 404 and catalogue pages

The OGC EDR standard describes HTTP 404 as a missing resource and permits
paging for implementations and formats that support it. The CLI reports a
404 as a provider error and renders a successful empty coverage response
as an empty measurement result. For catalogue responses, an explicit
`next` link or a `numberMatched` greater than the returned station count
produces a partial-catalogue error. Catalogue discovery uses one request
and never follows provider-supplied links.
[OGC EDR status and paging specification](https://github.com/opengeospatial/ogcapi-environmental-data-retrieval/blob/3e0a0016c53816008c56eed7b0ceacfdcba48ac5/core/standard/sections/clause_9_general.adoc)

KNMI's exact 404 cases and catalogue pagination behavior remain unverified.
Historical imports leave a 404 pending for investigation or retry. A successful
empty CoverageJSON collection is recorded as processed.
[KNMI OpenAPI](https://api.dataplatform.knmi.nl/edr/v1/openapi.json)
