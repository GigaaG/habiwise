"""Exercise bounded WOW streaming and mixed archive queries with fictional data."""

import csv
import gzip
import json
import sqlite3
import tracemalloc
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID

from habiwise import wow_history
from habiwise.home import Coordinates
from habiwise.observation_archive import ObservationArchive
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)

START = datetime(2025, 5, 1, tzinfo=UTC)
LIVE_RECEIPT = datetime(2025, 6, 1, tzinfo=UTC)
STATION = StationIdentity("WOW", str(UUID(int=1)))
OTHER = str(UUID(int=2))
ROWS = 12_000
LIVE_ROWS = 1_000


def write_artifact(path: Path) -> None:
    with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            (
                "id",
                "site_id",
                "dateutc",
                "created_at",
                "updated_at",
                "tempf",
                "humidity",
                "dailyrainin",
                "latitude",
                "longitude",
                "altitude",
            )
        )
        for index in range(ROWS):
            valid = START + timedelta(seconds=index * 41)
            received = (valid + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
            writer.writerow(
                (
                    str(UUID(int=100 + index)),
                    STATION.station_id if index % 2 == 0 else OTHER,
                    valid.strftime("%Y-%m-%d %H:%M:%S"),
                    received,
                    received,
                    47 + index % 25,
                    30 + index % 60 if index % 9 else "",
                    index % 12 / 10,
                    "51.5",
                    "5.2",
                    "12",
                )
            )


def median_query_ms(
    archive: ObservationArchive, *, history: bool = False, as_of: datetime | None = None
) -> float:
    samples = []
    for _ in range(7):
        started = perf_counter()
        page = archive.query_observations(
            STATION,
            start=START,
            end=START + timedelta(days=2),
            history=history,
            as_of=as_of,
            limit=50,
            offset=100,
        )
        samples.append((perf_counter() - started) * 1_000)
        if len(page) != 50:
            raise RuntimeError("The mixed benchmark returned an incomplete page.")
    return median(samples)


def main() -> None:
    with TemporaryDirectory(prefix="habiwise-wow-benchmark-") as temporary:
        root = Path(temporary)
        artifact, database = root / "fictional.csv.gz", root / "observations.sqlite3"
        write_artifact(artifact)
        archive = ObservationArchive(database)
        archive.initialize()
        started = perf_counter()
        archive.ingest(
            [WeatherStation(STATION, "Fictional site", Coordinates(51.5, 5.2))],
            (
                WeatherObservation(
                    STATION,
                    WeatherVariable.TEMPERATURE,
                    index % 21,
                    START + timedelta(seconds=index * 82),
                    LIVE_RECEIPT,
                )
                for index in range(LIVE_ROWS)
            ),
            station_retrieved_at=LIVE_RECEIPT,
        )
        live_seconds = perf_counter() - started
        chunks = wow_history.selection(
            "2025-05",
            [STATION.station_id],
            "temperature,relative_humidity,cumulative_precipitation",
            None,
        )
        tracemalloc.start()
        started = perf_counter()
        imported, scan, _, compressed_bytes = wow_history.import_file(
            archive,
            artifact,
            chunks,
            acquired_at=None,
            published_at=None,
            progress=lambda _: None,
        )
        seconds = perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        replay, replay_scan, _, _ = wow_history.import_file(
            archive,
            artifact,
            chunks,
            acquired_at=None,
            published_at=None,
            progress=lambda _: None,
        )
        before = archive.query_observations(STATION, as_of=LIVE_RECEIPT, limit=50)
        if any(row.source_record is not None for row in before) or len(before) != 50:
            raise RuntimeError("Historical rows leaked into the live-only cutoff.")
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchall()
            violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if (
            integrity != [("ok",)]
            or violations
            or replay.receipts_added
            or replay_scan.scanned_rows
            or scan.scanned_rows != ROWS
            or scan.selected_rows != ROWS // 2
            or imported.receipts_added != 3 * ROWS // 2
        ):
            raise RuntimeError(
                "The WOW benchmark failed its count, replay or SQLite checks."
            )
        print(
            json.dumps(
                {
                    "compressed_bytes": compressed_bytes,
                    **asdict(scan),
                    **asdict(imported),
                    "seconds_with_tracing": seconds,
                    "peak_traced_python_bytes": peak,
                    "replay_rows_scanned": replay_scan.scanned_rows,
                    "replay_receipts": replay.receipts_added,
                    "supplied_live_rows": LIVE_ROWS,
                    "live_seconds": live_seconds,
                    "archive_bytes": database.stat().st_size,
                    "mixed_latest_offset_100_ms": median_query_ms(archive),
                    "mixed_history_offset_100_ms": median_query_ms(
                        archive, history=True
                    ),
                    "mixed_as_of_offset_100_ms": median_query_ms(
                        archive, as_of=LIVE_RECEIPT
                    ),
                    "integrity": "ok",
                    "foreign_key_violations": len(violations),
                }
            )
        )


if __name__ == "__main__":
    main()
