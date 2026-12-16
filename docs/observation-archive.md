# Local observation archive

The archive stores normalized weather station metadata and observations in a
local SQLite file. The Python interface accepts records from any provider.
The CLI supports recent ingestion from KNMI EDR and WOW, bounded KNMI refresh,
event-driven KNMI collection, resumable historical KNMI imports, local
historical WOW imports and offline inspection. It uses Python's
standard-library `sqlite3`.

## Initialize and inspect

Run from the repository root with Python 3.12 and the locked dependencies.
The default file is `observations.local.sqlite3` in the working directory.
Put `--database PATH` before the subcommand to choose a different local file.

```sh
uv run --locked python -m habiwise.observation_archive_cli init
uv run --locked python -m habiwise.observation_archive_cli stats
uv run --locked python -m habiwise.observation_archive_cli stats --lightweight
uv run --locked python -m habiwise.observation_archive_cli stations --limit 25 --offset 0
uv run --locked python -m habiwise.observation_archive_cli query --provider WOW --station fictional-site --start 2025-01-02T12:00:00Z --end 2025-01-02T13:00:00Z --variable temperature
uv run --locked python -m habiwise.observation_archive_cli query --provider WOW --station fictional-site --start 2025-01-02T12:00:00Z --end 2025-01-02T13:00:00Z --history --as-of 2025-01-02T13:05:00Z
```

All four operations work offline. `init` creates missing parent directories
and initializes or verifies the file. Other inspection commands open an
existing archive read-only. `stats` counts station identities, station metadata
versions and retrievals, logical observations, observation revisions and
observation retrievals. Use `stats --lightweight` for the same record counts
without calculating observation revision runs. Its output marks the revision
count as omitted. `stations` lists archived station identities and known current
metadata. `query` prints validity, value, unit, aggregation, interval details,
quality and the first and last availability times in the revision. For a
historical receipt it also shows source, acquisition and publication details.
Provider flags and station coordinates are available through the Python interface.

The CLI requires both validity bounds. Use ISO 8601 timestamps with `Z` or
a numeric UTC offset. The CLI validates the raw offset in `--start`, `--end`
and `--as-of` before UTC conversion, rejects malformed offsets like
`+00:60` and retains microsecond precision. An invalid timestamp diagnostic
names the affected option and omits the supplied value. The lower bound is
inclusive and the upper bound is exclusive. `--as-of` includes receipts available exactly at the
cutoff. Without `--history`, the result contains the latest revision of each matching
logical observation. With both options, it contains all matching revisions
through the cutoff and clips the final revision to the latest eligible receipt.
A query before the first availability has no row for that observation.

Station ordering is by provider and exact station ID. Observation ordering is
ascending by UTC validity, variable ID, aggregation ID, stored interval
representation, source UUID when present, and revision order. Both lists default to 100 rows per page
with a maximum of 1,000. Use `--offset` to skip rows and a fixed `--as-of`
when paging a historical search. For consistent pages, keep the archive free
of writes during the search, including backfills before the cutoff.

## Ingest on demand

The following IDs are fictional. Use the exact provider ID of each selected
station. The [KNMI EDR guide](integrations/knmi-edr.md) explains how to set
`HABIWISE_KNMI_EDR_API_KEY` locally and obtain location IDs. The
[station discovery guide](integrations/weather-stations.md) describes how
to find WOW site IDs. Ingestion itself needs no Home Profile.

```sh
uv run --locked python -m habiwise.observation_archive_cli --database observations.local.sqlite3 ingest-knmi --station fictional-location --hours 2 --parameters ta,ff
uv run --locked python -m habiwise.observation_archive_cli --database observations.local.sqlite3 ingest-wow --station fictional-site --station fictional-site-2
```

- **KNMI EDR** requests the catalogue once and one measurement series for the
  selected station. It saves only that catalogue entry and its normalized
  observations. An absent station stops the command after the catalogue
  request. The recent window defaults to 2 hours and accepts whole hours
  from 1 to 24. Parameter IDs default to `ta,dd,ff,gff`. The archive uses
  the station metadata and its retrieval time from the catalogue.
- **WOW** makes one bundled snapshot request. Only the exact IDs passed
  with repeatable `--station` options are written. If a selected ID is
  absent, the batch fails. The ID filtering takes place locally. WOW access
  remains manual and its conditions for recurring access are unconfirmed.
  [WOW integration guide](integrations/wow.md)

The CLI verifies or initializes the archive before a provider request. A
failed first ingestion can leave an empty initialized archive. Provider
requests finish before the write transaction starts. An ingestion failure
returns a diagnostic and no partial batch. Each explicit command runs once.

Recent ingestion requires UTC validity at or before retrieval. Historical
measurements can have any age at receipt. Measurement bounds retain their
[source semantics](architecture.md#weather-observations), including nominal
WOW buckets that can end after retrieval and counters with unspecified intervals.

## Refresh selected KNMI stations

Use the [KNMI refresh workflow](integrations/knmi-edr.md#refresh-selected-observations)
to preview or run one cycle. Refresh reads the current archived revisions at
the requested time, including observations acquired by other commands.
Per-parameter freshness uses measurement validity and the active revision at
the availability cutoff. Missing or invalid values stay in the archive and
do not establish freshness.

The current development schema v1 has two tables for source and scope
attempt state and a station/variable/validity index for freshness lookups.
Observations and their retrieval and import provenance stay in the existing
tables. Earlier v1 files are rejected and preserved. Initialize a separate
fresh path. The earlier checkout can still read its own layout.

## Collect KNMI observations from file events

`receive-knmi`, `process-knmi` and `event-status` store KNMI file events and
fetch the announced windows for selected stations. Schema v1 adds four tables
for the receiver session, event identities, acquisition work and their links.
Earlier v1 archives, including the Task 023B layout, are rejected
unchanged and need a fresh path. Gap recovery adds `recovery_scopes` and
`collection_state` tables and the snapshot acquisition kind `recovery`; see
[gap recovery](weather-data-recovery.md). Event work uses the chunk receipt format
with an acquisition kind and the reported tick axis. These snapshots never
satisfy a historical import resume checkpoint.
[Weather data collection](weather-data-collection.md) describes the workflow,
storage, retention and runbook.

## Import historical KNMI records

Run the same archive command on Windows or Linux. Use a fresh private database
path and replace the fictional station ID with an exact KNMI EDR location ID.
The bounds use UTC ten-minute ticks after normalizing any supplied offset.
`--start` is inclusive and `--end` is exclusive. Use repeatable `--station`
arguments for up to 16 distinct locations and select parameters explicitly.
See the [KNMI guide](integrations/knmi-edr.md) for available parameters,
collection coverage, known gaps and attribution.

```sh
uv run --locked python -m habiwise.observation_archive_cli --database observations-history.local.sqlite3 import-knmi --station fictional-location --parameters "ta,ff" --start 2022-07-19T06:00:00Z --end 2022-07-19T08:00:00Z
uv run --locked python -m habiwise.observation_archive_cli --database observations-history.local.sqlite3 import-knmi --station fictional-location --parameters "ta,ff" --start 2022-07-19T06:00:00Z --end 2022-07-19T08:00:00Z --execute
```

The first command previews the scope, total and pending requests offline, without
a key or creating a file. `--execute` opts into retrieval with the configured
EDR key. Each request covers one station, the selected parameters and up to
12 hours. Adjacent requests use distinct reporting ticks. The plan cap is
2,000 chunks. Each run attempts at most 25 requests by default. Use
`--max-requests` with a value from 1 to 100 to change that budget. The importer
sends requests serially through the archive's shared KNMI request gate, at least
ten seconds apart and also across processes, together with refresh and event
processing. It waits for that spacing within a run. When another request holds
the gate, or after a rate limit or backoff, it stops and reports when the next
request is allowed. Rerun the same command after that time. The API quota is
shared by all uses of the key. A failure stops the
run and reports any supplied `Retry-After` guidance. Each response has the same
10-second socket timeout and 2 MiB limit as recent retrieval.

The archive commits observations and their chunk record together. Successful
empty responses count as processed. Invalid, detectably truncated and explicitly
partial responses produce no completion record. A valid sparse response can
still have unreported ticks or omitted parameters. The importer reports these
separately from explicit missing values and never infers readings for gaps.
A provider can omit data without a partial response marker, so a processed
chunk confirms processing only.

Repeat the same command to resume after a failed request, interruption or budget
limit. Exact successful scopes are skipped, including empty chunks. Station
and parameter input order does not affect a chunk's identity. Changing bounds
or parameters can produce new request scopes. Use `--refresh --execute` to
retrieve the selected chunks again when you have a reason to check for changes.
All selected refresh requests must fit the budget. After an interrupted
refresh, narrow the next refresh to the remaining station and time scopes
shown by the progress output. A new provider snapshot records new receipts.
Replaying the same immutable artifact creates no duplicate receipts, including
for observations selected again by overlapping scopes.

## Import historical WOW records

Keep the publisher's monthly gzip file outside version control. The commands
work offline on Windows and Linux. Replace the fictional path and station UUID
in the example. The selected month must describe the artifact's UTC export
month. Use repeatable `--station` options for up to 64 stations and choose
variable IDs from the [WOW mapping](integrations/wow.md#published-historical-data).

```sh
uv run --locked python -m habiwise.observation_archive_cli inspect-wow --file local/sample.csv.gz
uv run --locked python -m habiwise.observation_archive_cli inspect-wow --file local/sample.csv.gz --sample-rows 500
uv run --locked python -m habiwise.observation_archive_cli --database observations-wow.local.sqlite3 import-wow --file local/sample.csv.gz --month 2025-05 --station 10000000-0000-4000-8000-000000000001 --variables "temperature,relative_humidity,cumulative_precipitation"
```

Header inspection and basic scope preview read only the header with ordinary
gzip buffering. `--sample-rows` checks up to 10,000 rows and lists the station
UUIDs found in that sample. A station can be present later in an unsorted file.
Append `--execute` to import. Provide `--version-doi`, `--acquired-at` or
`--published-at` only when verified for the artifact. The file name and its
filesystem modification time supply no version, publication or acquisition
evidence. The import summary reports expanded bytes, scanned and selected rows,
receipts, duplicates and explicitly missing selected values.

Execution makes a sequential SHA-256 pass over the compressed file. If the
same fingerprint and exact station, month and variable selection were already
processed, it skips decompression entirely. Otherwise it streams the CSV,
filters by station, normalizes selected variables, and writes batches of up to
512 source rows. SQLite stages receipt keys on disk inside one transaction.
After gzip integrity and the second SHA-256 check succeed, it records a local
import time and publishes receipts and completion together. An interruption,
invalid row or corrupt tail rolls back the entire pending selection. Restarting
an interrupted import reads the compressed file and decompresses from the
beginning. A changed selection may require another full scan, but overlapping
records from the same artifact do not create duplicate receipts.

Limits are 8 GiB compressed, 64 GiB expanded, 250 million rows, 256 columns,
256 KiB per CSV record and 8,192 characters per field. Large imports can hold
the SQLite writer lock for the duration of a scan. Allow space for archive
growth, SQLite's temporary receipt data and the rollback journal. The workflow
uses the local gzip directly and creates no uncompressed CSV copy.

## What the archive stores

The current pre-release schema is version 1. SQLite's `user_version`, the
application identifier and a structural check identify the expected layout.
Initialization creates the schema and writes both identifiers in one transaction.
An earlier development archive can also report version 1. Habiwise rejects
that earlier layout and leaves its file intact. Preserve the old archive and
run `init` with a different `--database` path. Inspection remains read-only.
See the [pre-release contract policy](../AGENTS.md#pre-release-contracts).

| Table | Contents and constraints |
| --- | --- |
| `stations` | Unique exact provider namespace and station ID pairs. |
| `station_metadata` | Distinct normalized snapshots per station, with coordinates, display name, classification, optional metadata and their origins. |
| `station_retrievals` | UTC receipt time and snapshot for each station. The station and receipt time are unique. |
| `observations` | Unique logical measurements, indexed by station and validity time, with variable, canonical unit, aggregation and explicit interval fields. |
| `observation_content` | Distinct normalized value, quality and ordered provider flag pairs. |
| `observation_retrievals` | Receipt availability and ordering per measurement, with content, optional station metadata receipt and optional historical chunk link. |
| `historical_imports` | Successful chunks, including empty ones, with source, dataset version, selected station, half-open time window, parameters, optional artifact SHA-256, optional acquisition and publication times, local import time and observation receipt count. |
| `historical_source_records` | WOW source UUIDs and row provenance by artifact fingerprint, including source validity, provider receipt and update times, and source-reported coordinates and altitude when valid. |

Foreign keys are enabled on each archive connection and enforce station
scope. Receipt indexes support chronological neighbors and historical
queries. Times are UTC with six fractional digits, and durations are exact
integer microseconds. Variables have fixed identifiers and enum fields use
their declared string values. Units come from the normalized variable.
SQLite columns and JSON fields preserve unknowns, nulls, numeric zero and
the provider flag scalar types. Unknown intervals and intervals with one
known boundary or duration remain distinct.

### Station metadata provenance

A station's most recent metadata receipt determines its current metadata.
Identical snapshots share one version, even if a station later returns to
earlier settings. Each distinct receipt is retained. An older receipt can
add a historical snapshot without replacing the current one. Two different
snapshots for one station at the same retrieval instant reject the batch.

On first recording a measurement retrieval, the archive associates the
latest station metadata receipt then stored at or before that retrieval time.
Metadata from the same batch is eligible. The link stays fixed if older
metadata arrives later or the same retrieval is retried. When the station
exists but all its archived metadata dates from after the measurement's
retrieval, the metadata context is unknown. A batch that references a station
with no station metadata in the archive or batch is rejected for recent ingestion. Historical
imports can register an identity without metadata. They pin only metadata
provided explicitly for that chunk when supported by source evidence. KNMI
historical imports leave metadata unknown because the current catalogue and
series coordinates cannot establish a historical metadata snapshot. WOW rows
carry their reported location in source-record provenance. The archive keeps
it separate from the live station catalogue and never promotes it to current
station metadata.

### Observation identity and revisions

A logical observation is scoped to the exact station identity and keyed by
variable, UTC validity instant, aggregation and the interval's explicit
start, end and duration. Any change to those semantics forms a separate
logical measurement. Interval precipitation amount, precipitation intensity
and a cumulative counter are distinct variables. Generic solar irradiance
and global horizontal irradiance also use distinct variable IDs.

Within a logical observation, the value, normalized quality and ordered
provider flags determine content. Scalar types are retained, including the
difference between an integer flag, a floating-point flag and a boolean
flag. A revision is a run of consecutive equal content in retrieval order.

WOW raw observations also carry the source UUID as part of their logical
identity. Different UUIDs at identical station, validity, variable and interval
remain independently queryable, even with conflicting values. They appear in
UUID order at the same validity without implying chronological precedence.
Reusing a source UUID with conflicting values or provenance inside one
immutable artifact rejects the import. Changed content for the same UUID and
logical measurement in a different artifact forms a revision. The source
UUID distinguishes raw records from live aggregates.
Repeated content extends a run. A sequence A → B → A produces three revisions.
A live receipt is identified by its logical observation and retrieval instant.
Replaying identical live content at that instant is idempotent. Conflicting
live content at that instant rejects the whole batch. Historical receipts are
identified by the logical observation and import chunk, with conflicts within
the same chunk rejected. They leave live receipts intact.

The archive orders receipts by UTC availability. Managed refresh, historical
import and event acquisition use a timestamp sampled within the publish
transaction. Direct ingestion of a live snapshot uses its recorded retrieval
time. At equal availability the live receipt comes
first, then historical receipts in committed chunk order. Revision boundaries
use only eligible receipts. Backfilling an actual earlier live retrieval can
change historical results on this basis. Acquiring or publishing an artifact
outside Habiwise does not make its observations available to archive queries.
The first and last availability times refer to the first and last eligible
receipts in the revision. Its first and last retrieval times refer to the
actual acquisitions of those receipts and may be unknown. The last receipt
supplies the returned content and pinned station context.

## Python interface and ingestion counts

Use `ObservationArchive(path)` and `initialize()` to create or open the archive.
`ingest(stations, observations, station_retrieved_at=...)` accepts normalized
domain objects. Supply the station retrieval time when passing stations.
The stations in one batch share that time. The observation objects each
carry their own retrieval time. Use `list_stations()`, `station_history(identity)`
and `query_observations(identity, ...)` to read domain objects. A query result
wraps the `WeatherObservation` with revision endpoints, optional last-import
provenance and its optional archived station metadata. `list_station_entries()`
includes identities with unknown metadata, and `list_stations()` lists known
metadata snapshots. `stats()` returns full `ArchiveStats`.
`lightweight_stats()` returns `ArchiveCounts` with the schema version and exact
station, metadata, observation and retrieval counts. The lightweight result
has no revision count field. A full revision count of zero represents an
archive with no revision runs.

Successful batches report these counts.

| Field | What it counts |
| --- | --- |
| `stations_inserted` | Previously unknown station identities added. |
| `stations_updated` | Existing stations whose current metadata changed due to a newer receipt. |
| `station_metadata_versions_added` | New distinct snapshots for their respective stations, including backfilled snapshots. |
| `observations_inserted` | New logical measurements. |
| `revisions_added` | Increase in chronological revision runs, including the initial run. Adding B between two A events can add two runs. |
| `unchanged_observations` | Input observations that add no run when processed in batch order. This includes exact retries and new receipts that extend existing runs. |
| `retrievals_added` | New observation receipt events, including later receipts of unchanged content. |

A failed batch raises `ArchiveError` for archive errors and returns no counts.
An interruption rolls back the transaction. Writes use short-lived
connections, a single transaction per batch and a five-second SQLite lock
timeout.

## Local privacy and backup

The archive is private application data. It contains selected station
positions and the normalized provider records. Credentials, household
addresses, Home Profile data, household coordinates, station distance and
bearing from home, and raw provider payloads stay outside the database.
The CLI has no upload operation. A selection of stations can itself reveal
an area of interest.

Use a private directory on a local disk with filesystem permissions or
Windows ACLs limited to your account. SQLite stores ordinary database
files without application-level encryption. Disk encryption, where desired,
is managed by the operating system. Git ignores `*.sqlite3`, `*.sqlite`,
`*.db` and the standard `-journal`, `-wal` and `-shm` sidecars. Keep archives
with custom file extensions and all backups outside the checkout.

New archives use SQLite's default rollback journal mode. For a file backup,
close every process using the database before copying it. For a live backup
use SQLite's backup API. If WAL has been enabled separately, committed
data may still be held in the WAL. Copying just the main file during use
can produce a stale or inconsistent backup.

## Validation and limits

Every durable write in this archive names a time operation and is authorized by
the command's clock guard inside the same write transaction (see
[Time integrity](time-integrity.md)). Library code that calls `ObservationArchive`
without a guard is not protected. The schema is unchanged at version 1: the
protection reads existing columns, and has no index for the newest recorded time
of events and work, so each guarded write scans those bounded tables.

Task 022 compared the refresh layout with its parent commit `e9a7b88` on
Windows 11 with Python 3.12.3 and SQLite 3.45.1. The existing synthetic
10,000-observation workload used three fresh ingestion runs and seven timed
reads per query. Median ingestion took 363 ms before and 375 ms after.
Bounded latest, history and as-of medians were 2.08, 2.08 and 2.15 ms before
and 2.02, 2.10 and 2.02 ms after. All result hashes and counts matched.
Both layouts passed SQLite integrity and foreign-key checks. The index and
state tables brought the archive from 2,830,336 to 3,473,408 bytes. The index
allows freshness queries to seek by station and variable, avoiding a scan
over every archived reading for a station when a parameter is absent.

The archive and both historical import paths have offline coverage using
temporary SQLite files and fictional provider data. The maintainer validated
historical KNMI retrieval on Windows. The WOW validation below is local and
offline. Native Raspberry Pi execution awaits validation.

### Windows historical KNMI validation

At `a85d1f2fdf06e487b491a30ddae233767fb251d4`, the maintainer passed 447 tests
in 4.21 seconds with locked sync, Ruff lint and formatting, and mypy. One
Berkhout request (`0-20000-0-06249`) for `ta,ff` from 2022-07-19 06:00 UTC
through before 08:00 UTC added 24 observations, revisions and receipts, with
zero missing values, unreported time slots or omitted parameters. Resume
showed zero pending requests and repeated execution added no receipts. Station
metadata remained unknown. The 2022 `--as-of` cutoff returned no rows. SQLite
integrity returned `ok`, foreign-key violations were zero, and the archive
reported schema version 1. This validation used the earlier Task 021 layout.

Use the existing local `HABIWISE_KNMI_EDR_API_KEY`. The following PowerShell
commands use a new archive and attempt at most one two-hour station request.
Enter an exact location ID from the KNMI catalogue. Review the offline preview
before running the second block.

```powershell
$task021Archive = Join-Path $env:LOCALAPPDATA ("Habiwise\history-validation-" + [guid]::NewGuid().ToString("N") + ".sqlite3")
$task021Station = Read-Host "KNMI EDR location ID"
$task021Base = @("--database", $task021Archive)
$task021Range = @("--start", "2022-07-19T06:00:00Z", "--end", "2022-07-19T08:00:00Z")
$task021Import = $task021Base + @("import-knmi", "--station", $task021Station, "--parameters", "ta,ff", "--max-requests", "1") + $task021Range
uv run --locked python -m habiwise.observation_archive_cli @task021Import
```

```powershell
uv run --locked python -m habiwise.observation_archive_cli @task021Import --execute
if ($LASTEXITCODE -ne 0) { throw "Historical retrieval failed. Review the diagnostic before retrying." }
uv run --locked python -m habiwise.observation_archive_cli @task021Import
uv run --locked python -m habiwise.observation_archive_cli @task021Base stats
$task021Query = $task021Base + @("query", "--provider", "KNMI", "--station", $task021Station, "--history") + $task021Range
uv run --locked python -m habiwise.observation_archive_cli @task021Query
uv run --locked python -m habiwise.observation_archive_cli @task021Query --as-of 2022-07-19T08:00:00Z
uv run --locked python -c "import pathlib, sqlite3, sys; db=sqlite3.connect(pathlib.Path(sys.argv[1]).as_uri()+'?mode=ro', uri=True); print(db.execute('PRAGMA integrity_check').fetchall(), db.execute('PRAGMA foreign_key_check').fetchall()); db.close()" $task021Archive
```

The second preview should show no pending requests after successful processing.
Inspect the returned observations, reported gaps and the source acquisition
and availability times. The 2022 cutoff should return no rows in the fresh
archive. SQLite should report `ok` and an empty foreign key result.

### Windows historical WOW validation

Use the supplied May 2025 sample and a separate archive. The first block
uses the prescribed local path, with a fallback if the sample was placed in
the checkout's `wow` folder. Station IDs are discovered locally and the supplied
one-station sample is expected to yield exactly one UUID. Review the preview
before running the import. Omit release, acquisition and publication options
for this artifact because those values are unverified.

```powershell
$task021WowFile = 'C:\DEV\habiwise-data\wow\observations_2025_05_public.csv.gz'
if (-not (Test-Path -LiteralPath $task021WowFile -PathType Leaf)) {
    $task021WowFile = Join-Path (Get-Location) 'wow\observations_2025_05_public.csv.gz'
}
$task021Sample = @(uv run --locked python -m habiwise.observation_archive_cli inspect-wow --file $task021WowFile --sample-rows 1)
$task021WowStations = @($task021Sample | Where-Object { $_ -match '^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$' })
if ($LASTEXITCODE -ne 0 -or $task021WowStations.Count -ne 1) { throw 'Expected one WOW station UUID.' }
$task021WowDb = Join-Path $env:LOCALAPPDATA ("Habiwise\wow-history-validation-" + [guid]::NewGuid().ToString("N") + ".sqlite3")
$task021WowBase = @('--database', $task021WowDb)
$task021WowImport = $task021WowBase + @('import-wow', '--file', $task021WowFile, '--month', '2025-05', '--station', $task021WowStations[0], '--variables', 'temperature,relative_humidity,cumulative_precipitation')
uv run --locked python -m habiwise.observation_archive_cli @task021WowImport
```

```powershell
uv run --locked python -m habiwise.observation_archive_cli @task021WowImport --execute
if ($LASTEXITCODE -ne 0) { throw 'WOW import failed.' }
uv run --locked python -m habiwise.observation_archive_cli @task021WowImport --execute
if ($LASTEXITCODE -ne 0) { throw 'WOW replay failed.' }
uv run --locked python -m habiwise.observation_archive_cli @task021WowBase stats
$task021WowQuery = $task021WowBase + @('query', '--provider', 'WOW', '--station', $task021WowStations[0], '--start', '2025-05-01T00:00:00Z', '--end', '2025-06-01T00:00:00Z', '--history', '--limit', '3')
uv run --locked python -m habiwise.observation_archive_cli @task021WowQuery
uv run --locked python -m habiwise.observation_archive_cli @task021WowQuery --as-of 2025-06-01T00:00:00Z
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).absolute().as_uri() + '?mode=ro', uri=True)) as db:
    counts = dict(db.execute('SELECT variable, count(*) FROM observations GROUP BY variable'))
    assert counts == {'cumulative_precipitation': 3318, 'relative_humidity': 3318, 'temperature': 3318}
    assert db.execute('SELECT count(*) FROM observation_retrievals').fetchone() == (9954,)
    assert db.execute("""SELECT count(*) FROM observation_retrievals AS r
        JOIN observation_content AS c ON c.id = r.content_id
        WHERE json_extract(c.body, '$.quality') = 'missing'""").fetchone() == (1433,)
    assert db.execute('SELECT count(*) FROM historical_source_records').fetchone() == (3318,)
    assert db.execute('SELECT dataset_version, acquired_at, published_at FROM historical_imports').fetchone() == ('unknown', None, None)
    assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    assert db.execute('PRAGMA user_version').fetchone() == (1,)
    print('9954 receipts, 8521 numeric values, 1433 explicit missing; schema 1; SQLite checks passed.')
'@ | uv run --locked python - $task021WowDb
```

The sample has 3,318 numeric temperature, 1,885 numeric humidity and 3,318
numeric daily rain values. All daily rain values are zero with unknown quality.
The importer also preserves 1,433 explicit missing humidity values. Expect
9,954 observations, revisions and receipts on the first import and zero new
receipts on replay. The 2025 cutoff should produce no rows. The current query
shows source UUIDs and provider timestamps separately from archive availability.
An independent Windows run with this file verified those counts and SQLite
checks in a fresh 4,120,576-byte archive.

### Task 021 archive and streaming benchmarks

The Task 019 synthetic workload compared `e01f034a3a6356b26debf8ad16ce1a10401739ad`
with the current Task 021 layout on Windows 11 with Python 3.12.3 and SQLite
3.45.1. Both runs used fresh databases, two ingestion repetitions and seven
timed reads per query. Values show baseline followed by Task 021.

| Metric | 10,000 logical observations | 100,000 logical observations |
| --- | ---: | ---: |
| Ingestion, logical observations/s | 15,071 → 15,172 | 4,814 → 4,086 |
| Archive bytes | 2,740,224 → 2,830,336 | 27,250,688 → 27,627,520 |
| Full statistics, ms | 19.59 → 10.49 | 323.06 → 361.42 |
| Lightweight statistics, ms | 2.17 → 2.19 | 55.01 → 58.26 |
| Bounded latest, ms | 3.04 → 3.65 | 10.81 → 13.78 |
| Bounded history, ms | 3.65 → 4.00 | 11.28 → 13.00 |
| Bounded as-of, ms | 3.13 → 3.45 | 10.71 → 13.58 |
| Broad latest, offset 250, ms | 3.70 → 3.86 | 12.54 → 15.33 |
| Broad history, offset 250, ms | 3.62 → 4.07 | 13.89 → 14.52 |
| Broad as-of, offset 250, ms | 4.95 → 3.87 | 12.75 → 14.45 |

All six reference pages matched at both workload sizes after omitting the new
empty provenance fields in the live-only output. Both layouts passed SQLite
integrity and foreign-key checks. Baseline 100,000-row ingestion varied from
16.53 to 25.01 seconds. The final runs took 24.29 and 24.66 seconds. SQLite
still uses ordered observation and receipt indexes for selecting pages. Its
temporary sort is after the page limit and the additional provenance joins.

Run the bounded mixed and streaming benchmark from the repository root.

```powershell
uv run --locked python scripts/benchmark_historical_wow.py
```

The synthetic gzip contained 12,000 rows and took 147,196 compressed bytes
and 1,881,429 expanded bytes. The importer selected 6,000 rows in 12 batches
and recorded 18,000 measurements in 6.91 seconds with tracing enabled. Peak
traced Python allocations were 1,284,319 bytes. That measurement excludes
SQLite, process and OS memory. The archive included 1,000 live observations
and occupied 7,512,064 bytes. Median mixed latest, history and live-only
as-of queries at offset 100 took 15.39, 14.92 and 14.47 ms. Replay rescanned
zero rows and wrote zero receipts. SQLite reported `ok` and zero foreign-key
violations.

### Windows live validation of the earlier development archive

On 2026-12-14, the maintainer ran 394 tests on Windows in 3.93 seconds
at baseline `67ddba2` and initialized a SQLite archive. One bundled
WOW snapshot archived the six selected stations, adding 54 logical
observations, 54 revisions and 54 retrieval events. The resulting database
occupied 77,824 bytes. A subsequent KNMI EDR ingestion added one station
and 108 logical observations.

The final archive contained seven stations, seven metadata versions, seven
station retrievals, 162 logical observations, 162 revisions and 162 observation
retrievals. Historical temperature queries reconstructed normalized values,
measurement intervals, aggregation, quality and microsecond-precision
retrieval timestamps. SQLite `PRAGMA integrity_check` returned `ok` and
`PRAGMA foreign_key_check` returned zero violations. The first KNMI invocation
passed an unquoted parameter list through a PowerShell function. Quoting
the list as a single string resolved the argument error.

### Earlier development layout synthetic SQLite baseline

The benchmark ran on Codex Cloud Linux x86-64 (Xeon Platinum 8573C, four-CPU
quota, Python 3.12.14, SQLite 3.53.1) using fresh temporary files on the
local overlay filesystem. An offline, single-process script exercised the
public archive interface with ten fictional stations across two provider
namespaces and five variables every ten minutes. About 20% of observations
received a second retrieval, about 2% acquired a changed value in the
larger datasets, and about 1% were replayed with the original retrieval
timestamp. Source values included missing readings. Ingestion time
includes record generation, serialization and committed batches of up to
10,000 logical measurements. File sizes were measured with connections closed.

Reopen and query figures are medians of five calls in a warm process with
fresh SQLite connections and the OS file cache left in its normal state.
Reopen measures `ObservationArchive(path).initialize()` on the populated
file. Queries cover one station, up to 24 hours of validity and a limit of 50
rows. The as-of cutoff falls at the midpoint of the measured validity window.
The statistics query covers the entire archive.

| Logical | Revisions | Retrievals | File bytes | Ingest (s) | Logical/s | Reopen (ms) | Stats (ms) | Latest (ms) | History (ms) | As-of (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1,002 | 1,200 | 532,480 | 0.064 | 15,526 | 0.10 | 0.81 | 3.90 | 3.52 | 3.68 |
| 10,000 | 10,200 | 12,000 | 4,595,712 | 0.654 | 15,281 | 0.08 | 6.93 | 6.34 | 8.24 | 5.96 |
| 100,000 | 102,000 | 120,000 | 45,244,416 | 6.489 | 15,412 | 0.16 | 68.73 | 7.10 | 8.49 | 5.05 |
| 1,000,000 | 1,020,000 | 1,200,000 | 452,816,896 | 67.663 | 14,779 | 0.17 | 706.77 | 12.33 | 9.15 | 5.20 |

SQLite's query plan uses the provider/station and station/validity indexes.
An as-of cutoff constrains the observation/retrieval primary key. An
additional variable filter is applied after the station/validity range
lookup. Latest and history queries sort and group eligible receipts in
temporary B-trees before applying the page limit. On the million-observation
archive, a full-range query for one station covered 100,000 logical
measurements and returned at most 50 rows. Its median was 737 ms for latest,
761 ms for history, and 77 ms for as-of with a cutoff 12 hours into the
range. Archive-wide revision statistics scan the retrieval table for
content transitions, accounting for its growing runtime.

These measurements describe the Task 016A Cloud setup and workload.

### Query pagination in Task 019

Latest queries walk the existing station and validity index in observation
order. For each matching identity, a primary-key lookup selects its last
receipt through the inclusive cutoff. Identities without an eligible receipt
consume no page slots. History queries walk receipts in chronological order
and select the last eligible receipt of each run, identified by a change in
the next eligible receipt's content or by the end of the eligible receipts.
Each history page therefore counts revision rows, including multiple runs for
the same logical observation.

For each result, the latest earlier receipt with different content determines
where the run starts. The first receipt after that change supplies the start,
or the earliest receipt if no earlier change exists. The last receipt supplies
the data and its pinned station context. Runs for an identity have the same
order by start and by end, so the existing pagination order is preserved.

Large offsets and sparse filters or cutoffs can still require scanning many
candidate identities or receipts to fill a page. Finding the beginning of a
long unchanged run can scan that run for the preceding content change. The
query optimization uses the original schema-v1 indexes.

### Task 019 benchmark comparison on the earlier development layout

Run the offline benchmark from the repository root.

```sh
uv run --locked python scripts/benchmark_observation_archive.py
```

The same script ran against the original implementation at `e200ca2` and the
Task 019 implementation, using Codex Cloud Linux x86-64 on an AMD EPYC 9V74
with a four-CPU quota, Python 3.12.14 and SQLite 3.53.1. The script runs in
one process with fresh databases on the local overlay filesystem. It generates
five variables every ten minutes for ten fictional stations across two
providers. A second receipt is generated for 20% of observations, a content
change for 2%, and an exact replay for 1%. Initial readings are missing about
2.1% of the time. The three datasets have 10,200, 102,000 and 1,020,000 revision
runs and 12,000, 120,000 and 1,200,000 stored receipts, respectively. Their
sample values and metadata differ from Task 016A, so compare Task 019's two
runs directly.

Ingestion measures median wall time over three fresh databases per size.
It includes record generation, station ingestion and committed batches of
up to 10,000 logical measurements through the public API. Database size and
read measurements use the final database per size. Reopen measures
`ObservationArchive(path).initialize()`. Reopen, query and statistics medians
use five calls with fresh SQLite connections and the OS cache left in its
normal state. Queries and statistics also have one unmeasured warmup.
Statistics cover the whole archive. Bounded queries
use one station's first 24 hours (720 logical measurements). Broad queries
use its entire range (1,000, 10,000 or 100,000 logical measurements). Both
use all five variables and a limit of 50. As-of queries request the latest
revision with a cutoff at the start of the range plus 12 hours. Offsets are
zero except where shown.

Each cell shows before → after with its relative change. The final column
shows the absolute change at one million observations, calculated from
unrounded measurements. Task 019 introduced the lightweight option.

| Operation | 10,000 logical | 100,000 logical | 1,000,000 logical | 1,000,000 absolute change |
| --- | ---: | ---: | ---: | ---: |
| File size (bytes) | 2,740,224 → 2,740,224 (0%) | 27,250,688 → 27,250,688 (0%) | 273,408,000 → 273,408,000 (0%) | 0 |
| Ingestion (s) | 0.358 → 0.328 (-8.3%) | 3.396 → 3.924 (+15.5%) | 34.933 → 36.508 (+4.5%) | +1.575 |
| Throughput (logical/s) | 27,929 → 30,467 (+9.1%) | 29,442 → 25,484 (-13.4%) | 28,627 → 27,392 (-4.3%) | -1,235 |
| Reopen (ms) | 0.059 → 0.080 (+35.0%) | 0.066 → 0.082 (+24.9%) | 0.054 → 0.101 (+84.6%) | +0.046 |
| Full stats (ms) | 6.924 → 6.097 (-11.9%) | 65.016 → 80.101 (+23.2%) | 701.532 → 621.193 (-11.5%) | -80.339 |
| Lightweight stats (ms) | n/a → 0.488 | n/a → 3.048 | n/a → 27.135 | n/a |
| Bounded latest (ms) | 5.869 → 1.547 (-73.6%) | 6.658 → 2.466 (-63.0%) | 6.594 → 1.981 (-70.0%) | -4.613 |
| Bounded history (ms) | 6.712 → 1.758 (-73.8%) | 5.984 → 2.496 (-58.3%) | 8.432 → 1.636 (-80.6%) | -6.796 |
| Bounded as-of (ms) | 4.560 → 1.629 (-64.3%) | 5.735 → 2.564 (-55.3%) | 4.859 → 1.721 (-64.6%) | -3.139 |
| Broad latest (ms) | 8.262 → 1.479 (-82.1%) | 56.599 → 2.524 (-95.5%) | 654.766 → 1.552 (-99.8%) | -653.215 |
| Broad history (ms) | 8.206 → 3.582 (-56.4%) | 64.420 → 2.660 (-95.9%) | 593.345 → 1.662 (-99.7%) | -591.683 |
| Broad as-of (ms) | 4.789 → 1.907 (-60.2%) | 10.582 → 2.570 (-75.7%) | 69.708 → 1.682 (-97.6%) | -68.026 |
| Broad latest, offset 250 (ms) | 7.794 → 2.739 (-64.9%) | 65.578 → 2.974 (-95.5%) | 608.701 → 1.848 (-99.7%) | -606.853 |
| Broad history, offset 250 (ms) | 7.731 → 2.007 (-74.0%) | 61.066 → 2.969 (-95.1%) | 588.644 → 1.911 (-99.7%) | -586.732 |
| Broad as-of, offset 250 (ms) | 4.658 → 2.295 (-50.7%) | 10.081 → 1.687 (-83.3%) | 65.761 → 1.797 (-97.3%) | -63.964 |

Lightweight stats saved 5.61 ms (92.0%), 77.05 ms (96.2%) and 594.06 ms
(95.6%) compared with full stats on the updated 10,000-, 100,000- and
1,000,000-observation archives.
Database sizes matched exactly. Ingestion and reopen use the same code and
schema across both runs. A repeat at 100,000 observations, alternating the two
implementations in six pairs of fresh databases, measured 3.662 → 3.729 s
(+1.8%), compared with +15.5% in the main comparison.

Before, the query plan used the provider/station, observation identity and
receipt indexes to build separate event, revision and run stages, with
temporary B-trees for ordering and grouping before pagination. After, the
plan walks the observation identity index in order for the selected station
and validity range. Latest uses an indexed maximum receipt lookup. History
uses ordered primary-key receipt scans and next-receipt lookups. The
inclusive cutoff bounds the receipt index search. Revision starts and the
content and metadata joins are resolved from the page. The measured query
plans require no temporary B-trees. Full statistics retain the whole-archive
receipt scan with a window function. Lightweight stats only count records,
so their work still increases with the size of the tables and indexes counted.

A separate probe alternated the implementations on the same original
million-observation file over the selected station's entire range. For
offset 99,950, latest took 650.00 → 119.66 ms and history took 666.65 →
100.48 ms. A cutoff at the start of the range yielded an empty as-of page
at offset 250 and took 59.43 → 75.01 ms. Each figure is the median of five
calls after one warmup. The sparse cutoff still requires checking every
candidate identity for eligibility.

All 27 query pages in the benchmark matched their original output, and a
separate test of 2,352 page requests matched the original implementation on
a reopened schema-v1 fixture. The comparison covered both query paths,
revision runs, cutoff boundaries, offsets, variable filters and pinned
metadata. SQLite integrity and foreign-key checks passed on all six retained
benchmark databases. These results describe the Cloud setup and workload.

### Windows regression checks for Tasks 018–020

Run from the current checkout in PowerShell. The Task 021 native Windows
suite includes the Task 018 socket guard and CLI diagnostics, Task 019 archive
queries and lightweight statistics, and Task 020 observation timing and station
selection. Run the benchmark below against a fresh database in the current layout.

```powershell
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python -m mypy
uv run --locked python -m pytest --durations=20
git diff --check

$bench = Join-Path $env:LOCALAPPDATA ("Habiwise\archive-bench-{0}" -f [guid]::NewGuid())
uv run --locked python scripts/benchmark_observation_archive.py --sizes 10000 --ingest-repeats 1 --reads 5 --directory "$bench"
$db = Join-Path $bench "archive-10000-0.sqlite3"
function Invoke-ObservationArchive {
    uv run --locked python -m habiwise.observation_archive_cli --database "$db" @args
}
Invoke-ObservationArchive init
Invoke-ObservationArchive stats
Invoke-ObservationArchive stats --lightweight
Invoke-ObservationArchive query --provider fictional-0 --station station-0 --start 2025-01-01T00:00:00Z --end 2025-01-02T00:00:00Z --limit 50 --offset 250
Invoke-ObservationArchive query --provider fictional-0 --station station-0 --start 2025-01-01T00:00:00Z --end 2025-01-02T00:00:00Z --history --as-of 2025-01-01T12:00:00Z --limit 50 --offset 250
```

The benchmark performs integrity and foreign-key checks on the fictional
archive. Compare the full and lightweight record counts. Keep earlier archives
at their existing paths and use the matching checkout for any inspection of
those layouts. The current CLI rejects earlier development layouts. The
eventual pull request still requires GitHub CI and applicable security checks.

### Task 016A optional Windows live check

Use a fresh private database path with the same PowerShell function.

```powershell
$db = Join-Path $env:LOCALAPPDATA ("Habiwise\observations-validation-{0}.sqlite3" -f [guid]::NewGuid())
Invoke-ObservationArchive init
```

For the optional live check, configure the EDR key privately and use one
known KNMI location ID and one known WOW site ID. Choose stations with
recent published observations to check the query output. Quote the whole
comma-separated `--parameters` value when passing it through the function.

```powershell
$knmi = Read-Host "Exact KNMI EDR location ID"
$wow = Read-Host "Exact WOW site ID"
Invoke-ObservationArchive ingest-knmi --station "$knmi" --hours 2 --parameters "ta,ff"
Invoke-ObservationArchive ingest-wow --station "$wow"
$format = "yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'"
$end = [DateTime]::UtcNow.AddMinutes(1).ToString($format)
$start = [DateTime]::UtcNow.AddHours(-2).ToString($format)
Invoke-ObservationArchive stats
Invoke-ObservationArchive stations
Invoke-ObservationArchive query --provider KNMI --station "$knmi" --start "$start" --end "$end" --history
Invoke-ObservationArchive query --provider WOW --station "$wow" --start "$start" --end "$end" --as-of "$end"
```

Check the archive integrity with SQLite in read-only mode.

```powershell
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

uri = Path(sys.argv[1]).absolute().as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True)) as db:
    integrity = db.execute("PRAGMA integrity_check").fetchall()
    violations = db.execute("PRAGMA foreign_key_check").fetchall()
print("Integrity", integrity)
print("Foreign-key violations", len(violations))
sys.exit(integrity != [("ok",)] or bool(violations))
'@ | uv run --locked python - "$db"
```

Confirm that the two selected station identities appear and that the validity,
retrieval, aggregation and quality fields agree with the available values.
Keep the validation archive local.
