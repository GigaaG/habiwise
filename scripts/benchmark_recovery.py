"""Offline incremental cost of KNMI gap recovery, reconciliation and fairness.

The workload is synthetic and fictional. It never connects to MQTT or KNMI EDR.
Desktop figures are not Raspberry Pi measurements (tracked under issue #50).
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
from statistics import median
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
from habiwise.provider_refresh import RefreshScope
from habiwise.recovery import horizon_start
from habiwise.time_integrity import Operation
from habiwise.weather_observations import (
    ObservationQuality,
    StationIdentity,
    WeatherObservation,
)

NOW = datetime(2026, 12, 15, 15, 3, 40, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
EVENTS = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
RECOVERY = knmi_refresh.RECOVERY_POLICY
STATIONS = tuple(f"0-20000-0-0{i:04d}" for i in range(1, knmi_refresh.MAX_STATIONS + 1))
LAST_DUE = datetime(2026, 12, 15, 14, 50, tzinfo=UTC)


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
                    " ".join(
                        str(row[3]) for row in db.execute(f"EXPLAIN QUERY PLAN {sql}")
                    )
                    for sql in statements
                    if sql.lstrip().upper().startswith("SELECT")
                    and any(
                        table in sql
                        for table in (
                            "FROM observations",
                            "historical_imports",
                            "notification_work",
                        )
                    )
                }
            )


def scopes(count: int) -> tuple[RefreshScope, ...]:
    return knmi_refresh.scopes(STATIONS[:count], ("ta", "ff"))


def acquisition(claim: Claim, at: datetime) -> TickAcquisition:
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


def event(valid: datetime) -> ProviderEvent:
    return ProviderEvent(
        knmi_notifications.SOURCE,
        hashlib.sha256(f"created-{valid.isoformat()}".encode()).hexdigest(),
        "created",
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - STEP,
        valid,
        None,
    )


def drain(archive: ObservationArchive, start: datetime, budget: int = 10) -> int:
    clock = Clock(start)
    requests = cycles = 0
    while archive.pending_work(1) and cycles < 20_000:
        result = run_cycle(
            archive,
            EVENTS,
            GATE,
            knmi_refresh.variables,
            lambda claim: acquisition(claim, clock()),
            clock=clock,
            sleep=clock.sleep,
            budget=budget,
        )
        requests += result.requests
        cycles += 1
        if result.requests == 0:
            clock.sleep(GATE.request_spacing.total_seconds())
    return requests


def populate(archive: ObservationArchive, days: int, stations: int) -> int:
    """Archive complete event-driven observations for every due tick."""
    selection = scopes(stations)
    first = LAST_DUE - STEP * (days * 144 - 1)
    for index in range(days * 144):
        archive.record_event(
            event(first + STEP * index), first + STEP * index, selection, EVENTS
        )
    return drain(archive, NOW + timedelta(hours=1))


def timed(call: Callable[[], object]) -> float:
    start = perf_counter()
    call()
    return (perf_counter() - start) * 1000


def size(path: Path) -> int:
    return path.stat().st_size


def check(path: Path) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if (
            db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchall()
        ):
            raise RuntimeError("SQLite integrity or foreign-key check failed.")


def missing_window(directory: Path, days: int, stations: int) -> dict[str, object]:
    path = directory / f"missing-{days}d-{stations}s.sqlite3"
    archive = ExplainingArchive(path)
    archive.initialize()
    since = max(LAST_DUE - STEP * (days * 144 - 1), horizon_start(NOW, RECOVERY))
    empty = size(path)
    calls = 0
    first_plans: list[str] = []
    durations: list[float] = []
    admitted = deferred = 0
    tracemalloc.start()
    while True:
        calls += 1
        plan = None

        def run() -> None:
            nonlocal plan
            plan = archive.plan_recovery(
                scopes(stations),
                NOW,
                RECOVERY,
                EVENTS,
                session=knmi_notifications.SOURCE,
                since=since if calls == 1 else None,
                admit=True,
            )

        durations.append(timed(run))
        if calls == 1:
            first_plans = archive.plan
        assert plan is not None
        admitted += plan.total
        deferred = plan.deferred
        if plan.total == 0:
            break
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    groups = plan_groups(archive.pending_work(EVENTS.max_pending_work), NOW, EVENTS)
    plans = first_plans
    repeat = timed(
        lambda: archive.plan_recovery(
            scopes(stations),
            NOW,
            RECOVERY,
            EVENTS,
            session=knmi_notifications.SOURCE,
            admit=True,
        )
    )
    check(path)
    return {
        "days": days,
        "stations": stations,
        "planning_calls": calls,
        "admitted": admitted,
        "deferred_by_pending_ceiling": deferred,
        "first_call_ms": durations[0],
        "total_ms": sum(durations),
        "repeat_call_ms": repeat,
        "planned_requests": len(groups),
        "ticks_per_request": admitted / len(groups) if groups else None,
        "added_bytes": size(path) - empty,
        "peak_python_bytes": peak,
        "plans": plans,
    }


def complete_archive(
    directory: Path, days: int, stations: int, repeats: int
) -> dict[str, object]:
    path = directory / f"complete-{days}d-{stations}s.sqlite3"
    archive = ExplainingArchive(path)
    archive.initialize()
    requests = populate(archive, days, stations)
    base = size(path)
    since = max(LAST_DUE - STEP * (days * 144 - 1), horizon_start(NOW, RECOVERY))
    coverage_scans = [
        timed(
            lambda: archive.plan_recovery(
                scopes(stations),
                NOW,
                RECOVERY,
                EVENTS,
                session=knmi_notifications.SOURCE,
                since=since,
                admit=False,
            )
        )
        for _ in range(repeats)
    ]
    plan = archive.plan_recovery(
        scopes(stations),
        NOW,
        RECOVERY,
        EVENTS,
        session=knmi_notifications.SOURCE,
        since=since,
        admit=True,
    )
    plans = archive.plan
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    steady = [
        timed(
            lambda: archive.plan_recovery(
                scopes(stations),
                NOW,
                RECOVERY,
                EVENTS,
                session=knmi_notifications.SOURCE,
                admit=True,
            )
        )
        for _ in range(repeats)
    ]
    idle_unchanged = hashlib.sha256(path.read_bytes()).hexdigest() == digest
    # A small recent gap in a large archive: the next two due ticks at one station.
    later = NOW + timedelta(minutes=25)
    gap = archive.plan_recovery(
        scopes(stations),
        later,
        RECOVERY,
        EVENTS,
        session=knmi_notifications.SOURCE,
        admit=True,
    )
    check(path)
    return {
        "days": days,
        "stations": stations,
        "archive_bytes": base,
        "acquisition_requests_to_fill": requests,
        "coverage_ticks_examined": sum(scope.examined for scope in plan.scopes),
        "coverage_ticks_missing": sum(scope.missing for scope in plan.scopes),
        "coverage_scan_preview_ms": median(coverage_scans),
        "steady_state_idle_ms": median(steady),
        "idle_calls_leave_file_unchanged": idle_unchanged,
        "small_gap_after_idle": gap.total,
        "plans": plans,
    }


def mixed_fairness(directory: Path, claims: int) -> dict[str, object]:
    """Serve one claim per invocation while a recovery backlog and new events coexist."""
    path = directory / "fairness.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    archive.plan_recovery(
        scopes(1),
        NOW,
        RECOVERY,
        EVENTS,
        session=knmi_notifications.SOURCE,
        since=LAST_DUE - STEP * 999,
        admit=True,
    )
    served = {"event": 0, "recovery": 0}
    clock = Clock(NOW + timedelta(minutes=2))
    for index in range(claims):
        archive.record_event(
            event(LAST_DUE + STEP * (index + 1)), clock.now, scopes(1), EVENTS
        )
        clock.now += EVENTS.coalesce + timedelta(seconds=1)
        reopened = ObservationArchive(path)  # one process per claim
        clock.now = max(clock.now, LAST_DUE + STEP * (index + 1))
        result = reopened.claim_work(clock.now, EVENTS, GATE, oldest=False)
        if result.claim is None:
            clock.sleep(GATE.request_spacing.total_seconds())
            continue
        served[result.claim.group.origin] += 1
        data = acquisition(result.claim, clock())
        reopened.finish_work(
            result.claim,
            clock(),
            EVENTS,
            data,
            {i.valid_at: "complete" for i in result.claim.group.items},
        )
        clock.sleep(GATE.request_spacing.total_seconds() + 1)
    check(path)
    return {
        "invocations": claims,
        "served": served,
        "recovery_share": served["recovery"] / max(sum(served.values()), 1),
        "recovery_work_left": len(archive.pending_work(EVENTS.max_pending_work)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--archive-days", type=int, default=7, help="complete archive")
    parser.add_argument(
        "--large-days", type=int, default=28, help="one-station archive, at most 34"
    )
    args = parser.parse_args()
    if (
        min(args.repeats, args.archive_days, args.large_days) < 1
        or args.archive_days > 7
        or args.large_days > 34
    ):
        parser.error("Use positive sizes, at most 7 and 34 archive days.")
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
    with TemporaryDirectory(prefix="habiwise-recovery-benchmark-") as temporary:
        directory = Path(temporary)
        for days, stations in ((1, 1), (7, 4)):
            print(json.dumps(missing_window(directory, days, stations)), flush=True)
        for days, stations in dict.fromkeys(
            ((args.archive_days, 4), (args.archive_days, 1), (args.large_days, 1))
        ):
            print(
                json.dumps(complete_archive(directory, days, stations, args.repeats)),
                flush=True,
            )
        print(json.dumps(mixed_fairness(directory, 40)), flush=True)


if __name__ == "__main__":
    main()
