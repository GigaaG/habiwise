"""Local SQLite archive for normalized station metadata and observations."""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict, cast

from habiwise.home import Coordinates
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
        UNIQUE (station_key, valid_at, variable, aggregation, interval),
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
    CREATE TABLE observation_retrievals (
        observation_id INTEGER NOT NULL,
        retrieved_at TEXT NOT NULL,
        station_key INTEGER NOT NULL,
        content_id INTEGER NOT NULL REFERENCES observation_content(id),
        station_retrieved_at TEXT,
        PRIMARY KEY (observation_id, retrieved_at),
        FOREIGN KEY (station_key, observation_id) REFERENCES observations(station_key, id),
        FOREIGN KEY (station_key, station_retrieved_at)
            REFERENCES station_retrievals(station_key, retrieved_at),
        CHECK (station_retrieved_at <= retrieved_at)
    ) WITHOUT ROWID
    """,
)


class ArchiveError(ValueError):
    """An archive operation failed, with a diagnostic safe for the terminal."""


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
class ArchivedObservation:
    observation: WeatherObservation
    first_retrieved_at: datetime
    station_metadata: ArchivedStationMetadata | None

    @property
    def last_retrieved_at(self) -> datetime:
        return self.observation.retrieved_at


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
    observation = WeatherObservation(
        station=station,
        variable=variable,
        value=cast(int | float | None, _decode_scalar(content["value"])),
        valid_at=datetime.fromisoformat(row["valid_at"]),
        retrieved_at=datetime.fromisoformat(row["last_seen"]),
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
    return ArchivedObservation(
        observation, datetime.fromisoformat(row["first_seen"]), metadata
    )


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
        self, *, write: bool = False, create: bool = False
    ) -> Iterator[sqlite3.Connection]:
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
                    yield connection
        except sqlite3.IntegrityError:
            raise ArchiveError(
                "Archive constraints rejected the batch. No records were written."
            ) from None
        except (sqlite3.Error, OSError) as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                message = "The archive is busy. Close other writers and retry."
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
        with self._connect(write=True) as db:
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
                try:
                    _validate_retrieval_time(
                        observation.valid_at, observation.retrieved_at
                    )
                except ValueError as error:
                    raise ArchiveError(str(error)) from None
                identity = observation.station
                if identity not in station_keys:
                    row = db.execute(
                        "SELECT id FROM stations WHERE provider = ? AND station_id = ?",
                        (identity.provider, identity.station_id),
                    ).fetchone()
                    if row is None:
                        raise ArchiveError(
                            "An observation references an unknown station. Include its metadata and retry."
                        )
                    station_keys[identity] = row["id"]
                inserted, added, recorded = _record_observation(
                    db, station_keys[identity], observation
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
                                      PARTITION BY observation_id ORDER BY retrieved_at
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
        _check_page(limit, offset)
        with self._connect() as db:
            return [
                _decode_station(
                    StationIdentity(row["provider"], row["station_id"]), row["body"]
                )
                for row in db.execute(
                    """
                    SELECT s.provider, s.station_id, m.body
                    FROM stations AS s
                    JOIN station_retrievals AS r ON r.station_key = s.id
                        AND r.retrieved_at = (
                            SELECT MAX(retrieved_at) FROM station_retrievals
                            WHERE station_key = s.id
                        )
                    JOIN station_metadata AS m ON m.id = r.metadata_id
                    ORDER BY s.provider, s.station_id LIMIT ? OFFSET ?
                    """,
                    (limit, offset),
                )
            ]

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
            cutoff = "AND retrieved_at <= :as_of"
            params["as_of"] = _timestamp(as_of)
        eligibility = _HISTORY_RECEIPT if history else _LATEST_RECEIPT
        query = _OBSERVATION_QUERY.format(
            filters=" ".join(filters), eligibility=eligibility.format(cutoff=cutoff)
        )
        with self._connect() as db:
            rows = db.execute(query, params)
            return [_decode_observation(row, station) for row in rows]


def _record_station(
    db: sqlite3.Connection, station: WeatherStation, retrieved_at: str
) -> tuple[bool, bool, bool]:
    identity = (station.identity.provider, station.identity.station_id)
    inserted = (
        db.execute(
            "INSERT INTO stations(provider, station_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
            identity,
        ).rowcount
        == 1
    )
    key = db.execute(
        "SELECT id FROM stations WHERE provider = ? AND station_id = ?", identity
    ).fetchone()["id"]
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


def _record_observation(
    db: sqlite3.Connection, station_key: int, observation: WeatherObservation
) -> tuple[bool, int, bool]:
    logical_key = (
        station_key,
        _timestamp(observation.valid_at),
        variable_id(observation.variable),
        observation.aggregation.value,
        _interval_key(observation.interval),
    )
    inserted = (
        db.execute(
            """
        INSERT INTO observations(station_key, valid_at, variable, aggregation, interval, unit)
        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
        """,
            (*logical_key, observation.unit),
        ).rowcount
        == 1
    )
    logical = db.execute(
        """
        SELECT id, unit FROM observations
        WHERE station_key = ? AND valid_at = ? AND variable = ? AND aggregation = ? AND interval = ?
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
    retrieved_at = _timestamp(observation.retrieved_at)
    previous = db.execute(
        """
        SELECT retrieved_at, content_id FROM observation_retrievals
        WHERE observation_id = ? AND retrieved_at <= ?
        ORDER BY retrieved_at DESC LIMIT 1
        """,
        (key, retrieved_at),
    ).fetchone()
    if previous is not None and previous["retrieved_at"] == retrieved_at:
        if previous["content_id"] != content_id:
            raise ArchiveError(
                "Conflicting observation content has the same retrieval time."
            )
        return False, 0, False
    following = db.execute(
        """
        SELECT content_id FROM observation_retrievals
        WHERE observation_id = ? AND retrieved_at > ?
        ORDER BY retrieved_at LIMIT 1
        """,
        (key, retrieved_at),
    ).fetchone()
    db.execute(
        """
        INSERT INTO observation_retrievals(
            observation_id, retrieved_at, station_key, content_id, station_retrieved_at
        ) VALUES (?, ?, ?, ?, (
            SELECT MAX(retrieved_at) FROM station_retrievals
            WHERE station_key = ? AND retrieved_at <= ?
        ))
        """,
        (key, retrieved_at, station_key, content_id, station_key, retrieved_at),
    )
    previous_id = previous["content_id"] if previous is not None else None
    following_id = following["content_id"] if following is not None else None
    # Insertion replaces the previous-to-following transition with two transitions.
    added = int(previous_id != content_id)
    if following_id is not None:
        added += int(content_id != following_id) - int(previous_id != following_id)
    return inserted, added, True


_ARCHIVE_COUNTS = """
    SELECT (SELECT COUNT(*) FROM stations) AS stations,
           (SELECT COUNT(*) FROM station_metadata) AS station_metadata_versions,
           (SELECT COUNT(*) FROM station_retrievals) AS station_retrievals,
           (SELECT COUNT(*) FROM observations) AS observations,
           (SELECT COUNT(*) FROM observation_retrievals) AS observation_retrievals
"""

# The latest receipt lookup also excludes observations with no eligible receipt.
_LATEST_RECEIPT = """
    r.retrieved_at = (
        SELECT MAX(retrieved_at) FROM observation_retrievals
        WHERE observation_id = o.id {cutoff}
    )
"""

# A history row ends a run when the next eligible receipt changes content or is absent.
_HISTORY_RECEIPT = """
    r.content_id IS NOT (
        SELECT content_id FROM observation_retrievals
        WHERE observation_id = o.id AND retrieved_at > r.retrieved_at {cutoff}
        ORDER BY retrieved_at LIMIT 1
    )
    {cutoff}
"""

# CROSS JOIN keeps the observation identity index as the outer loop, followed
# by receipts in primary-key order. Within one observation, run ends have the
# same order as run starts. Resolve the start and pinned metadata after paging.
_OBSERVATION_QUERY = """
    WITH page AS (
        SELECT o.id, o.valid_at, o.variable, o.aggregation, o.interval, o.unit,
               r.retrieved_at AS last_seen, r.content_id, r.station_key, r.station_retrieved_at
        FROM observations AS o
        CROSS JOIN observation_retrievals AS r ON r.observation_id = o.id
        WHERE o.station_key = (
            SELECT id FROM stations WHERE provider = :provider AND station_id = :station_id
        )
        {filters}
        AND {eligibility}
        ORDER BY o.valid_at, o.variable, o.aggregation, o.interval, r.retrieved_at
        LIMIT :limit OFFSET :offset
    )
    SELECT page.*,
           (
               SELECT MIN(retrieved_at) FROM observation_retrievals
               WHERE observation_id = page.id AND retrieved_at > COALESCE((
                   SELECT MAX(retrieved_at) FROM observation_retrievals
                   WHERE observation_id = page.id AND retrieved_at < page.last_seen
                       AND content_id <> page.content_id
               ), '')
           ) AS first_seen,
           c.body AS content, m.body AS metadata
    FROM page
    JOIN observation_content AS c ON c.id = page.content_id
    LEFT JOIN station_retrievals AS sr ON sr.station_key = page.station_key
        AND sr.retrieved_at = page.station_retrieved_at
    LEFT JOIN station_metadata AS m ON m.id = sr.metadata_id
    ORDER BY page.valid_at, page.variable, page.aggregation, page.interval, page.last_seen
"""
