"""Local SQLite archive for normalized station metadata and observations."""

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict, cast
from uuid import uuid4

from habiwise import time_integrity
from habiwise.event_collection import (
    Claim,
    ClaimResult,
    CollectionPolicy,
    CollectionSummary,
    ProviderEvent,
    Receipt,
    ReceiptDeferred,
    SessionInfo,
    TickAcquisition,
    WorkItem,
    WorkOutcome,
    next_due,
    plan_groups,
    select_group,
)
from habiwise.home import Coordinates
from habiwise.provider_refresh import (
    Acquisition,
    AcquisitionFailure,
    GateStatus,
    LocalReading,
    RefreshCompletion,
    RefreshPolicy,
    RefreshScope,
    RefreshState,
    RefreshStatus,
    RefreshWriteError,
    SourceGate,
    gate_status,
    plan,
    source_failure,
)
from habiwise.recovery import (
    RecoveryPlan,
    RecoveryPolicy,
    ScopeProgress,
    ScopeRecovery,
    ceil_tick,
    due_end,
    floor_tick,
    horizon_start,
    ranges,
    ticks,
)
from habiwise.time_integrity import Evidence, FutureScope, Operation, TimeGuard
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    ObservedVariable,
    ProviderQualityFlag,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
    _validate_retrieval_time,
)

DEFAULT_ARCHIVE_PATH = Path("observations.local.sqlite3")
SCHEMA_VERSION = 1
PAGE_SIZE = 100
MAX_PAGE_SIZE = 1000
_APPLICATION_ID = 0x48414249  # HABI
_MICROSECOND = timedelta(microseconds=1)
# A recovery cursor further ahead of the clock than one reporting step is suspect.
FUTURE_MARGIN = timedelta(minutes=10)

# These persisted identifiers are independent of enum member names and labels.
_VARIABLES: dict[str, ObservedVariable] = {
    "temperature": WeatherVariable.TEMPERATURE,
    "relative_humidity": WeatherVariable.RELATIVE_HUMIDITY,
    "apparent_temperature": WeatherVariable.APPARENT_TEMPERATURE,
    "precipitation_amount": WeatherVariable.PRECIPITATION,
    "wind_speed": WeatherVariable.WIND_SPEED,
    "wind_direction": WeatherVariable.WIND_DIRECTION,
    "wind_gust": WeatherVariable.WIND_GUST,
    "cloud_cover": WeatherVariable.CLOUD_COVER,
    "weather_code": WeatherVariable.WEATHER_CODE,
    "dew_point": WeatherVariable.DEW_POINT,
    "pressure_msl": WeatherVariable.PRESSURE_MSL,
    "surface_pressure": WeatherVariable.SURFACE_PRESSURE,
    "low_cloud_cover": WeatherVariable.LOW_CLOUD_COVER,
    "mid_cloud_cover": WeatherVariable.MID_CLOUD_COVER,
    "high_cloud_cover": WeatherVariable.HIGH_CLOUD_COVER,
    "global_horizontal_irradiance": WeatherVariable.GLOBAL_IRRADIANCE,
    "direct_normal_irradiance": WeatherVariable.DIRECT_NORMAL_IRRADIANCE,
    "diffuse_horizontal_irradiance": WeatherVariable.DIFFUSE_IRRADIANCE,
    "precipitation_intensity": ObservationVariable.PRECIPITATION_INTENSITY,
    "cumulative_precipitation": ObservationVariable.CUMULATIVE_PRECIPITATION,
    "solar_irradiance": ObservationVariable.SOLAR_IRRADIANCE,
}
_VARIABLE_IDS = {variable: identifier for identifier, variable in _VARIABLES.items()}

_SCHEMA = (
    """
    CREATE TABLE stations (
        id INTEGER PRIMARY KEY,
        provider TEXT NOT NULL,
        station_id TEXT NOT NULL,
        UNIQUE (provider, station_id)
    )
    """,
    """
    CREATE TABLE station_metadata (
        id INTEGER PRIMARY KEY,
        station_key INTEGER NOT NULL REFERENCES stations(id),
        body TEXT NOT NULL,
        UNIQUE (station_key, body),
        UNIQUE (station_key, id)
    )
    """,
    """
    CREATE TABLE station_retrievals (
        station_key INTEGER NOT NULL,
        retrieved_at TEXT NOT NULL,
        metadata_id INTEGER NOT NULL,
        PRIMARY KEY (station_key, retrieved_at),
        FOREIGN KEY (station_key, metadata_id) REFERENCES station_metadata(station_key, id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE observations (
        id INTEGER PRIMARY KEY,
        station_key INTEGER NOT NULL REFERENCES stations(id),
        valid_at TEXT NOT NULL,
        variable TEXT NOT NULL,
        unit TEXT NOT NULL,
        aggregation TEXT NOT NULL,
        interval TEXT NOT NULL,
        source_uuid TEXT NOT NULL DEFAULT '',
        UNIQUE (station_key, valid_at, variable, aggregation, interval, source_uuid),
        UNIQUE (station_key, id)
    )
    """,
    """
    CREATE TABLE observation_content (
        id INTEGER PRIMARY KEY,
        body TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE INDEX observation_refresh_lookup ON observations (station_key, variable, valid_at)
    """,
    """
    CREATE TABLE historical_imports (
        id INTEGER PRIMARY KEY,
        station_key INTEGER NOT NULL REFERENCES stations(id),
        source TEXT NOT NULL,
        dataset_version TEXT NOT NULL,
        start_at TEXT NOT NULL,
        end_at TEXT NOT NULL CHECK (start_at < end_at),
        parameters TEXT NOT NULL,
        fingerprint TEXT,
        acquired_at TEXT,
        published_at TEXT,
        imported_at TEXT NOT NULL CHECK (acquired_at <= imported_at),
        observation_count INTEGER NOT NULL CHECK (observation_count >= 0),
        acquisition_kind TEXT NOT NULL
            CHECK (acquisition_kind IN ('historical', 'event', 'recovery')),
        reported_ticks TEXT,
        CHECK ((acquisition_kind <> 'historical') = (reported_ticks IS NOT NULL)),
        UNIQUE (station_key, imported_at, id)
    )
    """,
    """
    CREATE INDEX historical_import_scope ON historical_imports (
        station_key, source, dataset_version, start_at, end_at, parameters, acquisition_kind, fingerprint
    )
    """,
    """
    CREATE INDEX historical_import_snapshots ON historical_imports (station_key, end_at)
    WHERE acquisition_kind <> 'historical'
    """,
    """
    CREATE TABLE historical_source_records (
        fingerprint TEXT NOT NULL,
        source_uuid TEXT NOT NULL,
        station_key INTEGER NOT NULL REFERENCES stations(id),
        valid_at TEXT NOT NULL,
        received_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        latitude REAL,
        longitude REAL,
        altitude REAL,
        PRIMARY KEY (fingerprint, source_uuid)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE observation_retrievals (
        observation_id INTEGER NOT NULL,
        available_at TEXT NOT NULL,
        receipt_order INTEGER NOT NULL,
        import_id INTEGER,
        station_key INTEGER NOT NULL,
        content_id INTEGER NOT NULL REFERENCES observation_content(id),
        station_retrieved_at TEXT,
        retrieved_at TEXT CHECK (
            retrieved_at IS NULL OR (import_id IS NULL AND retrieved_at <= available_at)
        ),
        PRIMARY KEY (observation_id, available_at, receipt_order),
        FOREIGN KEY (station_key, observation_id) REFERENCES observations(station_key, id),
        FOREIGN KEY (station_key, station_retrieved_at)
            REFERENCES station_retrievals(station_key, retrieved_at),
        FOREIGN KEY (station_key, available_at, import_id)
            REFERENCES historical_imports(station_key, imported_at, id),
        CHECK (receipt_order = COALESCE(import_id, 0)),
        CHECK (station_retrieved_at <= available_at)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE refresh_sources (
        source TEXT PRIMARY KEY,
        attempted_at TEXT NOT NULL,
        next_attempt TEXT NOT NULL,
        reserved_until TEXT,
        health TEXT NOT NULL,
        failures INTEGER NOT NULL
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE refresh_scopes (
        source TEXT NOT NULL REFERENCES refresh_sources(source),
        station_id TEXT NOT NULL,
        parameters TEXT NOT NULL,
        attempted_at TEXT NOT NULL,
        response_at TEXT,
        result TEXT NOT NULL,
        next_attempt TEXT,
        failures INTEGER NOT NULL,
        PRIMARY KEY (source, station_id, parameters)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE notification_sessions (
        source TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        connected_at TEXT,
        session_present INTEGER,
        subscribed_at TEXT,
        rejected INTEGER NOT NULL DEFAULT 0,
        gap_since TEXT,
        failures INTEGER NOT NULL DEFAULT 0,
        failure_kind TEXT,
        failed_at TEXT,
        hold_until TEXT
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE notification_events (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        event_type TEXT NOT NULL,
        filename TEXT NOT NULL,
        interval_start TEXT NOT NULL,
        valid_at TEXT NOT NULL,
        event_time TEXT,
        received_at TEXT NOT NULL,
        last_delivery_at TEXT NOT NULL,
        deliveries INTEGER NOT NULL DEFAULT 1,
        conflicts INTEGER NOT NULL DEFAULT 0,
        UNIQUE (source, fingerprint)
    )
    """,
    """
    CREATE TABLE notification_work (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        station_id TEXT NOT NULL,
        parameters TEXT NOT NULL,
        valid_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('pending', 'completed', 'incomplete', 'invalid')),
        motivation TEXT NOT NULL CHECK (
            motivation IN ('publication', 'correction', 'recovery', 'reconciliation')
        ),
        generation INTEGER NOT NULL CHECK (generation >= 1),
        settled_generation INTEGER NOT NULL CHECK (settled_generation <= generation),
        created_at TEXT NOT NULL,
        pending_since TEXT NOT NULL,
        due_at TEXT NOT NULL,
        attempts INTEGER NOT NULL CHECK (attempts >= 0),
        result TEXT,
        claimed_at TEXT,
        claimed_generation INTEGER,
        claim_expires TEXT,
        finished_at TEXT,
        recovery_count INTEGER NOT NULL DEFAULT 0,
        UNIQUE (source, station_id, parameters, valid_at)
    )
    """,
    """
    CREATE INDEX notification_work_pending ON notification_work (due_at)
    WHERE state = 'pending'
    """,
    """
    CREATE TABLE notification_event_work (
        event_id INTEGER NOT NULL REFERENCES notification_events(id) ON DELETE CASCADE,
        work_id INTEGER NOT NULL REFERENCES notification_work(id),
        generation INTEGER NOT NULL,
        PRIMARY KEY (event_id, work_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE INDEX notification_event_work_by_work ON notification_event_work (work_id)
    """,
    """
    CREATE TABLE recovery_scopes (
        source TEXT NOT NULL,
        station_id TEXT NOT NULL,
        parameters TEXT NOT NULL,
        coverage_start TEXT NOT NULL,
        scan_cursor TEXT NOT NULL,
        unresolved_from TEXT,
        unresolved_to TEXT,
        sweep_cursor TEXT,
        sweep_end TEXT,
        scanned_at TEXT,
        PRIMARY KEY (source, station_id, parameters),
        CHECK (coverage_start <= scan_cursor),
        CHECK ((sweep_cursor IS NULL) = (sweep_end IS NULL)),
        CHECK ((unresolved_from IS NULL) = (unresolved_to IS NULL))
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE collection_state (
        source TEXT PRIMARY KEY,
        priority_streak INTEGER NOT NULL CHECK (priority_streak >= 0)
    ) WITHOUT ROWID
    """,
)


class ArchiveError(ValueError):
    """An archive operation failed, with a diagnostic safe for the terminal."""


class _ArchiveReceiptDeferred(ReceiptDeferred, ArchiveError):
    """A fixed archive condition the receiver can report without sending PUBACK."""


@dataclass(frozen=True, slots=True)
class IngestionStats:
    stations_inserted: int
    stations_updated: int
    station_metadata_versions_added: int
    observations_inserted: int
    revisions_added: int
    unchanged_observations: int
    retrievals_added: int


@dataclass(frozen=True, slots=True)
class ArchiveCounts:
    schema_version: int
    stations: int
    station_metadata_versions: int
    station_retrievals: int
    observations: int
    observation_retrievals: int


@dataclass(frozen=True, slots=True)
class ArchiveStats:
    schema_version: int
    stations: int
    station_metadata_versions: int
    station_retrievals: int
    observations: int
    observation_revisions: int
    observation_retrievals: int


@dataclass(frozen=True, slots=True)
class ArchivedStationMetadata:
    station: WeatherStation
    retrieved_at: datetime


@dataclass(frozen=True, slots=True)
class HistoricalChunk:
    source: str
    dataset_version: str
    station: StationIdentity
    start: datetime
    end: datetime
    parameters: tuple[str, ...]

    def __post_init__(self) -> None:
        start, end = _timestamp(self.start), _timestamp(self.end)
        if start >= end:
            raise ArchiveError("The historical chunk must end after it starts.")
        if not self.source or not self.dataset_version or not self.parameters:
            raise ArchiveError("Supply the historical source, version and parameters.")
        if len(set(self.parameters)) != len(self.parameters):
            raise ArchiveError("Choose distinct historical parameters.")
        object.__setattr__(self, "start", datetime.fromisoformat(start))
        object.__setattr__(self, "end", datetime.fromisoformat(end))
        object.__setattr__(self, "parameters", tuple(sorted(self.parameters)))


@dataclass(frozen=True, slots=True)
class HistoricalImport:
    chunk: HistoricalChunk
    fingerprint: str | None
    acquired_at: datetime | None
    published_at: datetime | None
    imported_at: datetime
    acquisition_kind: str = "historical"
    reported_ticks: tuple[datetime, ...] | None = None


@dataclass(frozen=True, slots=True)
class HistoricalSourceRecord:
    source_uuid: str
    valid_at: datetime
    received_at: datetime
    updated_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    altitude: float | None = None


@dataclass(frozen=True, slots=True)
class HistoricalSourceRow:
    station: StationIdentity
    record: HistoricalSourceRecord
    observations: tuple[WeatherObservation, ...]


@dataclass(frozen=True, slots=True)
class ArtifactImportStats:
    chunks: int
    observations_inserted: int
    revisions_added: int
    receipts_added: int
    duplicate_receipts: int


@dataclass(frozen=True, slots=True)
class ArchivedObservation:
    observation: WeatherObservation
    first_retrieved_at: datetime | None
    station_metadata: ArchivedStationMetadata | None
    first_imported_at: datetime | None = None
    last_import: HistoricalImport | None = None
    source_record: HistoricalSourceRecord | None = None
    _first_available: datetime | None = field(default=None, compare=False, repr=False)
    _last_available: datetime | None = field(default=None, compare=False, repr=False)

    @property
    def last_retrieved_at(self) -> datetime | None:
        return self.observation.retrieved_at

    @property
    def first_available_at(self) -> datetime:
        available = (
            self._first_available or self.first_imported_at or self.first_retrieved_at
        )
        assert available is not None
        return available

    @property
    def last_available_at(self) -> datetime:
        if self._last_available is not None:
            return self._last_available
        if self.last_import is not None:
            return self.last_import.imported_at
        assert self.last_retrieved_at is not None
        return self.last_retrieved_at


def variable_id(variable: ObservedVariable) -> str:
    return _VARIABLE_IDS[variable]


def variables_by_id() -> dict[str, ObservedVariable]:
    return _VARIABLES.copy()


def _timestamp(instant: datetime) -> str:
    if instant.utcoffset() is None:
        raise ArchiveError("Use timezone-aware timestamps.")
    try:
        return instant.astimezone(UTC).isoformat(timespec="microseconds")
    except OverflowError:
        raise ArchiveError(
            "The timestamp is outside the supported UTC range."
        ) from None


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


# Tagged hexadecimal integers preserve exact values outside SQLite's int64 range.
type _StoredScalar = str | float | bool | None | dict[str, str]
type _StoredMetadata[T] = tuple[str, T | None]
type _StoredInterval = tuple[str | None, str | None, int | None]


def _encode_scalar(value: ProviderQualityFlag) -> _StoredScalar:
    return {"int": hex(value)} if type(value) is int else value


def _decode_scalar(value: _StoredScalar) -> ProviderQualityFlag:
    return int(value["int"], 16) if isinstance(value, dict) else value


class _StationBody(TypedDict):
    name: str
    latitude: float
    longitude: float
    classification: str
    elevation: _StoredMetadata[_StoredScalar]
    country: _StoredMetadata[str]
    region: _StoredMetadata[str]
    variables: _StoredMetadata[list[str]]
    reporting: _StoredMetadata[int]


class _ObservationBody(TypedDict):
    value: _StoredScalar
    quality: str
    flags: list[tuple[str, _StoredScalar]]


def _station_body(station: WeatherStation) -> str:
    elevation = station.elevation_m.value
    if isinstance(elevation, float) and elevation.is_integer():
        elevation = int(elevation)
    variables = station.supported_variables.value
    reporting = station.reporting_interval.value
    body: _StationBody = {
        "name": station.display_name,
        "latitude": station.coordinates.latitude + 0.0,
        "longitude": station.coordinates.longitude + 0.0,
        "classification": station.classification.value,
        "elevation": (station.elevation_m.origin.value, _encode_scalar(elevation)),
        "country": (station.country_code.origin.value, station.country_code.value),
        "region": (station.region.origin.value, station.region.value),
        "variables": (
            station.supported_variables.origin.value,
            sorted(map(variable_id, variables)) if variables is not None else None,
        ),
        "reporting": (
            station.reporting_interval.origin.value,
            reporting // _MICROSECOND if reporting is not None else None,
        ),
    }
    return _json(body)


def _decode_station(identity: StationIdentity, body: str) -> WeatherStation:
    stored = cast(_StationBody, json.loads(body))
    elevation_origin, elevation = stored["elevation"]
    country_origin, country = stored["country"]
    region_origin, region = stored["region"]
    variables_origin, variables = stored["variables"]
    reporting_origin, reporting = stored["reporting"]
    return WeatherStation(
        identity=identity,
        display_name=stored["name"],
        coordinates=Coordinates(stored["latitude"], stored["longitude"]),
        classification=StationClassification(stored["classification"]),
        elevation_m=StationMetadata(
            MetadataOrigin(elevation_origin),
            cast(float | None, _decode_scalar(elevation)),
        ),
        country_code=StationMetadata(MetadataOrigin(country_origin), country),
        region=StationMetadata(MetadataOrigin(region_origin), region),
        supported_variables=StationMetadata(
            MetadataOrigin(variables_origin),
            frozenset(_VARIABLES[name] for name in variables)
            if variables is not None
            else None,
        ),
        reporting_interval=StationMetadata(
            MetadataOrigin(reporting_origin),
            timedelta(microseconds=reporting) if reporting is not None else None,
        ),
    )


def _interval_key(interval: MeasurementInterval | None) -> str:
    if interval is None:
        return "null"
    return _json(
        (
            _timestamp(interval.start) if interval.start is not None else None,
            _timestamp(interval.end) if interval.end is not None else None,
            interval.duration // _MICROSECOND
            if interval.duration is not None
            else None,
        )
    )


def _decode_observation(
    row: sqlite3.Row, station: StationIdentity
) -> ArchivedObservation:
    variable = _VARIABLES[row["variable"]]
    if variable.unit != row["unit"]:
        raise ArchiveError(
            "An archived unit is incompatible with this version of Habiwise."
        )
    interval = None
    stored_interval = cast(_StoredInterval | None, json.loads(row["interval"]))
    if stored_interval is not None:
        start, end, duration = stored_interval
        interval = MeasurementInterval(
            datetime.fromisoformat(start) if start is not None else None,
            datetime.fromisoformat(end) if end is not None else None,
            timedelta(microseconds=duration) if duration is not None else None,
        )
    content = cast(_ObservationBody, json.loads(row["content"]))
    last_import = None
    last_available = datetime.fromisoformat(row["last_available"])
    retrieved_at: datetime | None = (
        _optional_timestamp(row["retrieved_at"]) or last_available
    )
    if row["import_id"] is not None:
        retrieved_at = _optional_timestamp(row["acquired_at"])
        ticks = row["reported_ticks"]
        last_import = HistoricalImport(
            HistoricalChunk(
                row["source"],
                row["dataset_version"],
                station,
                datetime.fromisoformat(row["start_at"]),
                datetime.fromisoformat(row["end_at"]),
                tuple(json.loads(row["parameters"])),
            ),
            row["fingerprint"],
            retrieved_at,
            _optional_timestamp(row["published_at"]),
            last_available,
            row["acquisition_kind"],
            tuple(datetime.fromisoformat(tick) for tick in json.loads(ticks))
            if ticks is not None
            else None,
        )
    observation = WeatherObservation(
        station=station,
        variable=variable,
        value=cast(int | float | None, _decode_scalar(content["value"])),
        valid_at=datetime.fromisoformat(row["valid_at"]),
        retrieved_at=retrieved_at,
        interval=interval,
        aggregation=ObservationAggregation(row["aggregation"]),
        quality=ObservationQuality(content["quality"]),
        provider_quality_flags=tuple(
            (name, _decode_scalar(flag)) for name, flag in content["flags"]
        ),
    )
    metadata = None
    if row["station_retrieved_at"] is not None:
        metadata = ArchivedStationMetadata(
            _decode_station(station, row["metadata"]),
            datetime.fromisoformat(row["station_retrieved_at"]),
        )
    source_record = None
    if row["source_uuid"]:
        source_record = HistoricalSourceRecord(
            row["source_uuid"],
            observation.valid_at,
            datetime.fromisoformat(row["source_received"]),
            datetime.fromisoformat(row["source_updated"]),
            row["latitude"],
            row["longitude"],
            row["altitude"],
        )
    return ArchivedObservation(
        observation,
        _optional_timestamp(row["first_retrieved"]),
        metadata,
        _optional_timestamp(row["first_imported"]),
        last_import,
        source_record,
        datetime.fromisoformat(row["first_available"]),
        last_available,
    )


def _optional_timestamp(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def _check_page(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ArchiveError(f"Choose a page size from 1 to {MAX_PAGE_SIZE}.")
    if type(offset) is not int or not 0 <= offset < 2**63:
        raise ArchiveError("Choose a non-negative SQLite page offset.")


def _check_schema(connection: sqlite3.Connection, *, create: bool) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    app_id = connection.execute("PRAGMA application_id").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise ArchiveError(
            "The archive schema is newer. Open it with a newer Habiwise."
        )
    if app_id == _APPLICATION_ID and version == SCHEMA_VERSION:
        current = connection.execute("""
            SELECT EXISTS (SELECT 1 FROM sqlite_schema
                           WHERE type = 'table' AND name = 'historical_source_records')
               AND EXISTS (SELECT 1 FROM pragma_table_info('observations')
                           WHERE name = 'source_uuid')
               AND EXISTS (SELECT 1 FROM pragma_table_info('historical_imports')
                           WHERE name = 'reported_ticks')
               AND EXISTS (SELECT 1 FROM pragma_table_info('observation_retrievals')
                           WHERE name = 'retrieved_at')
               AND (SELECT COUNT(*) FROM sqlite_schema WHERE type = 'table'
                    AND name IN ('refresh_sources', 'refresh_scopes',
                                 'notification_sessions', 'notification_events',
                                 'notification_work', 'notification_event_work',
                                 'recovery_scopes', 'collection_state')) = 8
               AND EXISTS (SELECT 1 FROM pragma_table_info('notification_work')
                           WHERE name = 'recovery_count')
               AND EXISTS (SELECT 1 FROM pragma_table_info('notification_sessions')
                           WHERE name = 'hold_until')
               AND EXISTS (SELECT 1 FROM sqlite_schema WHERE name = 'historical_imports'
                           AND sql LIKE '%''recovery''%')
               AND EXISTS (SELECT 1 FROM sqlite_schema WHERE name = 'notification_work'
                           AND sql LIKE '%''reconciliation''%')
               AND EXISTS (SELECT 1 FROM sqlite_schema
                           WHERE name = 'historical_import_snapshots')
        """).fetchone()[0]
        if not current:
            raise ArchiveError(
                "This archive belongs to an earlier development schema. Preserve it "
                "and initialize a fresh archive using a different path."
            )
        return
    if (
        create
        and version == 0
        and app_id == 0
        and connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is None
    ):
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return
    raise ArchiveError(
        "Unsupported archive schema. Use a Habiwise archive with a compatible schema."
    )


class ObservationArchive:
    """Open short-lived local connections and write each batch atomically."""

    def __init__(self, path: str | Path = DEFAULT_ARCHIVE_PATH) -> None:
        if "\0" in str(path):
            raise ArchiveError("Use a valid local archive path.")
        try:
            self.path = Path(path).absolute()
        except OSError:
            raise ArchiveError(
                "The archive path is unavailable. Use an accessible local path."
            ) from None

    @contextmanager
    def _connect(
        self,
        *,
        write: bool = False,
        create: bool = False,
        operation: Operation | None = None,
        boundary: str = "",
        owns: tuple[object, ...] | None = None,
        grants: list[tuple[object, ...]] | None = None,
    ) -> Iterator[sqlite3.Connection]:
        """Open one transaction. Every durable write names the operation it is.

        The active clock guard authorizes the operation with evidence read inside
        this same write transaction, so no other process can change that evidence
        between the check and the mutation. A refusal rolls the transaction back.
        The guard is asked again just before the commit, so a clock that lost
        trust while the transaction ran cannot commit a time-dependent change.

        `owns` names the reservation, claim or hold that a settlement settles:
        after trust is lost only an invocation's own records may be settled.
        `grants` collects the records this transaction creates; they become the
        invocation's own only once the transaction has committed.
        """
        if write and not create and operation is None:
            raise RuntimeError("A write transaction must name its time operation.")
        mode = "rwc" if create else "rw" if write else "ro"
        try:
            if create:
                self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with closing(
                sqlite3.connect(
                    f"{self.path.as_uri()}?mode={mode}",
                    uri=True,
                    timeout=5,
                    isolation_level=None,
                )
            ) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                with connection:
                    connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    _check_schema(connection, create=create)
                    admitted: tuple[TimeGuard, Evidence] | None = None
                    if write and not create and operation is not None:
                        admitted = _authorize(connection, operation, boundary, owns)
                    yield connection
                    if admitted is not None and operation is not None:
                        admitted[0].verify(operation, admitted[1], boundary)
                if grants:
                    for token in grants:
                        time_integrity.own(token)
        except sqlite3.IntegrityError:
            raise ArchiveError(
                "Archive constraints rejected the batch. No records were written."
            ) from None
        except (sqlite3.Error, OSError) as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise _ArchiveReceiptDeferred("busy") from None
            elif code in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                message = "The file is invalid or damaged. Check the archive or restore a backup."
            else:
                message = "Archive access failed. Check the file, permissions and available space. Create a new archive with init."
            raise ArchiveError(message) from None
        except UnicodeError:
            raise ArchiveError("An archive field contains invalid Unicode.") from None
        except ArchiveError:
            raise
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RecursionError,
        ):
            if write:
                raise
            raise ArchiveError(
                "An archived record is invalid. Check the archive or restore a backup."
            ) from None

    def initialize(self) -> None:
        """Create an empty archive or verify an existing archive."""
        with self._connect(write=True, create=True):
            pass

    def refresh_state(self, scope: RefreshScope, now: datetime) -> RefreshState:
        """Read refresh coordination and usable observations in one snapshot."""
        with self._connect() as db:
            return _refresh_state(db, scope, now)

    def reserve_refresh(
        self,
        scope: RefreshScope,
        now: datetime | Callable[[], datetime],
        policy: RefreshPolicy,
    ) -> RefreshStatus:
        """Atomically check eligibility and commit the attempt before provider I/O."""
        grants: list[tuple[object, ...]] = []
        with self._connect(
            write=True,
            operation=Operation.ACQUIRE,
            boundary="reserve_refresh",
            grants=grants,
        ) as db:
            clock = now
            now = clock() if callable(clock) else clock
            state = _refresh_state(db, scope, now)
            status = plan(scope, state, now, policy)
            if status.decision != "eligible":
                return status
            now = clock() if callable(clock) else clock
            if not _claim_source(db, scope.source, now, policy).reserved:
                return plan(scope, state, now, policy)
            db.execute(
                """
                INSERT INTO refresh_scopes VALUES (?, ?, ?, ?, NULL, 'pending', NULL, 0)
                ON CONFLICT (source, station_id, parameters) DO UPDATE SET
                    attempted_at = excluded.attempted_at, result = 'pending'
                """,
                (*_refresh_key(scope), _timestamp(now)),
            )
            grants.append(("gate", scope.source, _timestamp(now)))
            return replace(status, decision="reserved", reserved_at=now)

    def finish_refresh(
        self,
        scope: RefreshScope,
        attempted_at: datetime,
        completion: RefreshCompletion,
        acquisition: Acquisition | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Commit observations and completion together, fenced by the reservation."""
        try:
            with self._connect(
                write=True,
                operation=Operation.ACQUIRE if acquisition else Operation.SETTLE,
                boundary="finish_refresh",
                owns=("gate", scope.source, _timestamp(attempted_at)),
            ) as db:
                scope_update = db.execute(
                    """
                    UPDATE refresh_scopes SET result = ?,
                        response_at = COALESCE(?, response_at), next_attempt = ?,
                        failures = CASE WHEN ? IS NULL THEN 0 ELSE failures + 1 END
                    WHERE source = ? AND station_id = ? AND parameters = ?
                        AND attempted_at = ? AND result = 'pending'
                    """,
                    (
                        completion.result,
                        _optional_timestamp_key(completion.response_at),
                        _optional_timestamp_key(completion.next_scope_attempt),
                        _optional_timestamp_key(completion.next_scope_attempt),
                        *_refresh_key(scope),
                        _timestamp(attempted_at),
                    ),
                )
                if scope_update.rowcount != 1:
                    raise ArchiveError("The refresh reservation was superseded.")
                _release_source(db, scope.source, attempted_at, completion)
                if acquisition is not None and acquisition.observations:
                    _record_refresh_observations(db, scope, acquisition, clock)
        except ArchiveError as error:
            raise RefreshWriteError(str(error)) from None

    def source_gate(self, source: str, now: datetime) -> GateStatus:
        """Read the shared request gate for a source without claiming it."""
        with self._connect() as db:
            return gate_status(_source_gate(db, source), now)

    def reserve_source(
        self, source: str, now: datetime | Callable[[], datetime], policy: RefreshPolicy
    ) -> GateStatus:
        """Claim the shared source gate for a request outside refresh scope state."""
        grants: list[tuple[object, ...]] = []
        with self._connect(
            write=True,
            operation=Operation.ACQUIRE,
            boundary="reserve_source",
            grants=grants,
        ) as db:
            status = _claim_source(db, source, now() if callable(now) else now, policy)
            if status.reserved and status.attempted_at is not None:
                grants.append(("gate", source, _timestamp(status.attempted_at)))
            return status

    def release_source(
        self, source: str, attempted_at: datetime, completion: RefreshCompletion
    ) -> None:
        """Record a request outcome for a source claim, fenced by its attempt time."""
        with self._connect(
            write=True,
            operation=Operation.SETTLE,
            boundary="release_source",
            owns=("gate", source, _timestamp(attempted_at)),
        ) as db:
            _release_source(db, source, attempted_at, completion)

    def ingest(
        self,
        stations: Iterable[WeatherStation],
        observations: Iterable[WeatherObservation],
        *,
        station_retrieved_at: datetime | None = None,
    ) -> IngestionStats:
        """Write station metadata and observations together or reject the batch."""
        station_time = (
            _timestamp(station_retrieved_at)
            if station_retrieved_at is not None
            else None
        )
        inserted_stations = updated_stations = metadata_versions = 0
        inserted_observations = revisions = unchanged = retrievals = 0
        with self._connect(
            write=True, operation=Operation.ACQUIRE, boundary="ingest"
        ) as db:
            for station in stations:
                if station_time is None:
                    raise ArchiveError(
                        "Supply the retrieval time for station metadata."
                    )
                inserted, updated, new_metadata = _record_station(
                    db, station, station_time
                )
                inserted_stations += inserted
                updated_stations += updated
                metadata_versions += new_metadata
            station_keys: dict[StationIdentity, int] = {}
            for observation in observations:
                if observation.retrieved_at is None:
                    raise ArchiveError(
                        "Supply the retrieval time for live observations."
                    )
                try:
                    _validate_retrieval_time(
                        observation.valid_at, observation.retrieved_at
                    )
                except ValueError as error:
                    raise ArchiveError(str(error)) from None
                identity = observation.station
                if identity not in station_keys:
                    station = db.execute(
                        """
                        SELECT s.id FROM stations AS s WHERE s.provider = ? AND s.station_id = ?
                        AND EXISTS (SELECT 1 FROM station_retrievals WHERE station_key = s.id)
                        """,
                        (identity.provider, identity.station_id),
                    ).fetchone()
                    if station is None:
                        raise ArchiveError(
                            "An observation references an unknown station. Include its metadata and retry."
                        )
                    station_keys[identity] = station["id"]
                inserted, added, recorded = _record_observation(
                    db,
                    station_keys[identity],
                    observation,
                    _timestamp(observation.retrieved_at),
                )
                inserted_observations += inserted
                revisions += added
                unchanged += added == 0
                retrievals += recorded
        return IngestionStats(
            inserted_stations,
            updated_stations,
            metadata_versions,
            inserted_observations,
            revisions,
            unchanged,
            retrievals,
        )

    def completed_chunks(
        self, chunks: Iterable[HistoricalChunk]
    ) -> set[HistoricalChunk]:
        """Find successfully processed scopes, including empty responses."""
        with self._connect() as db:
            return {
                chunk
                for chunk in chunks
                if db.execute(
                    f"SELECT 1 FROM historical_imports WHERE {_HISTORICAL_CHECKPOINT} LIMIT 1",
                    _scope_values(chunk),
                ).fetchone()
                is not None
            }

    def import_chunk(
        self,
        chunk: HistoricalChunk,
        observations: Iterable[WeatherObservation],
        *,
        acquired_at: datetime | None = None,
        published_at: datetime | None = None,
        fingerprint: str | None = None,
        imported_at: datetime | None = None,
        metadata: ArchivedStationMetadata | None = None,
        refresh: bool = False,
        source_claim: tuple[str, datetime] | None = None,
    ) -> IngestionStats | None:
        """Commit a successful historical response and its checkpoint together.

        A source claim releases the shared request gate in the same transaction.
        """
        with self._connect(
            write=True, operation=Operation.ACQUIRE, boundary="import_chunk"
        ) as db:
            if source_claim is not None:
                _release_source(
                    db,
                    *source_claim,
                    RefreshCompletion("stored", "ok", response_at=acquired_at),
                )
            return _import_chunk(
                db,
                chunk,
                observations,
                acquired_at=acquired_at,
                published_at=published_at,
                fingerprint=fingerprint,
                imported_at=imported_at,
                metadata=metadata,
                refresh=refresh,
            )

    def import_source_artifact(
        self,
        chunks: Sequence[HistoricalChunk],
        batches: Callable[
            [frozenset[StationIdentity]], Iterable[Sequence[HistoricalSourceRow]]
        ],
        *,
        fingerprint: str,
        acquired_at: datetime | None = None,
        published_at: datetime | None = None,
    ) -> ArtifactImportStats:
        """Consume bounded batches in one transaction through the verified artifact end."""
        acquired = _timestamp(acquired_at) if acquired_at is not None else None
        published = _timestamp(published_at) if published_at is not None else None
        with self._connect(
            write=True, operation=Operation.ACQUIRE, boundary="import_source_artifact"
        ) as db:
            if acquired is not None and acquired > _timestamp(time_integrity.now()):
                raise ArchiveError("The historical acquisition time is after import.")
            pending = {}
            for chunk in chunks:
                scope = _scope_values(chunk)
                completed = db.execute(
                    f"SELECT 1 FROM historical_imports WHERE {_ARTIFACT_SCOPE} AND fingerprint = ? LIMIT 1",
                    (*scope[:3], *scope[4:], fingerprint),
                ).fetchone()
                if completed is None:
                    _ensure_station(db, chunk.station)
                    key = _station_key(db, chunk.station)
                    assert key is not None
                    pending[chunk.station] = (chunk, key)
            if not pending:
                return ArtifactImportStats(0, 0, 0, 0, 0)
            # Keep receipt keys on disk until the stream has verified its final gzip member.
            db.execute("PRAGMA temp_store = FILE")
            db.execute("""
                CREATE TEMP TABLE pending_artifact_receipts (
                    station_key INTEGER, observation_id INTEGER, content_id INTEGER NOT NULL,
                    PRIMARY KEY (station_key, observation_id)
                ) WITHOUT ROWID
            """)
            inserted = revisions = receipts = duplicates = 0
            latest_valid = ""
            for batch in batches(frozenset(pending)):
                for row in batch:
                    chunk, station_key = pending[row.station]
                    if not chunk.start <= row.record.valid_at < chunk.end:
                        raise ArchiveError(
                            "A source timestamp is outside the selected month."
                        )
                    latest_valid = max(latest_valid, _timestamp(row.record.valid_at))
                    _record_source_row(db, fingerprint, station_key, row.record)
                    for observation in row.observations:
                        if (
                            observation.station != row.station
                            or observation.valid_at != row.record.valid_at
                            or observation.retrieved_at != acquired_at
                            or variable_id(observation.variable) not in chunk.parameters
                        ):
                            raise ArchiveError(
                                "A source observation is outside the import scope."
                            )
                        key, content_id, created = _record_content(
                            db, station_key, observation, row.record.source_uuid
                        )
                        staged = _stage_artifact_receipt(
                            db, station_key, key, content_id, chunk.source, fingerprint
                        )
                        inserted += created
                        duplicates += not staged
            imported = _timestamp(time_integrity.now())
            if latest_valid > (acquired or imported) or (
                acquired is not None and acquired > imported
            ):
                raise ArchiveError("A source timestamp is after acquisition or import.")
            for chunk, station_key in pending.values():
                import_id = _register_import(
                    db, station_key, chunk, fingerprint, acquired, published, imported
                )
                added, recorded = _publish_artifact_receipts(
                    db, station_key, import_id, imported
                )
                revisions += added
                receipts += recorded
                db.execute(
                    "UPDATE historical_imports SET observation_count = ? WHERE id = ?",
                    (recorded, import_id),
                )
        return ArtifactImportStats(
            len(pending), inserted, revisions, receipts, duplicates
        )

    def lightweight_stats(self) -> ArchiveCounts:
        """Count archived records without deriving observation revision runs."""
        with self._connect() as db:
            row = db.execute(_ARCHIVE_COUNTS).fetchone()
            return ArchiveCounts(schema_version=SCHEMA_VERSION, **dict(row))

    def stats(self) -> ArchiveStats:
        """Count archived records and all chronological observation revision runs."""
        with self._connect() as db:
            row = db.execute(
                _ARCHIVE_COUNTS
                + """,
                       (SELECT COUNT(*) FROM (
                           SELECT content_id,
                                  LAG(content_id) OVER (
                                      PARTITION BY observation_id ORDER BY available_at, receipt_order
                                  ) AS previous_content
                           FROM observation_retrievals
                       ) WHERE content_id IS NOT previous_content) AS observation_revisions
                """
            ).fetchone()
            return ArchiveStats(schema_version=SCHEMA_VERSION, **dict(row))

    def list_stations(
        self, *, limit: int = PAGE_SIZE, offset: int = 0
    ) -> list[WeatherStation]:
        """List current metadata ordered by provider and exact station ID."""
        return [
            station
            for _, station in self._station_entries(
                limit, offset, require_metadata=True
            )
            if station is not None
        ]

    def list_station_entries(
        self, *, limit: int = PAGE_SIZE, offset: int = 0
    ) -> list[tuple[StationIdentity, WeatherStation | None]]:
        """List station identities and their current metadata when known."""
        return self._station_entries(limit, offset, require_metadata=False)

    def _station_entries(
        self, limit: int, offset: int, *, require_metadata: bool
    ) -> list[tuple[StationIdentity, WeatherStation | None]]:
        _check_page(limit, offset)
        join = "JOIN" if require_metadata else "LEFT JOIN"
        with self._connect() as db:
            rows = db.execute(
                f"""
                    SELECT s.provider, s.station_id, m.body
                    FROM stations AS s
                    {join} station_retrievals AS r ON r.station_key = s.id
                        AND r.retrieved_at = (
                            SELECT MAX(retrieved_at) FROM station_retrievals
                            WHERE station_key = s.id
                        )
                    {join} station_metadata AS m ON m.id = r.metadata_id
                    ORDER BY s.provider, s.station_id LIMIT ? OFFSET ?
                    """,
                (limit, offset),
            )
            entries = []
            for row in rows:
                identity = StationIdentity(row["provider"], row["station_id"])
                metadata = (
                    _decode_station(identity, row["body"])
                    if row["body"] is not None
                    else None
                )
                entries.append((identity, metadata))
            return entries

    def station_history(
        self, station: StationIdentity, *, limit: int = PAGE_SIZE, offset: int = 0
    ) -> list[ArchivedStationMetadata]:
        """List metadata retrievals, including receptions of unchanged metadata."""
        _check_page(limit, offset)
        with self._connect() as db:
            return [
                ArchivedStationMetadata(
                    _decode_station(station, row["body"]),
                    datetime.fromisoformat(row["retrieved_at"]),
                )
                for row in db.execute(
                    """
                    SELECT r.retrieved_at, m.body
                    FROM stations AS s
                    JOIN station_retrievals AS r ON r.station_key = s.id
                    JOIN station_metadata AS m ON m.id = r.metadata_id
                    WHERE s.provider = ? AND s.station_id = ?
                    ORDER BY r.retrieved_at LIMIT ? OFFSET ?
                    """,
                    (station.provider, station.station_id, limit, offset),
                )
            ]

    def query_observations(
        self,
        station: StationIdentity,
        *,
        variable: ObservedVariable | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        as_of: datetime | None = None,
        history: bool = False,
        limit: int = PAGE_SIZE,
        offset: int = 0,
    ) -> list[ArchivedObservation]:
        """Return latest revisions or history, with [start, end) and inclusive as_of."""
        _check_page(limit, offset)
        start_key = _timestamp(start) if start is not None else None
        end_key = _timestamp(end) if end is not None else None
        if start_key is not None and end_key is not None and start_key >= end_key:
            raise ArchiveError("The validity range must end after it starts.")
        params: dict[str, str | int] = {
            "provider": station.provider,
            "station_id": station.station_id,
            "limit": limit,
            "offset": offset,
        }
        filters = []
        if start_key is not None:
            filters.append("AND o.valid_at >= :start")
            params["start"] = start_key
        if end_key is not None:
            filters.append("AND o.valid_at < :end")
            params["end"] = end_key
        if variable is not None:
            filters.append("AND o.variable = :variable")
            params["variable"] = variable_id(variable)
        cutoff = ""
        if as_of is not None:
            cutoff = "AND available_at <= :as_of"
            params["as_of"] = _timestamp(as_of)
        eligibility = _HISTORY_RECEIPT if history else _LATEST_RECEIPT
        query = _OBSERVATION_QUERY.format(
            filters=" ".join(filters), eligibility=eligibility.format(cutoff=cutoff)
        )
        with self._connect() as db:
            rows = db.execute(query, params)
            return [_decode_observation(row, station) for row in rows]

    def notification_session(
        self,
        source: str,
        now: datetime,
        *,
        connected: bool | None = None,
        retain_backoff: bool = False,
    ) -> tuple[str, bool]:
        """Return the per-archive client ID and whether a subscription is recorded.

        The ID is created on first use. A connection without a broker session
        clears the recorded subscription, so the receiver subscribes again.
        """
        with self._connect(
            write=True,
            operation=Operation.RECEIVE,
            boundary="notification_session",
            grants=[("connection", source)],
        ) as db:
            stamp = _timestamp(now)
            db.execute(
                """
                INSERT INTO notification_sessions(source, client_id, created_at)
                VALUES (?, ?, ?) ON CONFLICT DO NOTHING
                """,
                (source, str(uuid4()), stamp),
            )
            if connected is not None:
                db.execute(
                    """
                    UPDATE notification_sessions SET connected_at = ?,
                        session_present = ?,
                        subscribed_at = CASE WHEN ? THEN subscribed_at END,
                        gap_since = CASE WHEN ? THEN gap_since
                            ELSE COALESCE(gap_since, connected_at) END,
                        failures = CASE WHEN ? THEN failures ELSE 0 END,
                        hold_until = CASE WHEN ? THEN hold_until END
                    WHERE source = ?
                    """,
                    (
                        stamp,
                        connected,
                        connected,
                        connected,
                        retain_backoff,
                        retain_backoff,
                        source,
                    ),
                )
            row = db.execute(
                "SELECT client_id, subscribed_at FROM notification_sessions WHERE source = ?",
                (source,),
            ).fetchone()
            return row["client_id"], row["subscribed_at"] is not None

    def record_connection_failure(
        self, source: str, now: datetime, kind: str, hold: timedelta, *, failures: int
    ) -> None:
        """Record the supervisor's failure streak and hold further sessions."""
        with self._connect(
            write=True,
            operation=Operation.SETTLE,
            boundary="record_connection_failure",
            owns=("connection", source),
            grants=[("hold", source, _timestamp(now))],
        ) as db:
            db.execute(
                """
                UPDATE notification_sessions SET failed_at = ?, failure_kind = ?,
                    failures = ?, hold_until = ?
                WHERE source = ?
                """,
                (_timestamp(now), kind, failures, _timestamp(now + hold), source),
            )

    def connection_failures(self, source: str) -> int:
        with self._connect() as db:
            row = db.execute(
                "SELECT failures FROM notification_sessions WHERE source = ?", (source,)
            ).fetchone()
            return int(row["failures"]) if row is not None else 0

    def clear_connection_hold(self, source: str, failed_at: datetime) -> None:
        """Clear a recovered session's hold if it has not been replaced."""
        with self._connect(
            write=True,
            operation=Operation.SETTLE,
            boundary="clear_connection_hold",
            owns=("hold", source, _timestamp(failed_at)),
        ) as db:
            db.execute(
                """
                UPDATE notification_sessions SET failures = 0, hold_until = NULL
                WHERE source = ? AND failed_at = ?
                """,
                (source, _timestamp(failed_at)),
            )

    def record_subscription(self, source: str, now: datetime) -> None:
        with self._connect(
            write=True, operation=Operation.RECEIVE, boundary="record_subscription"
        ) as db:
            db.execute(
                "UPDATE notification_sessions SET subscribed_at = ? WHERE source = ?",
                (_timestamp(now), source),
            )

    def record_rejection(self, source: str, now: datetime) -> None:
        """Count a malformed delivery durably without storing its payload."""
        with self._connect(
            write=True, operation=Operation.RECEIVE, boundary="record_rejection"
        ) as db:
            db.execute(
                """
                INSERT INTO notification_sessions(source, client_id, created_at, rejected)
                VALUES (?, ?, ?, 1)
                ON CONFLICT (source) DO UPDATE SET rejected = rejected + 1
                """,
                (source, str(uuid4()), _timestamp(now)),
            )

    def record_event(
        self,
        event: ProviderEvent,
        received_at: datetime,
        scopes: Sequence[RefreshScope],
        policy: CollectionPolicy,
    ) -> Receipt:
        """Commit one event and its work in a short transaction before acknowledgement.

        A repeated identity with identical content counts as a duplicate delivery.
        A repeated identity with different content keeps the original and counts a
        conflict. Neither creates work.
        """
        received = _timestamp(received_at)
        content = (
            event.event_type,
            event.filename,
            _timestamp(event.interval_start),
            _timestamp(event.valid_at),
            _optional_timestamp_key(event.event_time),
        )
        with self._connect(
            write=True, operation=Operation.RECEIVE, boundary="record_event"
        ) as db:
            existing = db.execute(
                """
                SELECT id, event_type, filename, interval_start, valid_at, event_time
                FROM notification_events WHERE source = ? AND fingerprint = ?
                """,
                (event.source, event.fingerprint),
            ).fetchone()
            if existing is not None:
                same = tuple(existing)[1:] == content
                db.execute(
                    """
                    UPDATE notification_events SET deliveries = deliveries + ?,
                        conflicts = conflicts + ?,
                        last_delivery_at = MAX(last_delivery_at, ?)
                    WHERE id = ?
                    """,
                    (int(same), int(not same), received, existing["id"]),
                )
                return Receipt("duplicate" if same else "conflict")
            (total,) = db.execute("SELECT COUNT(*) FROM notification_events").fetchone()
            if total >= policy.event_admission_limit:
                # Retention deletes history, so it needs a trusted clock. Without
                # one, capacity is not recovered: the delivery is deferred unacknowledged.
                if _permits(db, Operation.PRUNE):
                    _prune(db, received_at, policy)
                (total,) = db.execute(
                    "SELECT COUNT(*) FROM notification_events"
                ).fetchone()
                if total >= policy.event_admission_limit:
                    raise _ArchiveReceiptDeferred("events")
            (pending,) = db.execute(
                "SELECT COUNT(*) FROM notification_work WHERE state = 'pending'"
            ).fetchone()
            (event_id,) = db.execute(
                """
                INSERT INTO notification_events(
                    source, fingerprint, event_type, filename, interval_start,
                    valid_at, event_time, received_at, last_delivery_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
                """,
                (event.source, event.fingerprint, *content, received, received),
            ).fetchone()
            counts = {"new": 0, "reactivated": 0, "merged": 0, "invalid": 0}
            deadline = _timestamp(received_at + policy.coalesce)
            for scope in scopes:
                kind, work_id, generation = _record_work(
                    db, scope, event, received, deadline
                )
                counts[kind] += 1
                db.execute(
                    "INSERT INTO notification_event_work VALUES (?, ?, ?)",
                    (event_id, work_id, generation),
                )
            if (
                pending + counts["new"] + counts["reactivated"]
                > policy.max_pending_work
            ):
                raise _ArchiveReceiptDeferred("pending-work")
            return Receipt(
                "new",
                counts["new"],
                counts["reactivated"],
                counts["merged"],
                counts["invalid"],
            )

    def claim_work(
        self,
        now: datetime | Callable[[], datetime],
        policy: CollectionPolicy,
        gate_policy: RefreshPolicy,
        *,
        oldest: bool,
        expected_group: str | None = None,
    ) -> ClaimResult:
        """Atomically select the next group, claim the source gate and fence its rows.

        With `expected_group`, the normally selected group must have that
        fingerprint, checked in this transaction before the shared gate is
        touched. A different or missing group reserves nothing, so a stale
        confirmation can neither substitute another group nor bypass priority.
        """
        grants: list[tuple[object, ...]] = []
        with self._connect(
            write=True,
            operation=Operation.ACQUIRE,
            boundary="claim_work",
            grants=grants,
        ) as db:
            clock = now
            now = clock() if callable(clock) else clock
            items = _pending_work(db, policy.max_pending_work)
            groups = plan_groups(items, now, policy)
            due = next_due(items, now)
            if not groups:
                return ClaimResult(
                    "idle" if expected_group is None else "group-unavailable",
                    next_due=due,
                )
            source = groups[0].items[0].source
            streak = _priority_streak(db, source)
            group, served_longest = select_group(groups, streak, policy, oldest=oldest)
            if expected_group is not None and group.fingerprint != expected_group:
                return ClaimResult("group-mismatch", next_due=due)
            now = clock() if callable(clock) else clock
            gate = _claim_source(db, source, now, gate_policy)
            if not gate.reserved:
                return ClaimResult(gate.decision, gate=gate, next_due=due)
            stamp = _timestamp(now)
            # Progress counts reservations only, so early or failed cycles keep it.
            db.execute(
                """
                INSERT INTO collection_state VALUES (?, ?)
                ON CONFLICT (source) DO UPDATE SET priority_streak = excluded.priority_streak
                """,
                (source, 0 if served_longest else streak + 1),
            )
            db.executemany(
                """
                UPDATE notification_work SET claimed_at = ?,
                    claimed_generation = generation, claim_expires = ?
                WHERE id = ? AND state = 'pending'
                """,
                (
                    (stamp, _timestamp(now + gate_policy.reservation_time), item.id)
                    for item in group.items
                ),
            )
            grants.append(("gate", source, stamp))
            return ClaimResult(
                "reserved", Claim(source, now, group, gate), gate, next_due=due
            )

    def finish_work(
        self,
        claim: Claim,
        now: datetime | Callable[[], datetime],
        policy: CollectionPolicy,
        acquisition: TickAcquisition,
        assessment: dict[datetime, str],
    ) -> WorkOutcome:
        """Commit observations, provenance, work outcome and gate release together."""
        group = claim.group
        try:
            with self._connect(
                write=True, operation=Operation.ACQUIRE, boundary="finish_work"
            ) as db:
                _release_source(
                    db,
                    claim.source,
                    claim.attempted_at,
                    RefreshCompletion(
                        "stored", "ok", response_at=acquisition.retrieved_at
                    ),
                )
                rows = _fence_work(db, claim)
                chunk = HistoricalChunk(
                    acquisition.dataset,
                    acquisition.dataset_version,
                    acquisition.station,
                    group.first,
                    group.last + policy.reporting_step,
                    group.parameters,
                )
                if acquisition.station.station_id != group.station_id:
                    raise ArchiveError("The response is outside the claimed work.")
                available_at = now() if callable(now) else now
                _import_chunk(
                    db,
                    chunk,
                    acquisition.observations,
                    acquired_at=acquisition.retrieved_at,
                    published_at=None,
                    fingerprint=None,
                    imported_at=available_at,
                    metadata=None,
                    refresh=True,
                    reported_ticks=acquisition.reported,
                    kind=group.origin,
                )
                ticks = _settle_work(db, claim, rows, available_at, policy, assessment)
                return _outcome(claim, "stored", ticks)
        except _Superseded:
            return _outcome(claim, "superseded", {})
        except ArchiveError:
            pass
        try:
            with self._connect(
                write=True, operation=Operation.ACQUIRE, boundary="finish_work"
            ) as db:
                _release_source(
                    db,
                    claim.source,
                    claim.attempted_at,
                    RefreshCompletion(
                        "archive-error", "ok", response_at=acquisition.retrieved_at
                    ),
                )
                rows = _fence_work(db, claim)
                failed = dict.fromkeys(assessment, "archive-error")
                settled_at = now() if callable(now) else now
                ticks = _settle_work(
                    db,
                    claim,
                    rows,
                    settled_at,
                    policy,
                    failed,
                    retry_at=settled_at + policy.persistence_retry,
                )
                return _outcome(claim, "archive-error", ticks)
        except _Superseded:
            return _outcome(claim, "superseded", {})

    def fail_work(
        self,
        claim: Claim,
        now: datetime,
        policy: CollectionPolicy,
        gate_policy: RefreshPolicy,
        failure: AcquisitionFailure,
    ) -> WorkOutcome:
        """Record a provider failure: shared source backoff and bounded work retry."""
        completion = (
            source_failure(failure, claim.gate.gate.failures, now, gate_policy)
            if failure.source_wide
            else RefreshCompletion(failure.reason, "failed")
        )
        try:
            with self._connect(
                write=True,
                operation=Operation.SETTLE,
                boundary="fail_work",
                owns=("gate", claim.source, _timestamp(claim.attempted_at)),
            ) as db:
                _release_source(db, claim.source, claim.attempted_at, completion)
                rows = _fence_work(db, claim)
                failed = {item.valid_at: failure.reason for item in claim.group.items}
                ticks = _settle_work(
                    db,
                    claim,
                    rows,
                    now,
                    policy,
                    failed,
                    retry_at=now if failure.source_wide else now + policy.initial_retry,
                    permanent_scope=failure.permanent_scope,
                )
                return _outcome(claim, failure.reason, ticks)
        except _Superseded:
            return _outcome(claim, "superseded", {})

    def prune_notifications(self, now: datetime, policy: CollectionPolicy) -> int:
        """Delete settled event identities and finished work beyond retention or bound.

        Events with unsettled work and pending work are never pruned.
        """
        with self._connect(
            write=True, operation=Operation.PRUNE, boundary="prune_notifications"
        ) as db:
            return _prune(db, now, policy)

    def plan_recovery(
        self,
        scopes: Sequence[RefreshScope],
        now: datetime,
        policy: RecoveryPolicy,
        collection: CollectionPolicy,
        *,
        session: str | None = None,
        since: datetime | None = None,
        sweep_from: datetime | None = None,
        admit: bool = False,
        clear_unresolved: bool = False,
        repair_future_cursor: bool = False,
    ) -> RecoveryPlan:
        """Find missing ticks and admit bounded recovery work in one transaction.

        Without admit the identical planning runs and is rolled back, so a preview
        reports exactly what an admission would do. Neither touches the provider.
        The notification source, when given, supplies a lost-session continuity gap.
        """
        try:
            with self._connect(
                write=True,
                operation=(
                    Operation.REPAIR
                    if admit and repair_future_cursor
                    else Operation.ADMIT
                    if admit
                    else Operation.PREVIEW
                ),
                boundary="plan_recovery",
            ) as db:
                plan = _plan_recovery(
                    db,
                    scopes,
                    now,
                    policy,
                    collection,
                    session=session,
                    since=since,
                    sweep_from=sweep_from,
                    admit=admit,
                    clear_unresolved=clear_unresolved,
                    repair_future_cursor=repair_future_cursor,
                )
                if not admit:
                    raise _Preview(plan)
                return plan
        except _Preview as preview:
            return preview.plan

    def recovery_progress(self, source: str) -> list[ScopeProgress]:
        """Read durable recovery progress without changing the archive."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM recovery_scopes WHERE source = ? ORDER BY station_id, parameters",
                (source,),
            )
            return [
                ScopeProgress(
                    row["station_id"],
                    tuple(json.loads(row["parameters"])),
                    datetime.fromisoformat(row["coverage_start"]),
                    datetime.fromisoformat(row["scan_cursor"]),
                    (
                        datetime.fromisoformat(row["unresolved_from"]),
                        datetime.fromisoformat(row["unresolved_to"]),
                    )
                    if row["unresolved_from"] is not None
                    else None,
                    (
                        datetime.fromisoformat(row["sweep_cursor"]),
                        datetime.fromisoformat(row["sweep_end"]),
                    )
                    if row["sweep_cursor"] is not None
                    else None,
                    _optional_timestamp(row["scanned_at"]),
                )
                for row in rows
            ]

    def time_evidence(self, now: datetime, step: timedelta = FUTURE_MARGIN) -> Evidence:
        """Read clock evidence without changing the archive.

        This is the startup read. Durable writes read the same evidence again
        inside their own transaction. An absent or unreadable archive has none.
        """
        if not self.path.exists():
            return Evidence()
        try:
            with self._connect() as db:
                return _read_evidence(db, now, step, deep=True)
        except ArchiveError:
            return Evidence()

    def priority_streak(self, source: str) -> int:
        """Consecutive priority claims since the longest-waiting work was last served."""
        with self._connect() as db:
            return _priority_streak(db, source)

    def pending_work(self, limit: int) -> list[WorkItem]:
        """Read pending work by due time without changing the archive."""
        with self._connect() as db:
            return _pending_work(db, limit)

    def recent_work(self, limit: int) -> list[WorkItem]:
        """Read the most recently finished work for status reports."""
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT * FROM notification_work WHERE state <> 'pending'
                ORDER BY finished_at DESC, id DESC LIMIT ?
                """,
                (limit,),
            )
            return [_work_item(row) for row in rows]

    def collection_summary(
        self, source: str, now: datetime, policy: CollectionPolicy
    ) -> CollectionSummary:
        """Count events and work offline in one read snapshot."""
        stamp = _timestamp(now)
        with self._connect() as db:
            events = db.execute(
                f"""
                SELECT COUNT(*) AS events, COALESCE(SUM(deliveries), 0) AS deliveries,
                       COALESCE(SUM(conflicts), 0) AS conflicts,
                       COALESCE(SUM(NOT {_SETTLED}), 0) AS pending
                FROM notification_events AS e
                """
            ).fetchone()
            work = dict(
                db.execute(
                    """
                    SELECT CASE
                        WHEN state <> 'pending' THEN state
                        WHEN claim_expires > :now THEN 'in-progress'
                        WHEN valid_at > :now THEN 'future'
                        WHEN due_at > :now THEN
                            CASE WHEN result IS NULL THEN 'coalescing' ELSE 'retry-wait' END
                        WHEN claim_expires IS NOT NULL THEN 'interrupted'
                        ELSE 'eligible' END AS condition, COUNT(*)
                    FROM notification_work GROUP BY condition
                    """,
                    {"now": stamp},
                ).fetchall()
            )
            due = next_due(_pending_work(db, policy.max_pending_work), now)
            session = db.execute(
                "SELECT * FROM notification_sessions WHERE source = ?", (source,)
            ).fetchone()
            return CollectionSummary(
                events["events"],
                events["pending"],
                events["deliveries"],
                events["conflicts"],
                work,
                due,
                len(_prunable_events(db, now, policy, policy.max_retained_events)),
                SessionInfo(
                    datetime.fromisoformat(session["created_at"]),
                    _optional_timestamp(session["connected_at"]),
                    None
                    if session["session_present"] is None
                    else bool(session["session_present"]),
                    _optional_timestamp(session["subscribed_at"]),
                    session["rejected"],
                    _optional_timestamp(session["gap_since"]),
                    session["failures"],
                    session["failure_kind"],
                    _optional_timestamp(session["failed_at"]),
                    _optional_timestamp(session["hold_until"]),
                )
                if session is not None
                else None,
            )


# Columns that record when the application itself saw something happen. Every
# query reads a small or bounded table, or probes an existing index once per
# station. Deadline columns (holds, leases, due and retry times) are excluded
# because they legitimately lie in the future.
_HAPPENED_AT: tuple[tuple[tuple[str, ...], str], ...] = (
    (("recovery_scopes.scanned_at",), "SELECT MAX(scanned_at) FROM recovery_scopes"),
    (
        ("refresh_sources.attempted_at",),
        "SELECT MAX(attempted_at) FROM refresh_sources",
    ),
    (
        ("refresh_scopes.attempted_at", "refresh_scopes.response_at"),
        "SELECT MAX(attempted_at), MAX(response_at) FROM refresh_scopes",
    ),
    (
        (
            "notification_sessions.created_at",
            "notification_sessions.connected_at",
            "notification_sessions.subscribed_at",
            "notification_sessions.failed_at",
        ),
        """SELECT MAX(created_at), MAX(connected_at), MAX(subscribed_at), MAX(failed_at)
           FROM notification_sessions""",
    ),
    # Bounded by the admission limit. Covers late redelivery of an old event.
    (
        ("notification_events.received_at", "notification_events.last_delivery_at"),
        "SELECT MAX(received_at), MAX(last_delivery_at) FROM notification_events",
    ),
    # Bounded by retention and the pending cap.
    (
        (
            "notification_work.created_at",
            "notification_work.pending_since",
            "notification_work.claimed_at",
            "notification_work.finished_at",
        ),
        """SELECT MAX(created_at), MAX(pending_since), MAX(claimed_at), MAX(finished_at)
           FROM notification_work""",
    ),
    # Availability and retrieval stamps of imports and station metadata, through
    # the (station_key, time) unique index and primary key, one probe per station.
    (
        ("historical_imports.imported_at",),
        """SELECT MAX(m) FROM (SELECT (SELECT MAX(imported_at) FROM historical_imports AS h
               WHERE h.station_key = s.id) AS m FROM stations AS s)""",
    ),
    (
        ("station_retrievals.retrieved_at",),
        """SELECT MAX(m) FROM (SELECT (SELECT MAX(retrieved_at) FROM station_retrievals AS r
               WHERE r.station_key = s.id) AS m FROM stations AS s)""",
    ),
)
# Times a provider named, which no local clock produced. A provider event names
# its validity time. A work row's validity time is provider evidence only when the
# row came from a provider event: published or corrected, or linked to an event
# that is still retained. A recovery or reconciliation row is a tick Habiwise
# generated itself from its own clock, so a clock that ran ahead made rows whose
# validity times are not provider claims and must not outvote the clock.
# (A row that came from an event whose identity was pruned and that recovery has
# since reactivated no longer shows that origin: its provider evidence is then
# older than the retention period, and this is the documented limit.)
_PROVIDER_TIMES = (
    "SELECT MAX(valid_at) FROM notification_events",
    """SELECT MAX(valid_at) FROM notification_work AS w
       WHERE w.motivation IN ('publication', 'correction')
          OR EXISTS (SELECT 1 FROM notification_event_work AS l WHERE l.work_id = w.id)""",
)
# Read once at startup and for time-status, not in every write transaction:
# observation_retrievals has no index that leads with the availability time, so
# its newest stamp needs a scan of the covering primary-key index.
_DEEP: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("observation_retrievals.available_at",),
        "SELECT MAX(available_at) FROM observation_retrievals",
    ),
)


def _read_evidence(
    db: sqlite3.Connection, now: datetime, step: timedelta, *, deep: bool = False
) -> Evidence:
    """Clock evidence as of this connection's snapshot."""
    best: tuple[str, str] | None = None  # (stamp, column) of the latest recorded time
    for columns, query in (*_HAPPENED_AT, *_DEEP) if deep else _HAPPENED_AT:
        for column, value in zip(columns, db.execute(query).fetchone(), strict=True):
            if value is not None and (best is None or value > best[0]):
                best = (value, column)
    provider = [
        value for query in _PROVIDER_TIMES for value in db.execute(query).fetchone()
    ]
    future = tuple(
        FutureScope(
            row["source"],
            row["station_id"],
            row["parameters"],
            datetime.fromisoformat(row["scan_cursor"]),
            row["unresolved_from"] is not None,
        )
        for row in db.execute(
            "SELECT * FROM recovery_scopes WHERE scan_cursor > ? ORDER BY 1, 2, 3",
            (_timestamp(now + step),),
        )
    )
    return Evidence(
        datetime.fromisoformat(best[0]) if best else None,
        max(
            (datetime.fromisoformat(v) for v in provider if v is not None),
            default=None,
        ),
        future,
        best[1] if best else "",
    )


def _authorize(
    db: sqlite3.Connection,
    operation: Operation,
    boundary: str,
    owns: tuple[object, ...] | None = None,
) -> tuple[TimeGuard, Evidence] | None:
    """Ask the active clock guard to authorize this transaction, or raise.

    Skipped without a guard (library use), and for reads and previews, which
    never consume anything durable. Returns the guard and the evidence it
    judged, for the check just before the commit.
    """
    guard = time_integrity.current()
    if guard is None or operation in (Operation.READ, Operation.PREVIEW):
        return None
    evidence = _read_evidence(db, guard.now(), FUTURE_MARGIN)
    guard.authorize(operation, evidence, boundary, owns=owns)
    return guard, evidence


def _permits(db: sqlite3.Connection, operation: Operation) -> bool:
    """Whether the active guard would authorize `operation` here (no exception)."""
    guard = time_integrity.current()
    if guard is None:
        return True
    return guard.assess(_read_evidence(db, guard.now(), FUTURE_MARGIN)).permits(
        operation
    )


class _Preview(Exception):
    """Carries a planned result out of a transaction that must roll back."""

    def __init__(self, plan: RecoveryPlan) -> None:
        super().__init__("preview")
        self.plan = plan


class _Room:
    """Remaining admissions in one planning call."""

    def __init__(self, left: int) -> None:
        self.left = left

    def take(self) -> bool:
        if self.left <= 0:
            return False
        self.left -= 1
        return True


def _plan_recovery(
    db: sqlite3.Connection,
    scopes: Sequence[RefreshScope],
    now: datetime,
    policy: RecoveryPolicy,
    collection: CollectionPolicy,
    *,
    session: str | None,
    since: datetime | None,
    sweep_from: datetime | None,
    admit: bool,
    clear_unresolved: bool,
    repair_future_cursor: bool,
) -> RecoveryPlan:
    end = due_end(now, policy)
    horizon = horizon_start(now, policy)
    if since is not None:
        since = ceil_tick(since, policy.step)
        if since < horizon:
            raise ArchiveError(
                "Choose a recovery start within the automatic recovery horizon."
            )
        since = min(since, end)
    (pending,) = db.execute(
        "SELECT COUNT(*) FROM notification_work WHERE state = 'pending'"
    ).fetchone()
    # Provider notifications keep headroom: recovery never fills the pending cap.
    capacity = max(collection.max_pending_work - policy.pending_headroom - pending, 0)
    room = _Room(min(policy.admit_limit, capacity))
    gap_start = None
    if session is not None and scopes:
        row = db.execute(
            """
            SELECT gap_since FROM notification_sessions
            WHERE source = ? AND connected_at <= ?
            """,
            (session, _timestamp(now)),
        ).fetchone()
        gap = _optional_timestamp(row[0]) if row else None
        if gap is not None:
            gap_start = max(
                floor_tick(gap, policy.step) - policy.sweep_lookback, horizon
            )
            _schedule_gap_sweeps(
                db, {scope.source for scope in scopes}, gap_start, end, horizon
            )
            db.execute(
                "UPDATE notification_sessions SET gap_since = NULL WHERE source = ?",
                (session,),
            )
    if sweep_from is not None:
        sweep_from = max(ceil_tick(sweep_from, policy.step), horizon)
    results = []
    for scope in scopes:
        results.append(
            _plan_scope(
                db,
                scope,
                now,
                policy,
                room,
                end=end,
                horizon=horizon,
                since=since,
                sweep_from=sweep_from,
                clear_unresolved=clear_unresolved,
                repair_future_cursor=repair_future_cursor,
            )
        )
    sweep_start = min(
        (value for value in (gap_start, sweep_from) if value is not None), default=None
    )
    return RecoveryPlan(
        now,
        admit,
        pending,
        min(policy.admit_limit, capacity),
        tuple(results),
        sweep_start,
        end + policy.allowance,
    )


def _schedule_gap_sweeps(
    db: sqlite3.Connection,
    sources: set[str],
    first: datetime,
    end: datetime,
    horizon: datetime,
) -> None:
    """Record the obligation for established scopes before consuming the MQTT gap."""
    low, high = _timestamp(first), _timestamp(end)
    db.executemany(
        """
        UPDATE recovery_scopes
        SET sweep_cursor = MIN(
                MAX(COALESCE(sweep_cursor, :end), :horizon),
                MAX(coverage_start, :start)
            ),
            sweep_end = MAX(COALESCE(sweep_end, :end), :end)
        WHERE source = :source AND MAX(coverage_start, :start) < :end
        """,
        (
            {
                "source": source,
                "start": low,
                "end": high,
                "horizon": _timestamp(horizon),
            }
            for source in sources
        ),
    )


def _covered_ticks(
    db: sqlite3.Connection,
    scope: RefreshScope,
    station_key: int | None,
    first: datetime,
    end: datetime,
) -> set[str]:
    """Ticks with an archived measurement row or a recorded provider response.

    Both reads use indexes: the observation lookup per station and variable, and
    the station's event or recovery snapshots through their reported ticks.
    """
    if station_key is None:
        return set()
    low, high = _timestamp(first), _timestamp(end)
    names = [variable_id(variable) for variable in scope.variables]
    marks = ", ".join("?" * len(names))
    covered = {
        row[0]
        for row in db.execute(
            f"""
            SELECT DISTINCT valid_at FROM observations
            WHERE station_key = ? AND variable IN ({marks}) AND valid_at >= ? AND valid_at < ?
            """,
            (station_key, *names, low, high),
        )
    }
    covered.update(
        row[0]
        for row in db.execute(
            """
            SELECT DISTINCT j.value FROM historical_imports AS h, json_each(h.reported_ticks) AS j
            WHERE h.station_key = ? AND h.acquisition_kind <> 'historical'
                AND h.end_at > ? AND h.start_at < ? AND h.parameters = ?
                AND j.value >= ? AND j.value < ?
            """,
            (station_key, low, high, _json(scope.parameters), low, high),
        )
    )
    return covered


def _scope_work(
    db: sqlite3.Connection, key: tuple[str, str, str], first: datetime, end: datetime
) -> dict[str, sqlite3.Row]:
    rows = db.execute(
        """
        SELECT id, valid_at, state, result, finished_at, recovery_count FROM notification_work
        WHERE source = ? AND station_id = ? AND parameters = ? AND valid_at >= ? AND valid_at < ?
        """,
        (*key, _timestamp(first), _timestamp(end)),
    )
    return {row["valid_at"]: row for row in rows}


def _insert_recovery_work(
    db: sqlite3.Connection,
    key: tuple[str, str, str],
    tick: datetime,
    motivation: str,
    stamp: str,
) -> None:
    db.execute(
        """
        INSERT INTO notification_work(
            source, station_id, parameters, valid_at, state, motivation, generation,
            settled_generation, created_at, pending_since, due_at, attempts
        ) VALUES (?, ?, ?, ?, 'pending', ?, 1, 0, ?, ?, ?, 0)
        """,
        (*key, _timestamp(tick), motivation, stamp, stamp, stamp),
    )


def _reactivate(
    db: sqlite3.Connection, work_id: int, motivation: str, stamp: str
) -> None:
    db.execute(
        """
        UPDATE notification_work SET state = 'pending', generation = generation + 1,
            motivation = ?, pending_since = ?, due_at = ?, attempts = 0, result = NULL,
            finished_at = NULL, recovery_count = recovery_count + 1
        WHERE id = ? AND state IN ('completed', 'incomplete')
        """,
        (motivation, stamp, stamp, work_id),
    )


_MAX_RANGES = 20


def _revisit_cooldown(
    policy: RecoveryPolicy, state: str, result: str | None
) -> timedelta:
    if state == "incomplete":
        return policy.incomplete_cooldown
    if result == "partial":
        return policy.partial_cooldown
    return timedelta()


def _plan_scope(
    db: sqlite3.Connection,
    scope: RefreshScope,
    now: datetime,
    policy: RecoveryPolicy,
    room: _Room,
    *,
    end: datetime,
    horizon: datetime,
    since: datetime | None,
    sweep_from: datetime | None,
    clear_unresolved: bool,
    repair_future_cursor: bool,
) -> ScopeRecovery:
    key = _refresh_key(scope)
    stamp = _timestamp(now)
    row = db.execute(
        "SELECT * FROM recovery_scopes WHERE source = ? AND station_id = ? AND parameters = ?",
        key,
    ).fetchone()
    restamped = 0
    unresolved: tuple[datetime, datetime] | None = None
    sweep: tuple[datetime, datetime] | None = None
    if row is None:
        # A new selection starts collecting now, or at an explicit bounded start.
        coverage = cursor = since if since is not None else end
    else:
        coverage = datetime.fromisoformat(row["coverage_start"])
        cursor = datetime.fromisoformat(row["scan_cursor"])
        if row["unresolved_from"] is not None:
            unresolved = (
                datetime.fromisoformat(row["unresolved_from"]),
                datetime.fromisoformat(row["unresolved_to"]),
            )
        if row["sweep_cursor"] is not None:
            first = max(
                horizon,
                ceil_tick(datetime.fromisoformat(row["sweep_cursor"]), policy.step),
            )
            sweep_end = datetime.fromisoformat(row["sweep_end"])
            if first < sweep_end:
                sweep = (first, sweep_end)
        if since is not None and since < coverage:
            coverage, cursor = since, min(cursor, since)
    if row is not None and cursor > now + FUTURE_MARGIN:
        # The scope claims to have scanned ahead of the clock. Whatever advanced
        # it, ticks between the real present and that cursor were never examined,
        # and a corrected clock does not make them examined. Hold the scope.
        if not repair_future_cursor:
            return ScopeRecovery(
                scope.station.station_id,
                scope.parameters,
                False,
                coverage,
                cursor,
                cursor,
                unresolved=unresolved,
                future_cursor=cursor,
            )
        # Explicit, bounded and non-destructive: only the scan pointer moves, back
        # to the start of claimed coverage. Observations, provenance and recorded
        # unresolved ranges stay. Anything older than the horizon becomes an
        # unresolved range below, never a coverage claim.
        coverage = min(coverage, end)
        cursor = coverage
        clear_unresolved = False  # one explicit decision at a time
        restamped = _restamp_future_work(db, key, now)
    cursor_before = cursor
    if clear_unresolved:
        unresolved = None
    if cursor < horizon:
        # Older ticks are outside automatic recovery: remember the range, never claim it.
        unresolved = (
            min(unresolved[0], cursor) if unresolved else cursor,
            max(unresolved[1], horizon) if unresolved else horizon,
        )
        cursor = horizon
    station_key = _station_key(db, scope.station)
    # Missing ticks: due, on the grid, with no archived measurement or response.
    window_end = max(cursor, min(end, cursor + policy.step * policy.scan_ticks))
    expected = ticks(cursor, window_end, policy.step)
    covered = _covered_ticks(db, scope, station_key, cursor, window_end)
    missing = [tick for tick in expected if _timestamp(tick) not in covered]
    works = _scope_work(db, key, cursor, window_end)
    counts = dict.fromkeys(
        ("new", "pending", "settled", "incomplete", "invalid", "deferred"), 0
    )
    cursor_after = window_end
    for index, tick in enumerate(missing):
        work = works.get(_timestamp(tick))
        if work is None:
            if not room.take():
                counts["deferred"] = len(missing) - index
                cursor_after = tick
                break
            _insert_recovery_work(db, key, tick, "recovery", stamp)
            counts["new"] += 1
        else:
            label = {"pending": "pending", "completed": "settled"}.get(
                work["state"], work["state"]
            )
            counts[label] += 1
    if sweep_from is not None:
        low = max(sweep_from, coverage)
        if low < end:
            sweep = (min(sweep[0], low), max(sweep[1], end)) if sweep else (low, end)
    reconciled = limited = 0
    sweep_remaining = 0
    if sweep is not None:
        first, sweep_end = sweep
        stop = max(first, min(end, sweep_end, first + policy.step * policy.scan_ticks))
        swept = ticks(first, stop, policy.step)
        existing = _scope_work(db, key, first, stop)
        archived = _covered_ticks(db, scope, station_key, first, stop)
        resume = stop
        for tick in swept:
            work = existing.get(_timestamp(tick))
            if work is None and _timestamp(tick) in archived:
                if not room.take():
                    resume = tick
                    break
                _insert_recovery_work(db, key, tick, "reconciliation", stamp)
                reconciled += 1
            elif work is not None and work["state"] in ("completed", "incomplete"):
                cooldown = _revisit_cooldown(policy, work["state"], work["result"])
                if work["recovery_count"] >= policy.max_revisits:
                    limited += 1
                elif (
                    cooldown
                    and datetime.fromisoformat(work["finished_at"]) + cooldown > now
                ):
                    continue  # The ordinary revisit pass will consider it after cooldown.
                elif not room.take():
                    resume = tick
                    break
                else:
                    motivation = (
                        "recovery"
                        if work["state"] == "incomplete"
                        else "reconciliation"
                    )
                    _reactivate(db, work["id"], motivation, stamp)
                    reconciled += 1
        sweep = (resume, sweep_end) if resume < sweep_end else None
        sweep_remaining = (sweep_end - resume) // policy.step if sweep else 0
    # Temporarily absent or partial ticks are requested again only after a cooldown and a cap.
    revisited = _revisit(db, key, now, policy, room, horizon, stamp)
    summary = db.execute(
        """
        SELECT state, result, COUNT(*) AS n, MIN(finished_at) AS oldest
        FROM notification_work
        WHERE source = ? AND station_id = ? AND parameters = ? AND valid_at >= ?
            AND recovery_count < ? AND state IN ('completed', 'incomplete')
        GROUP BY state, result
        """,
        (*key, _timestamp(horizon), policy.max_revisits),
    ).fetchall()
    next_revisit = min(
        (
            datetime.fromisoformat(item["oldest"])
            + _revisit_cooldown(policy, item["state"], item["result"])
            for item in summary
            if item["state"] == "incomplete" or item["result"] == "partial"
        ),
        default=None,
    )
    states = dict(
        db.execute(
            """
            SELECT CASE WHEN state = 'completed' THEN COALESCE(result, state) ELSE state END, COUNT(*)
            FROM notification_work
            WHERE source = ? AND station_id = ? AND parameters = ? AND valid_at >= ?
            GROUP BY 1
            """,
            (*key, _timestamp(horizon)),
        ).fetchall()
    )
    stored = (
        _timestamp(coverage),
        _timestamp(cursor_after),
        _optional_timestamp_key(unresolved[0]) if unresolved else None,
        _optional_timestamp_key(unresolved[1]) if unresolved else None,
        _optional_timestamp_key(sweep[0]) if sweep else None,
        _optional_timestamp_key(sweep[1]) if sweep else None,
    )
    current = (
        None
        if row is None
        else (
            row["coverage_start"],
            row["scan_cursor"],
            row["unresolved_from"],
            row["unresolved_to"],
            row["sweep_cursor"],
            row["sweep_end"],
        )
    )
    if stored != current:  # an idle call writes nothing
        db.execute(
            """
            INSERT INTO recovery_scopes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (source, station_id, parameters) DO UPDATE SET
                coverage_start = excluded.coverage_start, scan_cursor = excluded.scan_cursor,
                unresolved_from = excluded.unresolved_from, unresolved_to = excluded.unresolved_to,
                sweep_cursor = excluded.sweep_cursor, sweep_end = excluded.sweep_end,
                scanned_at = excluded.scanned_at
            """,
            (*key, *stored, stamp),
        )
    return ScopeRecovery(
        scope.station.station_id,
        scope.parameters,
        row is None,
        coverage,
        cursor_before,
        cursor_after,
        len(expected),
        len(missing),
        counts["new"],
        counts["pending"],
        counts["settled"],
        counts["incomplete"],
        counts["invalid"],
        counts["deferred"],
        revisited,
        reconciled,
        sweep_remaining,
        limited,
        states.get("partial", 0),
        states.get("incomplete", 0),
        states.get("invalid", 0),
        unresolved,
        tuple(ranges(missing, policy.step)[:_MAX_RANGES]),
        next_revisit,
        restamped=restamped,
    )


def _restamp_future_work(
    db: sqlite3.Connection, key: tuple[str, str, str], now: datetime
) -> int:
    """Return poisoned recovery placeholders to honest planning times.

    A clock that ran ahead leaves pending recovery rows whose creation, waiting
    and due times lie in the future. Those times are local planning stamps, not
    provider evidence, yet they hold recorded history ahead of the real clock
    and defer the rows until the stamp is reached. Only rows that carry no
    history are touched: pending, never claimed, never attempted and not
    derived from a provider event. Their identity (the tick), generation and
    motivation stay, so deduplication and revisit rules are unchanged, and a
    row for a tick that is not yet due still waits for that tick. Nothing is
    deleted, and rows with any attempt or provider link are left as they are.
    """
    limit, stamp = _timestamp(now + FUTURE_MARGIN), _timestamp(now)
    return db.execute(
        """
        UPDATE notification_work SET created_at = MIN(created_at, :now),
            pending_since = MIN(pending_since, :now), due_at = MIN(due_at, :now)
        WHERE source = :source AND station_id = :station AND parameters = :parameters
            AND state = 'pending' AND attempts = 0 AND claimed_at IS NULL
            AND motivation IN ('recovery', 'reconciliation')
            AND (created_at > :limit OR pending_since > :limit OR due_at > :limit)
            AND NOT EXISTS (
                SELECT 1 FROM notification_event_work AS l
                WHERE l.work_id = notification_work.id
            )
        """,
        {
            "now": stamp,
            "limit": limit,
            "source": key[0],
            "station": key[1],
            "parameters": key[2],
        },
    ).rowcount


def _revisit(
    db: sqlite3.Connection,
    key: tuple[str, str, str],
    now: datetime,
    policy: RecoveryPolicy,
    room: _Room,
    horizon: datetime,
    stamp: str,
) -> int:
    """Reactivate cooled incomplete and partial ticks, oldest result first, within the cap."""
    rows = db.execute(
        """
        SELECT id, state FROM notification_work
        WHERE source = ? AND station_id = ? AND parameters = ? AND valid_at >= ?
            AND recovery_count < ? AND (
                (state = 'incomplete' AND finished_at <= ?)
                OR (state = 'completed' AND result = 'partial' AND finished_at <= ?)
            )
        ORDER BY finished_at, id LIMIT ?
        """,
        (
            *key,
            _timestamp(horizon),
            policy.max_revisits,
            _timestamp(now - policy.incomplete_cooldown),
            _timestamp(now - policy.partial_cooldown),
            max(room.left, 0),
        ),
    ).fetchall()
    count = 0
    for row in rows:
        if not room.take():
            break
        _reactivate(
            db,
            row["id"],
            "recovery" if row["state"] == "incomplete" else "reconciliation",
            stamp,
        )
        count += 1
    return count


def _priority_streak(db: sqlite3.Connection, source: str) -> int:
    row = db.execute(
        "SELECT priority_streak FROM collection_state WHERE source = ?", (source,)
    ).fetchone()
    return int(row[0]) if row is not None else 0


class _Superseded(ArchiveError):
    """A later claim took over the reservation, so this attempt cannot publish."""


# An event is settled when every work item it created has reached a terminal
# outcome for the generation the event contributed.
_SETTLED = """NOT EXISTS (
    SELECT 1 FROM notification_event_work AS l
    JOIN notification_work AS w ON w.id = l.work_id
    WHERE l.event_id = e.id AND l.generation > w.settled_generation
)"""


def _record_work(
    db: sqlite3.Connection,
    scope: RefreshScope,
    event: ProviderEvent,
    received: str,
    deadline: str,
) -> tuple[str, int, int]:
    key = (*_refresh_key(scope), _timestamp(event.valid_at))
    row = db.execute(
        """
        SELECT id, state, generation FROM notification_work
        WHERE source = ? AND station_id = ? AND parameters = ? AND valid_at = ?
        """,
        key,
    ).fetchone()
    if row is None:
        (work_id,) = db.execute(
            """
            INSERT INTO notification_work(
                source, station_id, parameters, valid_at, state, motivation,
                generation, settled_generation, created_at, pending_since, due_at, attempts
            ) VALUES (?, ?, ?, ?, 'pending', ?, 1, 0, ?, ?, ?, 0) RETURNING id
            """,
            (*key, event.motivation, received, received, deadline),
        ).fetchone()
        return "new", work_id, 1
    if row["state"] == "invalid":
        return "invalid", row["id"], row["generation"]
    if row["state"] == "pending":
        # Only the first receipt newer than the claim establishes the follow-up deadline.
        db.execute(
            """
            UPDATE notification_work SET generation = generation + 1,
                motivation = CASE WHEN ? = 'publication'
                        OR motivation IN ('recovery', 'reconciliation') THEN ?
                    ELSE motivation END,
                due_at = CASE WHEN generation = claimed_generation THEN ?
                    WHEN claimed_generation IS NOT NULL THEN due_at
                    ELSE MIN(due_at, ?) END,
                attempts = 0, result = NULL
            WHERE id = ?
            """,
            (
                event.motivation,
                event.motivation,
                deadline,
                deadline,
                row["id"],
            ),
        )
        return "merged", row["id"], row["generation"] + 1
    db.execute(
        """
        UPDATE notification_work SET state = 'pending', generation = generation + 1,
            motivation = ?, pending_since = ?, due_at = ?, attempts = 0,
            result = NULL, finished_at = NULL
        WHERE id = ?
        """,
        (event.motivation, received, deadline, row["id"]),
    )
    return "reactivated", row["id"], row["generation"] + 1


def _work_item(row: sqlite3.Row) -> WorkItem:
    return WorkItem(
        row["id"],
        row["source"],
        row["station_id"],
        tuple(json.loads(row["parameters"])),
        datetime.fromisoformat(row["valid_at"]),
        row["state"],
        row["motivation"],
        row["generation"],
        row["settled_generation"],
        datetime.fromisoformat(row["pending_since"]),
        datetime.fromisoformat(row["due_at"]),
        row["attempts"],
        row["result"],
        _optional_timestamp(row["claim_expires"]),
        _optional_timestamp(row["finished_at"]),
        row["recovery_count"],
    )


def _pending_work(db: sqlite3.Connection, limit: int) -> list[WorkItem]:
    rows = db.execute(
        "SELECT * FROM notification_work WHERE state = 'pending' ORDER BY due_at LIMIT ?",
        (limit,),
    )
    return [_work_item(row) for row in rows]


def _fence_work(db: sqlite3.Connection, claim: Claim) -> dict[int, sqlite3.Row]:
    stamp = _timestamp(claim.attempted_at)
    rows = {}
    for item in claim.group.items:
        row = db.execute(
            """
            SELECT id, generation, claimed_generation, attempts FROM notification_work
            WHERE id = ? AND state = 'pending' AND claimed_at = ?
            """,
            (item.id, stamp),
        ).fetchone()
        if row is None:
            raise _Superseded("The work reservation was superseded.")
        rows[item.id] = row
    return rows


def _settle_work(
    db: sqlite3.Connection,
    claim: Claim,
    rows: dict[int, sqlite3.Row],
    now: datetime,
    policy: CollectionPolicy,
    assessment: dict[datetime, str],
    *,
    retry_at: datetime | None = None,
    permanent_scope: bool = False,
) -> dict[str, int]:
    """Apply tick outcomes. A newer generation keeps its item pending."""
    counts: dict[str, int] = {}
    stamp = _timestamp(now)
    for item in claim.group.items:
        row = rows[item.id]
        claimed = row["claimed_generation"]
        advanced = row["generation"] != claimed
        tick = assessment[item.valid_at]
        processed = tick in ("complete", "partial")
        missing = tick == "not-yet-available"
        attempts = 0 if advanced else row["attempts"] + missing
        if advanced:
            state, label, due = "pending", "updated", None
        elif processed:
            state, label, due = "completed", tick, None
        elif permanent_scope:
            state, label, due = "invalid", "invalid", None
        elif missing and attempts >= policy.max_attempts:
            state, label, due = "incomplete", "incomplete", None
        else:
            state, label = "pending", "retry"
            due = _timestamp(retry_at or now + policy.retry_delay(attempts))
        settled = (
            claimed if processed or permanent_scope or state == "incomplete" else None
        )
        db.execute(
            """
            UPDATE notification_work SET state = ?, attempts = ?, result = ?,
                due_at = COALESCE(?, due_at),
                settled_generation = MAX(settled_generation, COALESCE(?, 0)),
                finished_at = CASE WHEN ? = 'pending' THEN NULL ELSE ? END,
                claimed_at = NULL, claimed_generation = NULL, claim_expires = NULL
            WHERE id = ?
            """,
            (
                state,
                attempts,
                None if advanced else tick,
                due,
                settled,
                state,
                stamp,
                item.id,
            ),
        )
        counts[label] = counts.get(label, 0) + 1
    return counts


def _outcome(claim: Claim, result: str, ticks: dict[str, int]) -> WorkOutcome:
    group = claim.group
    return WorkOutcome(
        group.station_id, group.first, group.last, group.priority, result, ticks
    )


def _prunable_events(
    db: sqlite3.Connection, now: datetime, policy: CollectionPolicy, limit: int
) -> list[int]:
    cutoff = _timestamp(now - policy.retention)
    expired = [
        row[0]
        for row in db.execute(
            f"""
            SELECT e.id FROM notification_events AS e
            WHERE e.received_at < ? AND {_SETTLED}
            ORDER BY e.received_at, e.id LIMIT ?
            """,
            (cutoff, limit),
        )
    ]
    (total,) = db.execute("SELECT COUNT(*) FROM notification_events").fetchone()
    excess = total - len(expired) - policy.max_retained_events
    if excess > 0 and len(expired) < limit:
        expired += [
            row[0]
            for row in db.execute(
                f"""
                SELECT e.id FROM notification_events AS e
                WHERE e.received_at >= ? AND {_SETTLED}
                ORDER BY e.received_at, e.id LIMIT ?
                """,
                (cutoff, min(excess, limit - len(expired))),
            )
        ]
    return expired


def _prune(db: sqlite3.Connection, now: datetime, policy: CollectionPolicy) -> int:
    events = _prunable_events(db, now, policy, policy.prune_batch)
    db.executemany(
        "DELETE FROM notification_events WHERE id = ?", ((key,) for key in events)
    )
    work = db.execute(
        """
        DELETE FROM notification_work WHERE id IN (
            SELECT id FROM notification_work AS w
            WHERE state <> 'pending' AND finished_at < ?
                AND NOT EXISTS (
                    SELECT 1 FROM notification_event_work WHERE work_id = w.id
                )
            LIMIT ?
        )
        """,
        (_timestamp(now - policy.retention), policy.prune_batch),
    ).rowcount
    return len(events) + work


def _refresh_key(scope: RefreshScope) -> tuple[str, str, str]:
    return scope.source, scope.station.station_id, _json(scope.parameters)


def _optional_timestamp_key(value: datetime | None) -> str | None:
    return _timestamp(value) if value is not None else None


def _refresh_state(
    db: sqlite3.Connection, scope: RefreshScope, now: datetime
) -> RefreshState:
    source = db.execute(
        "SELECT * FROM refresh_sources WHERE source = ?", (scope.source,)
    ).fetchone()
    scope_row = db.execute(
        """
        SELECT * FROM refresh_scopes WHERE source = ? AND station_id = ? AND parameters = ?
        """,
        _refresh_key(scope),
    ).fetchone()
    (last_attempt,) = db.execute(
        "SELECT MAX(attempted_at) FROM refresh_scopes WHERE source = ? AND station_id = ?",
        (scope.source, scope.station.station_id),
    ).fetchone()
    station_key = _station_key(db, scope.station)
    cutoff = _timestamp(now)
    readings = []
    for variable in scope.variables:
        row = db.execute(
            """
            SELECT o.valid_at, r.available_at FROM observations AS o
            JOIN observation_retrievals AS r ON r.observation_id = o.id
                AND (r.available_at, r.receipt_order) = (
                    SELECT available_at, receipt_order FROM observation_retrievals
                    WHERE observation_id = o.id AND available_at <= :cutoff
                    ORDER BY available_at DESC, receipt_order DESC LIMIT 1
                )
            JOIN observation_content AS c ON c.id = r.content_id
            WHERE o.station_key = :station AND o.valid_at <= :cutoff AND o.variable = :variable
                AND (json_type(c.body, '$.value') IN ('real', 'integer')
                     OR json_type(c.body, '$.value.int') = 'text')
                AND json_extract(c.body, '$.quality') NOT IN ('missing', 'invalid', 'suspect')
            ORDER BY o.valid_at DESC, r.available_at DESC LIMIT 1
            """,
            {
                "station": station_key,
                "cutoff": cutoff,
                "variable": variable_id(variable),
            },
        ).fetchone()
        readings.append(
            LocalReading(datetime.fromisoformat(row[0]), datetime.fromisoformat(row[1]))
            if row is not None
            else None
        )
    return RefreshState(
        tuple(readings),
        last_station_attempt=_optional_timestamp(last_attempt),
        last_attempt=_optional_timestamp(scope_row["attempted_at"])
        if scope_row
        else None,
        last_response=_optional_timestamp(scope_row["response_at"])
        if scope_row
        else None,
        result=scope_row["result"] if scope_row else "never",
        scope_next=_optional_timestamp(scope_row["next_attempt"])
        if scope_row
        else None,
        scope_failures=scope_row["failures"] if scope_row else 0,
        source_attempt=_optional_timestamp(source["attempted_at"]) if source else None,
        source_next=_optional_timestamp(source["next_attempt"]) if source else None,
        source_health=source["health"] if source else "unknown",
        source_failures=source["failures"] if source else 0,
        reserved_until=_optional_timestamp(source["reserved_until"])
        if source
        else None,
    )


def _source_gate(db: sqlite3.Connection, source: str) -> SourceGate:
    row = db.execute(
        "SELECT * FROM refresh_sources WHERE source = ?", (source,)
    ).fetchone()
    if row is None:
        return SourceGate()
    return SourceGate(
        datetime.fromisoformat(row["attempted_at"]),
        datetime.fromisoformat(row["next_attempt"]),
        _optional_timestamp(row["reserved_until"]),
        row["health"],
        row["failures"],
    )


def _claim_source(
    db: sqlite3.Connection, source: str, now: datetime, policy: RefreshPolicy
) -> GateStatus:
    """Claim the shared gate when eligible: spacing, Retry-After, backoff and fencing."""
    status = gate_status(_source_gate(db, source), now)
    if status.decision != "eligible":
        return status
    db.execute(
        """
        INSERT INTO refresh_sources VALUES (?, ?, ?, ?, 'unknown', 0)
        ON CONFLICT (source) DO UPDATE SET attempted_at = excluded.attempted_at,
            next_attempt = excluded.next_attempt, reserved_until = excluded.reserved_until
        """,
        (
            source,
            _timestamp(now),
            _timestamp(now + policy.request_spacing),
            _timestamp(now + policy.reservation_time),
        ),
    )
    return replace(status, decision="reserved", attempted_at=now)


def _release_source(
    db: sqlite3.Connection,
    source: str,
    attempted_at: datetime,
    completion: RefreshCompletion,
) -> None:
    update = db.execute(
        """
        UPDATE refresh_sources SET reserved_until = NULL, health = ?,
            next_attempt = MAX(next_attempt, COALESCE(?, next_attempt)),
            failures = CASE WHEN ? IS NULL THEN 0 ELSE failures + 1 END
        WHERE source = ? AND attempted_at = ? AND reserved_until IS NOT NULL
        """,
        (
            completion.source_health,
            _optional_timestamp_key(completion.next_source_attempt),
            _optional_timestamp_key(completion.next_source_attempt),
            source,
            _timestamp(attempted_at),
        ),
    )
    if update.rowcount != 1:
        raise _Superseded("The request reservation was superseded.")


def _record_refresh_observations(
    db: sqlite3.Connection,
    scope: RefreshScope,
    acquisition: Acquisition,
    clock: Callable[[], datetime] | None,
) -> None:
    retrieved_at = _timestamp(acquisition.retrieved_at)
    station_key = _station_key(db, scope.station)
    metadata = db.execute(
        "SELECT 1 FROM station_retrievals WHERE station_key = ? AND retrieved_at <= ? LIMIT 1",
        (station_key, retrieved_at),
    ).fetchone()
    if metadata is None:
        station = acquisition.station
        if station is None or station.identity != scope.station:
            raise ArchiveError(
                "The refresh returned no metadata for the selected station."
            )
        _record_station(db, station, retrieved_at)
        station_key = _station_key(db, scope.station)
    assert station_key is not None
    available_at = _timestamp(clock() if clock is not None else time_integrity.now())
    for observation in acquisition.observations:
        if (
            observation.station != scope.station
            or observation.variable not in scope.variables
            or observation.retrieved_at != acquisition.retrieved_at
            or observation.valid_at > acquisition.retrieved_at
        ):
            raise ArchiveError("The refresh returned an observation outside its scope.")
        _record_observation(
            db,
            station_key,
            observation,
            available_at,
            provider_retrieved_at=retrieved_at
            if available_at != retrieved_at
            else None,
        )


def _ensure_station(db: sqlite3.Connection, identity: StationIdentity) -> bool:
    return (
        db.execute(
            "INSERT INTO stations(provider, station_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (identity.provider, identity.station_id),
        ).rowcount
        == 1
    )


def _station_key(db: sqlite3.Connection, identity: StationIdentity) -> int | None:
    row = db.execute(
        "SELECT id FROM stations WHERE provider = ? AND station_id = ?",
        (identity.provider, identity.station_id),
    ).fetchone()
    return cast(int, row["id"]) if row is not None else None


def _record_station(
    db: sqlite3.Connection, station: WeatherStation, retrieved_at: str
) -> tuple[bool, bool, bool]:
    inserted = _ensure_station(db, station.identity)
    key = _station_key(db, station.identity)
    assert key is not None
    body = _station_body(station)
    new_metadata = (
        db.execute(
            "INSERT INTO station_metadata(station_key, body) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (key, body),
        ).rowcount
        == 1
    )
    metadata_id = db.execute(
        "SELECT id FROM station_metadata WHERE station_key = ? AND body = ?",
        (key, body),
    ).fetchone()["id"]
    latest = db.execute(
        """
        SELECT retrieved_at, metadata_id FROM station_retrievals WHERE station_key = ?
        ORDER BY retrieved_at DESC LIMIT 1
        """,
        (key,),
    ).fetchone()
    recorded = (
        db.execute(
            """
        INSERT INTO station_retrievals(station_key, retrieved_at, metadata_id)
        VALUES (?, ?, ?) ON CONFLICT DO NOTHING
        """,
            (key, retrieved_at, metadata_id),
        ).rowcount
        == 1
    )
    if not recorded:
        event = db.execute(
            """
            SELECT metadata_id FROM station_retrievals
            WHERE station_key = ? AND retrieved_at = ?
            """,
            (key, retrieved_at),
        ).fetchone()
        if event["metadata_id"] != metadata_id:
            raise ArchiveError(
                "Conflicting station metadata has the same retrieval time."
            )
    updated = (
        latest is not None
        and retrieved_at > latest["retrieved_at"]
        and metadata_id != latest["metadata_id"]
    )
    return inserted, updated, new_metadata


def _record_content(
    db: sqlite3.Connection,
    station_key: int,
    observation: WeatherObservation,
    source_uuid: str = "",
) -> tuple[int, int, bool]:
    logical_key = (
        station_key,
        _timestamp(observation.valid_at),
        variable_id(observation.variable),
        observation.aggregation.value,
        _interval_key(observation.interval),
        source_uuid,
    )
    inserted = (
        db.execute(
            """
        INSERT INTO observations(station_key, valid_at, variable, aggregation, interval, source_uuid, unit)
        VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
        """,
            (*logical_key, observation.unit),
        ).rowcount
        == 1
    )
    logical = db.execute(
        """
        SELECT id, unit FROM observations
        WHERE station_key = ? AND valid_at = ? AND variable = ? AND aggregation = ? AND interval = ?
            AND source_uuid = ?
        """,
        logical_key,
    ).fetchone()
    if observation.unit != logical["unit"]:
        raise ArchiveError(
            "An archived unit is incompatible with this version of Habiwise."
        )
    key = logical["id"]
    content: _ObservationBody = {
        "value": _encode_scalar(observation.value),
        "quality": observation.quality.value,
        "flags": [
            (name, _encode_scalar(flag))
            for name, flag in observation.provider_quality_flags
        ],
    }
    body = _json(content)
    db.execute(
        "INSERT INTO observation_content(body) VALUES (?) ON CONFLICT DO NOTHING",
        (body,),
    )
    content_id = db.execute(
        "SELECT id FROM observation_content WHERE body = ?", (body,)
    ).fetchone()["id"]
    return key, content_id, inserted


def _is_artifact_duplicate(
    db: sqlite3.Connection,
    key: int,
    content_id: int,
    source: str,
    fingerprint: str,
    dataset_version: str | None,
) -> bool:
    existing = db.execute(
        """
        SELECT r.content_id FROM observation_retrievals AS r
        JOIN historical_imports AS h ON h.id = r.import_id
        WHERE r.observation_id = ? AND h.source = ? AND h.fingerprint = ?
            AND h.dataset_version = COALESCE(?, h.dataset_version) LIMIT 1
        """,
        (key, source, fingerprint, dataset_version),
    ).fetchone()
    if existing is None:
        return False
    if existing["content_id"] != content_id:
        raise ArchiveError(
            "Conflicting historical content for the same source artifact."
        )
    return True


def _stage_artifact_receipt(
    db: sqlite3.Connection,
    station_key: int,
    key: int,
    content_id: int,
    source: str,
    fingerprint: str,
) -> bool:
    if _is_artifact_duplicate(db, key, content_id, source, fingerprint, None):
        return False
    inserted = db.execute(
        "INSERT INTO pending_artifact_receipts VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
        (station_key, key, content_id),
    ).rowcount
    if not inserted:
        existing = db.execute(
            "SELECT content_id FROM pending_artifact_receipts WHERE station_key = ? AND observation_id = ?",
            (station_key, key),
        ).fetchone()
        if existing[0] != content_id:
            raise ArchiveError(
                "Conflicting historical content for the same source UUID."
            )
    return bool(inserted)


def _publish_artifact_receipts(
    db: sqlite3.Connection,
    station_key: int,
    import_id: int,
    imported: str,
) -> tuple[int, int]:
    params = {"station": station_key, "imported": imported, "import_id": import_id}
    revisions = db.execute(
        """
        SELECT COALESCE(SUM((previous IS NOT content_id) + CASE WHEN following IS NULL THEN 0
            ELSE (following IS NOT content_id) - (following IS NOT previous) END), 0)
        FROM (
            SELECT s.content_id, (
                SELECT r.content_id FROM observation_retrievals AS r
                WHERE r.observation_id = s.observation_id
                    AND (r.available_at, r.receipt_order) < (:imported, :import_id)
                ORDER BY r.available_at DESC, r.receipt_order DESC LIMIT 1
            ) AS previous, (
                SELECT r.content_id FROM observation_retrievals AS r
                WHERE r.observation_id = s.observation_id
                    AND (r.available_at, r.receipt_order) > (:imported, :import_id)
                ORDER BY r.available_at, r.receipt_order LIMIT 1
            ) AS following
            FROM pending_artifact_receipts AS s WHERE s.station_key = :station
        )
        """,
        params,
    ).fetchone()[0]
    receipts = db.execute(
        """
        INSERT INTO observation_retrievals (
            observation_id, available_at, receipt_order, import_id, station_key, content_id
        )
        SELECT observation_id, :imported, :import_id, :import_id, station_key, content_id
        FROM pending_artifact_receipts WHERE station_key = :station
        """,
        params,
    ).rowcount
    return revisions, receipts


def _record_observation(
    db: sqlite3.Connection,
    station_key: int,
    observation: WeatherObservation,
    available_at: str,
    *,
    import_id: int | None = None,
    station_time: str | None = None,
    artifact: tuple[str, str, str] | None = None,
    provider_retrieved_at: str | None = None,
) -> tuple[bool, int, bool]:
    key, content_id, inserted = _record_content(db, station_key, observation)
    if artifact is not None and _is_artifact_duplicate(db, key, content_id, *artifact):
        return False, 0, False
    receipt_key = (key, available_at, import_id or 0)
    previous = db.execute(
        """
        SELECT available_at, receipt_order, content_id FROM observation_retrievals
        WHERE observation_id = ? AND (available_at, receipt_order) <= (?, ?)
        ORDER BY available_at DESC, receipt_order DESC LIMIT 1
        """,
        receipt_key,
    ).fetchone()
    if (
        previous is not None
        and (previous["available_at"], previous["receipt_order"]) == receipt_key[1:]
    ):
        if previous["content_id"] != content_id:
            raise ArchiveError(
                "Conflicting observation content has the same retrieval time."
            )
        return False, 0, False
    following = db.execute(
        """
        SELECT content_id FROM observation_retrievals
        WHERE observation_id = ? AND (available_at, receipt_order) > (?, ?)
        ORDER BY available_at, receipt_order LIMIT 1
        """,
        receipt_key,
    ).fetchone()
    db.execute(
        """
        INSERT INTO observation_retrievals(
            observation_id, available_at, receipt_order, import_id, station_key,
            content_id, station_retrieved_at, retrieved_at
        ) VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ? IS NULL THEN (
                SELECT MAX(retrieved_at) FROM station_retrievals
                WHERE station_key = ? AND retrieved_at <= ?
            ) ELSE ? END, ?)
        """,
        (
            *receipt_key,
            import_id,
            station_key,
            content_id,
            import_id,
            station_key,
            provider_retrieved_at or available_at,
            station_time,
            provider_retrieved_at,
        ),
    )
    previous_id = previous["content_id"] if previous is not None else None
    following_id = following["content_id"] if following is not None else None
    # Insertion replaces the previous-to-following transition with two transitions.
    added = int(previous_id != content_id)
    if following_id is not None:
        added += int(content_id != following_id) - int(previous_id != following_id)
    return inserted, added, True


def _import_chunk(
    db: sqlite3.Connection,
    chunk: HistoricalChunk,
    observations: Iterable[WeatherObservation],
    *,
    acquired_at: datetime | None,
    published_at: datetime | None,
    fingerprint: str | None,
    imported_at: datetime | None,
    metadata: ArchivedStationMetadata | None,
    refresh: bool,
    reported_ticks: frozenset[datetime] | None = None,
    kind: str = "event",
) -> IngestionStats | None:
    if fingerprint is not None and (
        len(fingerprint) != 64
        or any(char not in "0123456789abcdef" for char in fingerprint)
    ):
        raise ArchiveError("Use a lowercase SHA-256 fingerprint for a source artifact.")
    scope = _scope_values(chunk)
    acquired = _timestamp(acquired_at) if acquired_at is not None else None
    published = _timestamp(published_at) if published_at is not None else None
    completed = f"SELECT 1 FROM historical_imports WHERE {_HISTORICAL_CHECKPOINT}"
    if not refresh and db.execute(completed + " LIMIT 1", scope).fetchone():
        return None
    if (
        fingerprint is not None
        and db.execute(
            completed + " AND fingerprint = ? LIMIT 1", (*scope, fingerprint)
        ).fetchone()
    ):
        return None
    imported = _timestamp(imported_at or time_integrity.now())
    if acquired is not None and acquired > imported:
        raise ArchiveError("The historical acquisition time is after import.")
    station_time = None
    stations_updated = metadata_versions = 0
    if metadata is None:
        station_inserted = _ensure_station(db, chunk.station)
    else:
        station_time = _timestamp(metadata.retrieved_at)
        if metadata.station.identity != chunk.station or station_time > imported:
            raise ArchiveError(
                "Station metadata is outside the historical import scope."
            )
        station_inserted, stations_updated, metadata_versions = _record_station(
            db, metadata.station, station_time
        )
    station_key = _station_key(db, chunk.station)
    assert station_key is not None
    import_id = _register_import(
        db,
        station_key,
        chunk,
        fingerprint,
        acquired,
        published,
        imported,
        reported_ticks=reported_ticks,
        kind=kind,
    )
    inserted_observations = revisions = unchanged = retrievals = 0
    artifact = (
        (chunk.source, fingerprint, chunk.dataset_version)
        if fingerprint is not None
        else None
    )
    for observation in observations:
        valid = _timestamp(observation.valid_at)
        if (
            observation.station != chunk.station
            or not chunk.start <= observation.valid_at < chunk.end
        ):
            raise ArchiveError("An observation is outside the historical import scope.")
        retrieved = (
            _timestamp(observation.retrieved_at)
            if observation.retrieved_at is not None
            else None
        )
        if retrieved != acquired or valid > (acquired or imported):
            raise ArchiveError(
                "An observation has an inconsistent historical acquisition time."
            )
        inserted, added, recorded = _record_observation(
            db,
            station_key,
            observation,
            imported,
            import_id=import_id,
            station_time=station_time,
            artifact=artifact,
        )
        inserted_observations += inserted
        revisions += added
        unchanged += added == 0
        retrievals += recorded
    db.execute(
        "UPDATE historical_imports SET observation_count = ? WHERE id = ?",
        (retrievals, import_id),
    )
    return IngestionStats(
        int(station_inserted),
        stations_updated,
        metadata_versions,
        inserted_observations,
        revisions,
        unchanged,
        retrievals,
    )


def _register_import(
    db: sqlite3.Connection,
    station_key: int,
    chunk: HistoricalChunk,
    fingerprint: str | None,
    acquired: str | None,
    published: str | None,
    imported: str,
    *,
    reported_ticks: frozenset[datetime] | None = None,
    kind: str = "event",
) -> int:
    row = db.execute(
        """
        INSERT INTO historical_imports (
            station_key, source, dataset_version, start_at, end_at, parameters,
            fingerprint, acquired_at, published_at, imported_at, observation_count,
            acquisition_kind, reported_ticks
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?) RETURNING id
        """,
        (
            station_key,
            *_scope_values(chunk)[2:],
            fingerprint,
            acquired,
            published,
            imported,
            "historical" if reported_ticks is None else kind,
            None
            if reported_ticks is None
            else _json(sorted(map(_timestamp, reported_ticks))),
        ),
    ).fetchone()
    return cast(int, row[0])


def _record_source_row(
    db: sqlite3.Connection,
    fingerprint: str,
    station_key: int,
    record: HistoricalSourceRecord,
) -> None:
    key = (fingerprint, record.source_uuid)
    body = (
        station_key,
        _timestamp(record.valid_at),
        _timestamp(record.received_at),
        _timestamp(record.updated_at),
        record.latitude,
        record.longitude,
        record.altitude,
    )
    inserted = db.execute(
        """
        INSERT INTO historical_source_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
        """,
        (*key, *body),
    ).rowcount
    if not inserted:
        existing = db.execute(
            """SELECT station_key, valid_at, received_at, updated_at, latitude, longitude, altitude
            FROM historical_source_records WHERE fingerprint = ? AND source_uuid = ?""",
            key,
        ).fetchone()
        if tuple(existing) != body:
            raise ArchiveError(
                "Conflicting historical provenance for the same source UUID."
            )


def _scope_values(chunk: HistoricalChunk) -> tuple[str, ...]:
    return (
        chunk.station.provider,
        chunk.station.station_id,
        chunk.source,
        chunk.dataset_version,
        _timestamp(chunk.start),
        _timestamp(chunk.end),
        _json(chunk.parameters),
    )


_HISTORICAL_CHECKPOINT = """
    station_key = (SELECT id FROM stations WHERE provider = ? AND station_id = ?)
    AND source = ? AND dataset_version = ? AND start_at = ? AND end_at = ? AND parameters = ?
    AND acquisition_kind = 'historical'
"""

_ARTIFACT_SCOPE = """
    station_key = (SELECT id FROM stations WHERE provider = ? AND station_id = ?)
    AND source = ? AND start_at = ? AND end_at = ? AND parameters = ?
"""


_ARCHIVE_COUNTS = """
    SELECT (SELECT COUNT(*) FROM stations) AS stations,
           (SELECT COUNT(*) FROM station_metadata) AS station_metadata_versions,
           (SELECT COUNT(*) FROM station_retrievals) AS station_retrievals,
           (SELECT COUNT(*) FROM observations) AS observations,
           (SELECT COUNT(*) FROM observation_retrievals) AS observation_retrievals
"""

# The latest receipt lookup also excludes observations with no eligible receipt.
_LATEST_RECEIPT = """
    (r.available_at, r.receipt_order) = (
        SELECT available_at, receipt_order FROM observation_retrievals
        WHERE observation_id = o.id {cutoff}
        ORDER BY available_at DESC, receipt_order DESC LIMIT 1
    )
"""

# A history row ends a run when the next eligible receipt changes content or is absent.
_HISTORY_RECEIPT = """
    r.content_id IS NOT (
        SELECT content_id FROM observation_retrievals
        WHERE observation_id = o.id AND (available_at, receipt_order) > (r.available_at, r.receipt_order)
        {cutoff}
        ORDER BY available_at, receipt_order LIMIT 1
    )
    {cutoff}
"""

# CROSS JOIN keeps the observation identity index as the outer loop, followed
# by receipts in primary-key order. Within one observation, run ends have the
# same order as run starts. Resolve the start and pinned metadata after paging.
_OBSERVATION_QUERY = """
    WITH page AS (
        SELECT o.id, o.valid_at, o.variable, o.aggregation, o.interval, o.unit, o.source_uuid,
               r.available_at AS last_available, r.receipt_order, r.import_id,
               r.content_id, r.station_key, r.station_retrieved_at, r.retrieved_at
        FROM observations AS o
        CROSS JOIN observation_retrievals AS r ON r.observation_id = o.id
        WHERE o.station_key = (
            SELECT id FROM stations WHERE provider = :provider AND station_id = :station_id
        )
        {filters}
        AND {eligibility}
        ORDER BY o.valid_at, o.variable, o.aggregation, o.interval, o.source_uuid, r.available_at, r.receipt_order
        LIMIT :limit OFFSET :offset
    )
    SELECT page.*,
           CASE WHEN first.import_id IS NULL THEN COALESCE(first.retrieved_at, first.available_at)
                ELSE first_import.acquired_at END AS first_retrieved,
           first.available_at AS first_available,
           first_import.imported_at AS first_imported,
           last_import.source, last_import.dataset_version, last_import.start_at,
           last_import.end_at, last_import.parameters, last_import.fingerprint,
           last_import.acquired_at, last_import.published_at, last_import.acquisition_kind,
           last_import.reported_ticks,
           c.body AS content, m.body AS metadata, src.received_at AS source_received,
           src.updated_at AS source_updated, src.latitude, src.longitude, src.altitude
    FROM page
    JOIN observation_content AS c ON c.id = page.content_id
    LEFT JOIN observation_retrievals AS prior ON prior.observation_id = page.id
        AND (prior.available_at, prior.receipt_order) = (
            SELECT available_at, receipt_order FROM observation_retrievals
            WHERE observation_id = page.id AND content_id <> page.content_id
              AND (available_at, receipt_order) < (page.last_available, page.receipt_order)
            ORDER BY available_at DESC, receipt_order DESC LIMIT 1
        )
    JOIN observation_retrievals AS first ON first.observation_id = page.id
        AND (first.available_at, first.receipt_order) = (
            SELECT available_at, receipt_order FROM observation_retrievals
            WHERE observation_id = page.id
              AND (available_at, receipt_order) > (COALESCE(prior.available_at, ''), COALESCE(prior.receipt_order, 0))
            ORDER BY available_at, receipt_order LIMIT 1
        )
    LEFT JOIN historical_imports AS first_import ON first_import.id = first.import_id
    LEFT JOIN historical_imports AS last_import ON last_import.id = page.import_id
    LEFT JOIN historical_source_records AS src ON src.fingerprint = last_import.fingerprint
        AND src.source_uuid = page.source_uuid AND src.station_key = page.station_key
    LEFT JOIN station_retrievals AS sr ON sr.station_key = page.station_key
        AND sr.retrieved_at = page.station_retrieved_at
    LEFT JOIN station_metadata AS m ON m.id = sr.metadata_id
    ORDER BY page.valid_at, page.variable, page.aggregation, page.interval, page.source_uuid, page.last_available, page.receipt_order
"""
