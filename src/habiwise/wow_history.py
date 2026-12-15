"""Read the published WOW-BE monthly gzip CSV without network access."""

import csv
import gzip
import hashlib
import io
import os
import re
import stat
import zlib
from collections.abc import Buffer, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path

from habiwise.observation_archive import (
    ArtifactImportStats,
    HistoricalChunk,
    HistoricalSourceRecord,
    HistoricalSourceRow,
    ObservationArchive,
    variable_id,
)
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    ObservedVariable,
    StationIdentity,
    WeatherObservation,
)
from habiwise.wow import PROVIDER

SOURCE = "10.5281/zenodo.23597544"
MAX_SAMPLE_ROWS = 10_000
MAX_STATIONS = 64
BATCH_SIZE = 512
_MAX_COMPRESSED = 8 * 1024**3
_MAX_EXPANDED = 64 * 1024**3
_MAX_ROWS = 250_000_000
_MAX_ROW_BYTES = 256 * 1024
_MAX_FIELD_CHARS = 8_192
_MAX_COLUMNS = 256
_BUFFER = 128 * 1024
_KEY_COLUMNS = ("id", "site_id", "dateutc", "created_at", "updated_at")
_UUID = re.compile(
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.IGNORECASE | re.ASCII
)
_SOURCE_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
_REAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_CSV_FIELD = r'(?:"(?:[^"]++|"")*+"|[^",\r\n]*+)'
_CSV_RECORD = re.compile(rf"{_CSV_FIELD}(?:,{_CSV_FIELD})*+(?:\r?\n)?")


class WowHistoryError(ValueError):
    """A privacy-safe file or selection error."""


@dataclass(frozen=True, slots=True)
class _Measurement:
    column: str
    variable: ObservedVariable
    scale: float = 1.0
    offset: float = 0.0
    aggregation: ObservationAggregation = ObservationAggregation.UNKNOWN


_MEASUREMENTS = {
    variable_id(mapping.variable): mapping
    for mapping in (
        _Measurement("tempf", WeatherVariable.TEMPERATURE, 5 / 9, -32),
        _Measurement("dewptf", WeatherVariable.DEW_POINT, 5 / 9, -32),
        _Measurement("humidity", WeatherVariable.RELATIVE_HUMIDITY),
        _Measurement("baromin", WeatherVariable.PRESSURE_MSL, 33.86389),
        _Measurement("absbaromin", WeatherVariable.SURFACE_PRESSURE, 33.86389),
        _Measurement(
            "windspeedmph",
            WeatherVariable.WIND_SPEED,
            1.609344,
            aggregation=ObservationAggregation.INSTANT,
        ),
        _Measurement("windgustmph", WeatherVariable.WIND_GUST, 1.609344),
        _Measurement(
            "winddir",
            WeatherVariable.WIND_DIRECTION,
            aggregation=ObservationAggregation.INSTANT,
        ),
        _Measurement(
            "dailyrainin",
            ObservationVariable.CUMULATIVE_PRECIPITATION,
            25.4,
            aggregation=ObservationAggregation.CUMULATIVE,
        ),
        _Measurement("solarradiation", ObservationVariable.SOLAR_IRRADIANCE),
    )
}
SUPPORTED_VARIABLES = tuple(sorted(_MEASUREMENTS))


@dataclass(slots=True)
class ScanCounts:
    expanded_bytes: int = 0
    scanned_rows: int = 0
    selected_rows: int = 0
    explicit_missing: int = 0


@dataclass(frozen=True, slots=True)
class Inspection:
    compressed_bytes: int
    columns: int
    available_variables: tuple[str, ...]
    sampled_rows: int
    stations: tuple[str, ...]


class _HashReader(io.RawIOBase):
    def __init__(self, stream: io.BufferedReader) -> None:
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Buffer) -> int:
        count = self.stream.readinto(buffer)
        self.size += count
        if self.size > _MAX_COMPRESSED:
            raise WowHistoryError("The WOW artifact exceeds the compressed size limit.")
        self.digest.update(memoryview(buffer)[:count])
        return count


class _Lines:
    def __init__(self, stream: gzip.GzipFile) -> None:
        self.stream = stream
        self.record_bytes = 0
        self.total_bytes = 0
        self.record_lines: list[str] = []

    def __iter__(self) -> Iterator[str]:
        while True:
            remaining = _MAX_ROW_BYTES - self.record_bytes
            data = self.stream.readline(remaining + 1)
            if not data:
                return
            self.record_bytes += len(data)
            self.total_bytes += len(data)
            if len(data) > remaining or self.total_bytes > _MAX_EXPANDED:
                raise WowHistoryError(
                    "The WOW CSV exceeds a row or decompression limit."
                )
            line = data.decode("utf-8", errors="strict")
            self.record_lines.append(line)
            yield line


@contextmanager
def _input_errors() -> Iterator[None]:
    try:
        yield
    except (gzip.BadGzipFile, EOFError, zlib.error):
        raise WowHistoryError("The WOW gzip stream is corrupt or truncated.") from None
    except UnicodeError:
        raise WowHistoryError("The WOW CSV has invalid UTF-8 encoding.") from None
    except csv.Error:
        raise WowHistoryError(
            "The WOW CSV has malformed quoting or an oversized field."
        ) from None
    except OSError:
        raise WowHistoryError(
            "The WOW file could not be read. Check the local file and permissions."
        ) from None


@contextmanager
def _file(path: Path) -> Iterator[tuple[io.BufferedReader, int]]:
    if "\0" in str(path):
        raise WowHistoryError("Choose a valid local WOW gzip file.")
    with _input_errors():
        if not path.is_file():
            raise WowHistoryError("Choose an accessible regular local WOW gzip file.")
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise WowHistoryError("Choose a regular local WOW gzip file.")
            if info.st_size > _MAX_COMPRESSED:
                raise WowHistoryError(
                    "The WOW artifact exceeds the compressed size limit."
                )
            yield stream, info.st_size


def _csv_rows(lines: _Lines) -> Iterator[list[str]]:
    for fields in csv.reader(lines, strict=True):
        lines.record_bytes = 0
        if any(
            '"' in line for line in lines.record_lines
        ) and not _CSV_RECORD.fullmatch("".join(lines.record_lines)):
            raise WowHistoryError("The WOW CSV has malformed quoting.")
        lines.record_lines.clear()
        if any(len(field) > _MAX_FIELD_CHARS for field in fields):
            raise WowHistoryError("A WOW CSV field exceeds the size limit.")
        yield fields


def _header(rows: Iterator[list[str]], variables: tuple[str, ...]) -> dict[str, int]:
    header = next(rows, [])
    columns = {name: index for index, name in enumerate(header)}
    required = {*_KEY_COLUMNS, *(_MEASUREMENTS[name].column for name in variables)}
    if (
        not required <= columns.keys()
        or "" in columns
        or len(columns) != len(header)
        or len(columns) > _MAX_COLUMNS
    ):
        raise WowHistoryError(
            "The WOW CSV header lacks required columns or contains invalid column names."
        )
    return columns


def _station_field(row: list[str], columns: dict[str, int]) -> str:
    if len(row) != len(columns) or not _UUID.fullmatch(row[columns["site_id"]]):
        raise WowHistoryError(
            "A WOW CSV row has an invalid field count or station UUID."
        )
    return row[columns["site_id"]].lower()


def inspect(
    path: Path, *, sample_rows: int = 0, variables: tuple[str, ...] = ()
) -> Inspection:
    if not 0 <= sample_rows <= MAX_SAMPLE_ROWS:
        raise WowHistoryError(f"Choose a sample size from 0 to {MAX_SAMPLE_ROWS} rows.")
    with _file(path) as (stream, size), gzip.GzipFile(fileobj=stream) as expanded:
        rows = _csv_rows(_Lines(expanded))
        columns = _header(rows, variables)
        stations = set()
        sampled = 0
        for _ in range(sample_rows):
            row = next(rows, None)
            if row is None:
                break
            stations.add(_station_field(row, columns))
            sampled += 1
        available = tuple(
            name for name, mapping in _MEASUREMENTS.items() if mapping.column in columns
        )
        return Inspection(
            size,
            len(columns),
            tuple(sorted(available)),
            sampled,
            tuple(sorted(stations)),
        )


def selection(
    month: str,
    station_ids: list[str],
    variables: str,
    version_doi: str | None,
) -> list[HistoricalChunk]:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise WowHistoryError("Choose a dataset month in YYYY-MM form.")
    try:
        start = datetime.fromisoformat(month + "-01").replace(tzinfo=UTC)
        end = datetime(
            start.year + (start.month == 12), start.month % 12 + 1, 1, tzinfo=UTC
        )
    except ValueError:
        raise WowHistoryError("Choose a valid dataset month.") from None
    if start < datetime(2025, 5, 1, tzinfo=UTC) or start > datetime.now(UTC):
        raise WowHistoryError(
            "Choose a WOW dataset month from May 2025 onward that has already started."
        )
    stations = {identifier.lower() for identifier in station_ids}
    if (
        len(stations) != len(station_ids)
        or not 1 <= len(stations) <= MAX_STATIONS
        or any(not _UUID.fullmatch(identifier) for identifier in stations)
    ):
        raise WowHistoryError(
            f"Choose up to {MAX_STATIONS} distinct WOW station UUIDs."
        )
    names = tuple(part.strip() for part in variables.split(","))
    if len(set(names)) != len(names) or not all(
        name in _MEASUREMENTS for name in names
    ):
        raise WowHistoryError("Choose distinct supported WOW historical variable IDs.")
    if version_doi is not None and (
        not re.fullmatch(r"10\.5281/zenodo\.[0-9]{1,14}", version_doi)
        or version_doi == SOURCE
    ):
        raise WowHistoryError(
            "Use a verified version-specific Zenodo DOI or omit the version option."
        )
    return [
        HistoricalChunk(
            SOURCE,
            version_doi or "unknown",
            StationIdentity(PROVIDER, station),
            start,
            end,
            names,
        )
        for station in sorted(stations)
    ]


def _time(value: str) -> datetime:
    if not _SOURCE_TIME.fullmatch(value):
        raise ValueError
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _number(value: str) -> float | None:
    if not value:
        return None
    if not _REAL.fullmatch(value):
        raise ValueError
    number = float(value)
    if not isfinite(number):
        raise ValueError
    return None if number == -9999 else number


def _coordinate(
    fields: list[str], columns: dict[str, int], field: str, limit: float
) -> float | None:
    try:
        value = _number(fields[columns[field]]) if field in columns else None
    except ValueError:
        return None
    return value if value is not None and abs(value) <= limit else None


def _selected_row(
    fields: list[str],
    columns: dict[str, int],
    station: StationIdentity,
    variables: tuple[str, ...],
    acquired_at: datetime | None,
) -> HistoricalSourceRow:
    try:
        record_id = fields[columns["id"]]
        if not _UUID.fullmatch(record_id):
            raise ValueError
        valid = _time(fields[columns["dateutc"]])
        record = HistoricalSourceRecord(
            record_id.lower(),
            valid,
            _time(fields[columns["created_at"]]),
            _time(fields[columns["updated_at"]]),
            _coordinate(fields, columns, "latitude", 90),
            _coordinate(fields, columns, "longitude", 180),
            _coordinate(fields, columns, "altitude", float("inf")),
        )
        observations = []
        for name in variables:
            mapping = _MEASUREMENTS[name]
            raw = _number(fields[columns[mapping.column]])
            value = (raw + mapping.offset) * mapping.scale if raw is not None else None
            observations.append(
                WeatherObservation(
                    station,
                    mapping.variable,
                    value,
                    valid,
                    acquired_at,
                    aggregation=mapping.aggregation,
                    quality=ObservationQuality.MISSING
                    if value is None
                    else ObservationQuality.UNKNOWN,
                )
            )
        return HistoricalSourceRow(station, record, tuple(observations))
    except ValueError:
        raise WowHistoryError(
            "A selected WOW row has an invalid UUID, timestamp or measurement."
        ) from None


def _fingerprint(stream: io.BufferedReader) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while block := stream.read(1024 * 1024):
        size += len(block)
        if size > _MAX_COMPRESSED:
            raise WowHistoryError("The WOW artifact exceeds the compressed size limit.")
        digest.update(block)
    return digest.hexdigest(), size


def import_file(
    archive: ObservationArchive,
    path: Path,
    chunks: list[HistoricalChunk],
    *,
    acquired_at: datetime | None,
    published_at: datetime | None,
    progress: Callable[[ScanCounts], None],
) -> tuple[ArtifactImportStats, ScanCounts, str, int]:
    counts = ScanCounts()
    variables = chunks[0].parameters
    with _file(path) as (stream, _):
        fingerprint, size = _fingerprint(stream)
        stream.seek(0)

        def batches(
            pending: frozenset[StationIdentity],
        ) -> Iterator[list[HistoricalSourceRow]]:
            stations = {station.station_id: station for station in pending}
            hashed = _HashReader(stream)
            with (
                _input_errors(),
                io.BufferedReader(hashed, buffer_size=_BUFFER) as compressed,
                gzip.GzipFile(fileobj=compressed) as decoded,
            ):
                lines = _Lines(decoded)
                rows = _csv_rows(lines)
                columns = _header(rows, variables)
                batch = []
                for fields in rows:
                    counts.scanned_rows += 1
                    if counts.scanned_rows > _MAX_ROWS:
                        raise WowHistoryError(
                            "The WOW CSV exceeds the supported row count."
                        )
                    station = stations.get(_station_field(fields, columns))
                    if station is not None:
                        row = _selected_row(
                            fields, columns, station, variables, acquired_at
                        )
                        counts.selected_rows += 1
                        counts.explicit_missing += sum(
                            item.value is None for item in row.observations
                        )
                        batch.append(row)
                        if len(batch) == BATCH_SIZE:
                            yield batch
                            batch = []
                    if counts.scanned_rows % 100_000 == 0:
                        counts.expanded_bytes = lines.total_bytes
                        progress(counts)
                if batch:
                    yield batch
                counts.expanded_bytes = lines.total_bytes
            if size != hashed.size or fingerprint != hashed.digest.hexdigest():
                raise WowHistoryError(
                    "The WOW artifact changed during import. Select a stable local file and retry."
                )

        archive.initialize()
        result = archive.import_source_artifact(
            chunks,
            batches,
            fingerprint=fingerprint,
            acquired_at=acquired_at,
            published_at=published_at,
        )
        return result, counts, fingerprint, size
