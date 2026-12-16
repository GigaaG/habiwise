"""Offline cost of the clock-trust checks on durable archive transactions.

The workload is synthetic and fictional. It never connects to MQTT or KNMI EDR and
reads no real clock synchronization state: guards use fake wall and monotonic
clocks and a fixed synchronization probe. Each timed call runs once without a
guard (library use) and once under an active guard, so the difference is the cost
of the checks. Desktop figures are not Raspberry Pi measurements (issue #50).

Scenarios per archive size: idle planning, coverage preview, recovery admission,
event receipt, acquisition reservation, guarded settlement and the shallow and
deep time-evidence reads. Archive growth is the number of processed days.
"""

import argparse
import hashlib
import json
import platform
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from _benchmark_environment import platform_label

from habiwise import knmi_edr, knmi_notifications, knmi_refresh, time_integrity
from habiwise.event_collection import Claim, ProviderEvent, TickAcquisition
from habiwise.observation_archive import (
    FUTURE_MARGIN,
    ObservationArchive,
    _read_evidence,
)
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.time_integrity import Evidence, SyncEvidence, TimeGuard
from habiwise.weather_observations import (
    ObservationQuality,
    StationIdentity,
    WeatherObservation,
)

START = datetime(2026, 12, 1, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
EVENTS = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
RECOVERY = knmi_refresh.RECOVERY_POLICY
STATIONS = tuple(f"0-20000-0-0{i:04d}" for i in range(1, knmi_refresh.MAX_STATIONS + 1))
SCOPES = knmi_refresh.scopes(STATIONS, ("ta", "ff"))


class Clock:
    """A fake clock that moves only when the benchmark moves it."""

    def __init__(self, now: datetime) -> None:
        self.origin = self.now = now

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return (self.now - self.origin).total_seconds()

    def guard(self) -> TimeGuard:
        """A synchronized guard whose wall and monotonic time advance together."""
        return TimeGuard(
            wall=self,
            monotonic=self.monotonic,
            probe=lambda: SyncEvidence.SYNCHRONIZED,
            evidence=Evidence(),
        )


def timed(call: Callable[[], object], guard: TimeGuard | None) -> float:
    start = perf_counter()
    if guard is None:
        call()
    else:
        with time_integrity.active(guard):
            call()
    return (perf_counter() - start) * 1000


def compare(
    name: str, call: Callable[[], object], clock: Clock, repeats: int
) -> dict[str, object]:
    """Median milliseconds without and with a guard, for a repeatable call.

    The shared fake clock advances before every call, so each call stamps newer
    times than the archive already holds, as a running installation does.
    """
    plain: list[float] = []
    guarded: list[float] = []
    for samples, use_guard in ((plain, False), (guarded, True)):
        for _ in range(repeats):
            clock.now += timedelta(minutes=20)
            samples.append(timed(call, clock.guard() if use_guard else None))
    return {
        "name": name,
        "plain_ms": round(median(plain), 3),
        "guarded_ms": round(median(guarded), 3),
        "overhead_ms": round(median(guarded) - median(plain), 3),
    }


def event(valid: datetime, kind: str = "created") -> ProviderEvent:
    name = f"{kind}-{valid.isoformat()}"
    return ProviderEvent(
        knmi_notifications.SOURCE,
        hashlib.sha256(name.encode()).hexdigest(),
        kind,
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - STEP,
        valid,
        None,
    )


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


def build(path: Path, days: int) -> tuple[ObservationArchive, Clock]:
    """An archive with `days` of received, processed and recorded collection."""
    archive = ObservationArchive(path)
    archive.initialize()
    clock = Clock(START)
    with time_integrity.active(clock.guard()):
        for tick in range(days * 24 * 6):
            valid = START + (tick + 1) * STEP
            clock.now = valid + timedelta(minutes=3)
            archive.record_event(event(valid), clock.now, SCOPES, EVENTS)
        clock.now = START + timedelta(days=days, minutes=10)
        while archive.pending_work(1):
            result = archive.claim_work(clock.now, EVENTS, GATE, oldest=True)
            if result.claim is None:
                clock.now += GATE.request_spacing + timedelta(seconds=1)
                continue
            claim = result.claim
            assessment = {item.valid_at: "complete" for item in claim.group.items}
            archive.finish_work(
                claim,
                clock.now,
                EVENTS,
                acquisition(claim, clock.now),
                assessment,
            )
            clock.now += GATE.request_spacing + timedelta(seconds=1)
    clock.now += timedelta(hours=1)
    return archive, clock


def scenario(directory: Path, days: int, repeats: int) -> dict[str, object]:
    path = directory / f"time-{days}d.sqlite3"
    archive, clock = build(path, days)
    rows: list[dict[str, object]] = []
    counter = iter(range(10_000_000))

    rows.append(
        compare(
            "idle planning (preview, nothing missing)",
            lambda: archive.plan_recovery(SCOPES, clock.now, RECOVERY, EVENTS),
            clock,
            repeats,
        )
    )
    rows.append(
        compare(
            "coverage preview (one gap since the last scan)",
            lambda: archive.plan_recovery(SCOPES, clock.now, RECOVERY, EVENTS),
            clock,
            repeats,
        )
    )
    rows.append(
        compare(
            "recovery admission (admit)",
            lambda: archive.plan_recovery(
                SCOPES, clock.now, RECOVERY, EVENTS, admit=True
            ),
            clock,
            repeats,
        )
    )

    def receive() -> None:
        valid = clock.now - timedelta(seconds=next(counter) + 1)
        archive.record_event(event(valid), clock.now, SCOPES, EVENTS)

    rows.append(compare("event receipt", receive, clock, repeats))

    def reserve_and_settle(settle: str) -> Callable[[], object]:
        def run() -> None:
            valid = clock.now - timedelta(minutes=5, seconds=next(counter))
            archive.record_event(event(valid), clock.now, SCOPES, EVENTS)
            clock.now += EVENTS.coalesce + timedelta(seconds=1)
            result = archive.claim_work(clock.now, EVENTS, GATE, oldest=True)
            if result.claim is None:
                return
            claim = result.claim
            if settle == "finish":
                archive.finish_work(
                    claim,
                    clock.now,
                    EVENTS,
                    acquisition(claim, clock.now),
                    {item.valid_at: "complete" for item in claim.group.items},
                )
            else:
                archive.fail_work(
                    claim,
                    clock.now,
                    EVENTS,
                    GATE,
                    AcquisitionFailure("timeout", source_wide=False),
                )

        return run

    rows.append(
        compare(
            "event receipt + reservation + guarded settlement (stored)",
            reserve_and_settle("finish"),
            clock,
            repeats,
        )
    )
    rows.append(
        compare(
            "event receipt + reservation + guarded settlement (failure)",
            reserve_and_settle("fail"),
            clock,
            repeats,
        )
    )

    def evidence(deep: bool) -> Callable[[], object]:
        def read() -> object:
            with archive._connect() as db:
                return _read_evidence(db, clock.now, FUTURE_MARGIN, deep=deep)

        return read

    shallow = [timed(evidence(False), None) for _ in range(repeats)]
    deep = [timed(evidence(True), None) for _ in range(repeats)]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        counts = {
            table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "notification_events",
                "notification_work",
                "observations",
                "observation_retrievals",
            )
        }
    return {
        "archive_days": days,
        "rows": counts,
        "bytes": path.stat().st_size,
        "transactions": rows,
        "evidence_shallow_ms": round(median(shallow), 3),
        "evidence_deep_ms": round(median(deep), 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument(
        "--days", type=int, nargs="+", default=[1, 7], help="archive sizes in days"
    )
    args = parser.parse_args()
    if args.repeats < 1 or any(not 1 <= days <= 8 for days in args.days):
        parser.error("Use positive repeats and archive sizes from 1 to 8 days.")
    print(
        json.dumps(
            {
                "platform": platform_label(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            }
        ),
        flush=True,
    )
    with TemporaryDirectory(prefix="habiwise-time-benchmark-") as temporary:
        for days in args.days:
            print(json.dumps(scenario(Path(temporary), days, args.repeats)), flush=True)


if __name__ == "__main__":
    main()
