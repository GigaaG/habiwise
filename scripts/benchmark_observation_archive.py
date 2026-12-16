"""Offline baseline and comparison workload for the SQLite observation archive."""

import argparse
import hashlib
import json
import platform
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from habiwise.home import Coordinates
from habiwise.observation_archive import ObservationArchive
from habiwise.time_integrity import Operation
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    ObservationQuality,
    StationClassification,
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)

START = datetime(2025, 1, 1, tzinfo=UTC)
STEP = timedelta(minutes=10)
BATCH_SIZE = 10_000
STATIONS = tuple(
    WeatherStation(
        StationIdentity(f"fictional-{i // 5}", f"station-{i % 5}"),
        f"Fictional station {i}",
        Coordinates(50, 5),
        StationClassification.COMMUNITY,
    )
    for i in range(10)
)
VARIABLES = (
    WeatherVariable.TEMPERATURE,
    WeatherVariable.RELATIVE_HUMIDITY,
    WeatherVariable.WIND_SPEED,
    WeatherVariable.WIND_DIRECTION,
    WeatherVariable.PRESSURE_MSL,
)


def observations(start: int, stop: int) -> Iterator[WeatherObservation]:
    for i in range(start, stop):
        slot, station = divmod(i, len(STATIONS))
        tick, variable = divmod(slot, len(VARIABLES))
        valid = START + tick * STEP
        missing = slot % 47 == 0
        value = None if missing else slot % 31
        observation = WeatherObservation(
            STATIONS[station].identity,
            VARIABLES[variable],
            value,
            valid,
            valid + timedelta(minutes=1),
            quality=ObservationQuality.MISSING
            if missing
            else ObservationQuality.UNKNOWN,
        )
        yield observation
        if slot % 5 == 0:
            yield replace(
                observation,
                retrieved_at=valid + timedelta(minutes=2),
                value=(slot % 31 + 1) if slot % 50 == 5 else value,
                quality=ObservationQuality.UNKNOWN
                if slot % 50 == 5
                else observation.quality,
            )
        if slot % 100 == 1:
            yield observation


def timed(call: Callable[[], object], repeats: int) -> tuple[float, object]:
    durations = []
    for _ in range(repeats):
        start = perf_counter()
        result = call()
        durations.append((perf_counter() - start) * 1000)
    return median(durations), result


class ExplainingArchive(ObservationArchive):
    """Trace one untimed public call to obtain its actual SQL plan."""

    @contextmanager
    def _connect(
        self,
        *,
        write: bool = False,
        create: bool = False,
        operation: Operation | None = None,
        boundary: str = "",
    ) -> Iterator[sqlite3.Connection]:
        with super()._connect(
            write=write, create=create, operation=operation, boundary=boundary
        ) as db:
            statements: list[str] = []
            db.set_trace_callback(statements.append)
            yield db
            db.set_trace_callback(None)
            self.plan = [
                str(row[3])
                for sql in statements
                for row in db.execute(f"EXPLAIN QUERY PLAN {sql}")
            ]


def queries(archive: ObservationArchive, size: int) -> dict[str, Callable[[], object]]:
    broad_end = START + (size // (len(STATIONS) * len(VARIABLES))) * STEP
    bounded_end = min(broad_end, START + timedelta(days=1))
    cutoff = START + timedelta(hours=12)
    calls = {}
    for bounds, end in (("bounded", bounded_end), ("broad", broad_end)):
        for mode, history, as_of in (
            ("latest", False, None),
            ("history", True, None),
            ("as_of", False, cutoff),
        ):
            for offset in (0,) if bounds == "bounded" else (0, 250):
                calls[f"{bounds}_{mode}_{offset}"] = (
                    lambda end=end, history=history, as_of=as_of, offset=offset: (
                        archive.query_observations(
                            STATIONS[0].identity,
                            start=START,
                            end=end,
                            history=history,
                            as_of=as_of,
                            limit=50,
                            offset=offset,
                        )
                    )
                )
    return calls


def benchmark(directory: Path, size: int, ingest_repeats: int, reads: int) -> dict:
    ingest_times = []
    for trial in range(ingest_repeats):
        path = directory / f"archive-{size}-{trial}.sqlite3"
        archive = ObservationArchive(path)
        archive.initialize()
        start = perf_counter()
        archive.ingest(STATIONS, (), station_retrieved_at=START)
        for batch in range(0, size, BATCH_SIZE):
            archive.ingest((), observations(batch, min(batch + BATCH_SIZE, size)))
        ingest_times.append(perf_counter() - start)
        if trial < ingest_repeats - 1:
            path.unlink()

    elapsed = median(ingest_times)
    output = {
        "logical_observations": size,
        "database": str(path),
        "bytes": path.stat().st_size,
        "ingest_samples_s": ingest_times,
        "ingest_s": elapsed,
        "logical_per_s": size / elapsed,
        "reopen_ms": timed(lambda: ObservationArchive(path).initialize(), reads)[0],
    }
    explaining = ExplainingArchive(path)
    calls = {"full_stats": archive.stats, **queries(archive, size)}
    plan_calls = {"full_stats": explaining.stats, **queries(explaining, size)}
    if hasattr(archive, "lightweight_stats"):
        calls["lightweight_stats"] = archive.lightweight_stats
        plan_calls["lightweight_stats"] = explaining.lightweight_stats

    for name, call in calls.items():
        call()  # Unmeasured warmup, with the OS cache left in its normal state.
        elapsed_ms, result = timed(call, reads)
        output[f"{name}_ms"] = elapsed_ms
        if name.endswith("_stats"):
            output[name] = asdict(result)
        else:
            output[f"{name}_sha256"] = hashlib.sha256(repr(result).encode()).hexdigest()

    if size == 1_000_000:
        output["plans"] = {}
        for name, call in plan_calls.items():
            call()
            output["plans"][name] = explaining.plan

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchall()
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != [("ok",)] or violations:
            raise RuntimeError("SQLite integrity or foreign-key check failed.")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sizes", nargs="+", type=int, default=[10_000, 100_000, 1_000_000]
    )
    parser.add_argument("--ingest-repeats", type=int, default=3)
    parser.add_argument("--reads", type=int, default=5)
    parser.add_argument(
        "--directory", type=Path, help="retain one fresh database per size here"
    )
    args = parser.parse_args()
    if (
        args.ingest_repeats < 1
        or args.reads < 1
        or any(size <= 0 or size % 50 for size in args.sizes)
    ):
        parser.error(
            "Use positive repeat counts and sizes that are positive multiples of 50."
        )
    if args.directory is not None:
        directory = args.directory.resolve()
        if directory.is_relative_to(Path(__file__).resolve().parents[1]):
            parser.error("Keep benchmark databases outside the repository.")
        directory.mkdir(parents=True, exist_ok=False)
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "batch_size": BATCH_SIZE,
                "ingest_repeats": args.ingest_repeats,
                "reads": args.reads,
            }
        ),
        flush=True,
    )
    with TemporaryDirectory(prefix="habiwise-benchmark-") as temporary:
        directory = Path(temporary).resolve() if args.directory is None else directory
        for size in args.sizes:
            print(
                json.dumps(benchmark(directory, size, args.ingest_repeats, args.reads)),
                flush=True,
            )


if __name__ == "__main__":
    main()
