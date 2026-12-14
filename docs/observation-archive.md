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
a numeric UTC offset. The lower bound is inclusive and the upper bound is
exclusive. `--as-of` includes retrievals exactly at the cutoff. Without
`--history`, the result contains the latest revision of each matching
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
temporary SQLite files and fictional provider data. Existing provider live
checks are recorded in the [KNMI EDR guide](integrations/knmi-edr.md)
and [WOW guide](integrations/wow.md). Live archive ingestion on Windows and
native Raspberry Pi execution await validation. The archive retains the
receipts it is given. It provides no scheduled polling, upstream bulk
downloads, automatic retention or synchronization.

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
uv run --locked python -m habiwise.observation_archive_cli --database "$db" init
uv run --locked python -m habiwise.observation_archive_cli --database "$db" stats
uv run --locked python -m habiwise.observation_archive_cli --database "$db" stations
```

For the optional live check, configure the EDR key privately and use one
known KNMI location ID and one known WOW site ID. Choose stations with
recent published observations to check the query output.

```powershell
$knmi = Read-Host "Exact KNMI EDR location ID"
$wow = Read-Host "Exact WOW site ID"
uv run --locked python -m habiwise.observation_archive_cli --database "$db" ingest-knmi --station "$knmi" --hours 2 --parameters ta,ff
uv run --locked python -m habiwise.observation_archive_cli --database "$db" ingest-wow --station "$wow"
$format = "yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'"
$end = [DateTime]::UtcNow.AddMinutes(1).ToString($format)
$start = [DateTime]::UtcNow.AddHours(-2).ToString($format)
uv run --locked python -m habiwise.observation_archive_cli --database "$db" stats
uv run --locked python -m habiwise.observation_archive_cli --database "$db" stations
uv run --locked python -m habiwise.observation_archive_cli --database "$db" query --provider KNMI --station "$knmi" --start "$start" --end "$end" --history
uv run --locked python -m habiwise.observation_archive_cli --database "$db" query --provider WOW --station "$wow" --start "$start" --end "$end" --as-of "$end"
```

Confirm that the two selected station identities appear and that the validity,
retrieval, aggregation and quality fields agree with the available values.
Keep the validation archive local.
