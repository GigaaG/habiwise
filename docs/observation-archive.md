# Local observation archive

The archive stores normalized weather station metadata and observations in a
local SQLite file. The Python interface accepts records from any provider.
The CLI supports manual ingestion from KNMI EDR and WOW and offline archive
inspection. It uses Python's standard-library `sqlite3`.

## Initialize and inspect

Run from the repository root with Python 3.12 and the locked dependencies.
The default file is `observations.local.sqlite3` in the working directory.
Put `--database PATH` before the subcommand to choose a different local file.

```sh
uv run --locked python -m habiwise.observation_archive_cli init
uv run --locked python -m habiwise.observation_archive_cli stats
uv run --locked python -m habiwise.observation_archive_cli stations --limit 25 --offset 0
uv run --locked python -m habiwise.observation_archive_cli query --provider WOW --station fictional-site --start 2025-01-02T12:00:00Z --end 2025-01-02T13:00:00Z --variable temperature
uv run --locked python -m habiwise.observation_archive_cli query --provider WOW --station fictional-site --start 2025-01-02T12:00:00Z --end 2025-01-02T13:00:00Z --history --as-of 2025-01-02T13:05:00Z
```

All four operations work offline. `init` creates missing parent directories
and initializes or verifies the file. Other inspection commands open an
existing archive read-only. `stats` counts station identities, station metadata
versions and retrievals, logical observations, observation revisions and
observation retrievals. `stations` lists the current metadata. `query`
prints validity, value and unit, aggregation, available interval details,
normalized quality and the revision's first and last retrievals. Provider
flags and station coordinates are available through the Python interface.

The CLI requires both validity bounds. Use ISO 8601 timestamps with `Z` or
a numeric UTC offset. The CLI validates the raw offset in `--start`, `--end`
and `--as-of` before UTC conversion, rejects malformed offsets like
`+00:60` and retains microsecond precision. An invalid timestamp diagnostic
names the affected option and omits the supplied value. The lower bound is
inclusive and the upper bound is exclusive. `--as-of` includes retrievals exactly at the
cutoff. Without `--history`, the result contains the latest revision of each matching
logical observation. With both options, it contains all matching revisions
through the cutoff and clips the last retrieval of the final revision to the
latest event at or before that cutoff. A query before the first receipt has
no row for that observation.

Station ordering is by provider and exact station ID. Observation ordering is
ascending by UTC validity, variable ID, aggregation ID, stored interval
representation and first retrieval. Both lists default to 100 rows per page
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

## What the archive stores

Schema version 1 uses SQLite's `user_version` and an application identifier.
Initialization creates the schema and writes both identifiers in one
transaction. It opens compatible files, initializes an empty unmarked
SQLite database, and rejects unrelated databases and unsupported versions.
Future upgrades require an explicit transactional migration for each
supported transition, with tests using the prior schema. Version 1 has no
prior archive schema to migrate.

| Table | Contents and constraints |
| --- | --- |
| `stations` | Unique exact provider namespace and station ID pairs. |
| `station_metadata` | Distinct normalized snapshots per station, with coordinates, display name, classification, optional metadata and their origins. |
| `station_retrievals` | UTC receipt time and snapshot for each station. The station and receipt time are unique. |
| `observations` | Unique logical measurements, indexed by station and validity time, with variable, canonical unit, aggregation and explicit interval fields. |
| `observation_content` | Distinct normalized value, quality and ordered provider flag pairs. |
| `observation_retrievals` | Unique receipt times per logical measurement, with content and the station metadata receipt used for context. |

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
with no metadata in the archive or batch is rejected.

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
Repeated content extends a run and records when it was last received. A
sequence A → B → A produces three revisions. Replaying the same content at
the same receipt instant is idempotent. Conflicting content for one logical
observation at the same receipt instant rejects the whole batch.

Revision runs are derived from retrieval order. A historical receipt can
extend an existing run backwards, introduce an earlier revision, or split
one run into three if it falls between two equal receipts. The archive's
historical cutoff represents recorded provider retrieval time. Backfilling
older receipts can change a historical result, and no data is inferred
before its earliest recorded retrieval. Each returned observation retains
the final eligible retrieval time and its pinned metadata context.

## Python interface and ingestion counts

Use `ObservationArchive(path)` and `initialize()` to create or open the archive.
`ingest(stations, observations, station_retrieved_at=...)` accepts normalized
domain objects. Supply the station retrieval time when passing stations.
The stations in one batch share that time. The observation objects each
carry their own retrieval time. Use `list_stations()`, `station_history(identity)`
and `query_observations(identity, ...)` to read domain objects. A query result
wraps the `WeatherObservation` with its first retrieval in the revision and
its optional archived station metadata.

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

The archive and both CLI ingestion paths have offline coverage using
temporary SQLite files and fictional provider data. Native Raspberry Pi
execution awaits validation. The archive stores data from explicit retrievals.
Scheduled polling, upstream bulk downloads, automatic retention and
synchronization are outside its scope.

### Windows live validation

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

### Synthetic SQLite baseline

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

### Windows maintainer check

From an up-to-date `feat/observation-archive` checkout in PowerShell, run the
offline checks first. Create a fresh validation archive under your profile.

```powershell
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest --durations=20
git diff --check

$db = Join-Path $env:LOCALAPPDATA ("Habiwise\observations-validation-{0}.sqlite3" -f [guid]::NewGuid())
function Invoke-ObservationArchive {
    uv run --locked python -m habiwise.observation_archive_cli --database "$db" @args
}
Invoke-ObservationArchive init
Invoke-ObservationArchive stats
Invoke-ObservationArchive stations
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
