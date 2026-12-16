"""Offline incremental cost of KNMI event receipt, planning and coalesced collection.

The workload is synthetic and fictional. It never connects to MQTT or KNMI EDR.
"""

import argparse
import hashlib
import json
import platform
import sqlite3
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter

from habiwise import knmi_edr, knmi_notifications, knmi_refresh
from habiwise.event_collection import (
    Claim,
    ProviderEvent,
    TickAcquisition,
    plan_groups,
    run_cycle,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.time_integrity import Operation
from habiwise.weather_observations import (
    ObservationQuality,
    StationIdentity,
    WeatherObservation,
)

START = datetime(2026, 1, 5, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
POLICY = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
STATIONS = tuple(f"0-20000-0-0{i:04d}" for i in range(1, knmi_refresh.MAX_STATIONS + 1))
PARAMETERS = ("ta", "ff")
SCOPES = knmi_refresh.scopes(STATIONS, PARAMETERS)


def events(days: int, updates: int) -> Iterator[tuple[ProviderEvent, datetime]]:
    """Yield a created event per tick and an updated event for every n-th tick."""
    for tick in range(days * 24 * 6):
        valid = START + (tick + 1) * STEP
        for kind, delay in (("created", 3), ("updated", 33)):
            if kind == "updated" and (updates == 0 or tick % updates):
                continue
            name = f"{kind}-{valid.isoformat()}"
            yield (
                ProviderEvent(
                    knmi_notifications.SOURCE,
                    hashlib.sha256(name.encode()).hexdigest(),
                    kind,
                    f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
                    valid - STEP,
                    valid,
                    valid + timedelta(minutes=delay - 1),
                ),
                valid + timedelta(minutes=delay),
            )


def acquisition(claim: Claim, at: datetime) -> TickAcquisition:
    """Report every claimed tick with numeric values."""
    group = claim.group
    station = StationIdentity(knmi_edr.PROVIDER, group.station_id)
    ticks = frozenset(item.valid_at for item in group.items)
    return TickAcquisition(
        station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        at,
        tuple(
            WeatherObservation(
                station,
                knmi_refresh.PARAMETERS[name],
                float(index),
                tick,
                at,
                quality=ObservationQuality.UNKNOWN,
            )
            for tick in sorted(ticks)
            for index, name in enumerate(group.parameters)
        ),
        ticks,
    )


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class ExplainingArchive(ObservationArchive):
    """Trace one public call to obtain the SQL plans SQLite actually chose."""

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
            self.plan = sorted(
                {
                    str(row[3])
                    for sql in statements
                    if sql.lstrip().upper().startswith(("SELECT", "UPDATE", "DELETE"))
                    and "notification" in sql
                    for row in db.execute(f"EXPLAIN QUERY PLAN {sql}")
                }
            )


def timed(call: Callable[[], object]) -> float:
    start = perf_counter()
    call()
    return (perf_counter() - start) * 1000


def summary(samples: list[float]) -> dict[str, float]:
    return {
        "median_ms": median(samples),
        "p95_ms": quantiles(samples, n=20)[-1] if len(samples) > 1 else samples[0],
        "per_s": len(samples) / (sum(samples) / 1000),
    }


def pages(path: Path) -> dict[str, int]:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return {
            "bytes": path.stat().st_size,
            "pages": db.execute("PRAGMA page_count").fetchone()[0],
            "free_pages": db.execute("PRAGMA freelist_count").fetchone()[0],
        }


def check(path: Path) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchall()
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
    if integrity != [("ok",)] or violations:
        raise RuntimeError("SQLite integrity or foreign-key check failed.")


def collection(directory: Path, days: int, updates: int) -> dict[str, object]:
    path = directory / "collection.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    empty = pages(path)
    workload = list(events(days, updates))

    receipts = [
        timed(lambda e=event, r=received: archive.record_event(e, r, SCOPES, POLICY))
        for event, received in workload
    ]
    received = pages(path)
    late = workload[-1][1] + timedelta(hours=1)
    duplicates = [
        timed(lambda e=event: archive.record_event(e, late, SCOPES, POLICY))
        for event, _ in workload
    ]
    replayed = pages(path)
    work = len(archive.pending_work(POLICY.max_pending_work))

    clock = Clock(late + POLICY.coalesce)
    requests = cycles = 0
    start = perf_counter()
    while archive.pending_work(1) and cycles < 10_000:
        result = run_cycle(
            archive,
            POLICY,
            GATE,
            knmi_refresh.variables,
            lambda claim: acquisition(claim, clock()),
            clock=clock,
            sleep=clock.sleep,
            budget=10,
        )
        requests += result.requests
        cycles += 1
        if result.requests == 0:
            clock.sleep(GATE.request_spacing.total_seconds())
    processing_s = perf_counter() - start
    processed = pages(path)
    status = archive.collection_summary(knmi_refresh.SOURCE, clock(), POLICY)

    pruned = archive.prune_notifications(
        clock() + POLICY.retention + timedelta(days=1), POLICY
    )
    check(path)
    return {
        "stations": len(STATIONS),
        "parameters": len(PARAMETERS),
        "events": len(workload),
        "work_items": work,
        "receipt": summary(receipts),
        "duplicate": summary(duplicates),
        "requests": requests,
        "backlog_replay_work_items_per_request": work / requests if requests else None,
        "cycles": cycles,
        "processing_s": processing_s,
        "work_after": status.work,
        "pruned_in_one_batch": pruned,
        "storage": {
            "empty": empty,
            "after_receipt": received,
            "after_duplicate_replay": replayed,
            "after_processing": processed,
            "receipt_bytes_per_event": (received["bytes"] - empty["bytes"])
            / len(workload),
        },
    }


def streaming(directory: Path, days: int, late: timedelta) -> dict[str, object]:
    """Run one cycle per tick after the coalescing deadline, as an explicit loop would.

    Per tick a created event arrives, followed 30 seconds later by an update of
    the same file, as in the maintainer's live sample. Every sixth tick also gets
    an update of the previous file, offset by `late` from the created event.
    """
    archive = ObservationArchive(
        directory / f"streaming-{late.total_seconds():+.0f}.sqlite3"
    )
    archive.initialize()
    clock = Clock(START)
    events = requests = ticks = 0
    per_cycle: list[int] = []
    left: list[int] = []

    def receive(kind: str, valid: datetime, at: datetime) -> None:
        nonlocal events
        name = f"{kind}-{valid.isoformat()}-{at.isoformat()}"
        event = ProviderEvent(
            knmi_notifications.SOURCE,
            hashlib.sha256(name.encode()).hexdigest(),
            kind,
            f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
            valid - STEP,
            valid,
            at,
        )
        archive.record_event(event, at, SCOPES, POLICY)
        events += 1

    for tick in range(days * 24 * 6):
        valid = START + (tick + 1) * STEP
        created = valid + timedelta(minutes=3)
        arrivals = [
            ("created", valid, created),
            ("updated", valid, created + timedelta(seconds=30)),
        ]
        if tick and tick % 6 == 0:
            arrivals.append(("updated", valid - STEP, created + late))
        for kind, window, at in sorted(arrivals, key=lambda arrival: arrival[2]):
            receive(kind, window, at)
        clock.now = created + POLICY.coalesce + timedelta(seconds=1)
        result = run_cycle(
            archive,
            POLICY,
            GATE,
            knmi_refresh.variables,
            lambda claim: acquisition(claim, clock()),
            clock=clock,
            sleep=clock.sleep,
            budget=10,
        )
        requests += result.requests
        per_cycle.append(result.requests)
        left.append(len(archive.pending_work(POLICY.max_pending_work)))
        ticks += 1
    status = archive.collection_summary(knmi_refresh.SOURCE, clock(), POLICY)
    return {
        "late_update_offset_s": late.total_seconds(),
        "ticks": ticks,
        "events": events,
        "stations": len(STATIONS),
        "requests": requests,
        "requests_one_per_event_and_station": events * len(STATIONS),
        "requests_per_tick_and_station": requests / (ticks * len(STATIONS)),
        "max_requests_per_cycle": max(per_cycle),
        "cycles_by_requests": {n: per_cycle.count(n) for n in sorted(set(per_cycle))},
        "max_pending_after_cycle": max(left),
        "work_after": status.work,
    }


def backlog(directory: Path, days: int, repeats: int) -> dict[str, object]:
    path = directory / "backlog.sqlite3"
    archive = ExplainingArchive(path)
    archive.initialize()
    workload = list(events(days, 0))
    for event, received in workload:
        archive.record_event(event, received, SCOPES, POLICY)
    now = workload[-1][1] + POLICY.coalesce
    items = archive.pending_work(POLICY.max_pending_work)

    planning = [
        timed(
            lambda: plan_groups(
                archive.pending_work(POLICY.max_pending_work), now, POLICY
            )
        )
        for _ in range(repeats)
    ]
    tracemalloc.start()
    groups = plan_groups(archive.pending_work(POLICY.max_pending_work), now, POLICY)
    planning_peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    status_ms = [
        timed(lambda: archive.collection_summary(knmi_refresh.SOURCE, now, POLICY))
        for _ in range(repeats)
    ]

    plans: dict[str, list[str]] = {}
    extra, _ = next(events(1, 0))
    archive.record_event(
        ProviderEvent(
            extra.source,
            "f" * 64,
            "created",
            extra.filename,
            extra.interval_start,
            extra.valid_at,
            None,
        ),
        now,
        SCOPES,
        POLICY,
    )
    plans["record_event_new"] = archive.plan
    archive.record_event(extra, now, SCOPES, POLICY)
    plans["record_event_duplicate"] = archive.plan
    archive.collection_summary(knmi_refresh.SOURCE, now, POLICY)
    plans["collection_summary"] = archive.plan
    claim_ms = timed(lambda: archive.claim_work(now, POLICY, GATE, oldest=False))
    plans["claim_work"] = archive.plan
    archive.prune_notifications(now, POLICY)
    plans["prune_notifications"] = archive.plan
    check(path)
    return {
        "pending_work": len(items),
        "groups": len(groups),
        "plan_ms": median(planning),
        "plan_peak_python_bytes": planning_peak,
        "claim_ms": claim_ms,
        "status_ms": median(status_ms),
        "bytes": path.stat().st_size,
        "plans": plans,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=1, help="processed workload")
    parser.add_argument(
        "--updates", type=int, default=10, help="send an update for every n-th tick"
    )
    parser.add_argument(
        "--backlog-days", type=int, default=8, help="pending planning workload"
    )
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    ticks = args.backlog_days * 24 * 6 * len(STATIONS)
    if (
        min(args.days, args.backlog_days, args.repeats) < 1
        or args.updates < 0
        or ticks > POLICY.max_pending_work
    ):
        parser.error(
            "Use positive sizes and a backlog within the pending work limit "
            f"({POLICY.max_pending_work} work items)."
        )
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            }
        ),
        flush=True,
    )
    with TemporaryDirectory(prefix="habiwise-event-benchmark-") as temporary:
        directory = Path(temporary)
        for late in (timedelta(seconds=-1), timedelta(seconds=40)):
            print(json.dumps(streaming(directory, args.days, late)), flush=True)
        print(json.dumps(collection(directory, args.days, args.updates)), flush=True)
        print(
            json.dumps(backlog(directory, args.backlog_days, args.repeats)), flush=True
        )


if __name__ == "__main__":
    main()
