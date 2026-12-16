"""Commit-time clock checks and invocation-owned settlement.

A transaction that needs current clock trust is checked again immediately before
it commits. Accounting that survives a lost clock (`SETTLE`) covers only the
reservations, claims and holds the invocation itself committed.
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from _time_support import (
    EVENTS,
    RECOVERY,
    SELECTION,
    SOURCE,
    T0,
    TICK,
    Clocks,
    event,
    snapshot,
)
from test_time_integrity_transactions import (
    DAY,
    GATE,
    STATION,
    SYNC,
    WRITES,
    scope,
    trusted,
)

from habiwise import knmi_edr, knmi_refresh, observation_archive, time_integrity
from habiwise.event_collection import TickAcquisition, assess
from habiwise.home import Coordinates
from habiwise.observation_archive import (
    FUTURE_MARGIN,
    ObservationArchive,
    _read_evidence,
)
from habiwise.provider_refresh import AcquisitionFailure, RefreshCompletion
from habiwise.time_integrity import ClockRefused, Operation
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import WeatherObservation, WeatherStation

# --- Commit boundary --------------------------------------------------------------------------


def step_after_authorization(
    monkeypatch: pytest.MonkeyPatch, clocks: Clocks, delta: timedelta
) -> None:
    """Step the wall clock after a transaction was authorized and before it commits."""
    original = observation_archive._authorize

    def authorize(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        clocks.step(delta)
        return result

    monkeypatch.setattr(observation_archive, "_authorize", authorize)


# Writes that need a trusted or attested clock, so a step must undo them.
COMMIT_CHECKED = sorted(set(WRITES) - {"prune_notifications"})


@pytest.mark.parametrize("write", COMMIT_CHECKED)
def test_a_step_between_authorization_and_commit_rolls_the_transaction_back(
    archive: ObservationArchive,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    write: str,
) -> None:
    clocks, guard = trusted()
    before = snapshot(database)
    step_after_authorization(monkeypatch, clocks, 30 * DAY)
    with time_integrity.active(guard), pytest.raises(ClockRefused) as refused:
        WRITES[write](archive)
    assert refused.value.boundary
    assert "clock-stepped" in refused.value.assessment.reasons
    assert snapshot(database) == before, "nothing of the transaction committed"


def test_recovery_planning_that_loses_trust_before_commit_returns_status_three(
    clocks: Clocks,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The independent review's case: a step after entry, before planning committed."""
    from test_time_integrity_commands import REFUSED, main

    clocks.sync = SYNC
    assert main(database, "init") == 0
    before = snapshot(database)
    step_after_authorization(monkeypatch, clocks, 30 * DAY)
    capsys.readouterr()
    assert main(database, "recover-knmi", *SELECTION, "--admit") == REFUSED
    assert "refused during the run" in capsys.readouterr().err
    assert snapshot(database) == before


def test_a_step_cannot_commit_a_planned_admission_even_with_admitted_work(
    archive: ObservationArchive,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clocks, guard = trusted()
    with time_integrity.active(guard):
        archive.plan_recovery(
            [scope()], T0, RECOVERY, EVENTS, session=SOURCE, admit=True
        )
    committed = snapshot(database)
    step_after_authorization(monkeypatch, clocks, 30 * DAY)
    with time_integrity.active(guard), pytest.raises(ClockRefused):
        archive.plan_recovery(
            [scope()],
            T0 + timedelta(days=2),
            RECOVERY,
            EVENTS,
            session=SOURCE,
            admit=True,
        )
    assert snapshot(database) == committed, "the valid committed state is preserved"


def test_a_transaction_is_not_judged_by_its_own_uncommitted_stamps(
    archive: ObservationArchive,
) -> None:
    """Planning stamps `scanned_at` and leases; the commit check must not read them."""
    clocks, guard = trusted()
    with time_integrity.active(guard):
        for hours in range(3):
            clocks.run(3600)
            archive.plan_recovery(
                [scope()],
                guard.now(),
                RECOVERY,
                EVENTS,
                session=SOURCE,
                since=T0 - 2 * DAY,
                admit=True,
            )
            archive.record_event(
                event(TICK + hours * knmi_edr.HISTORY_STEP),
                guard.now(),
                (scope(),),
                EVENTS,
            )
        result = archive.claim_work(guard.now(), EVENTS, GATE, oldest=False)
    assert result.decision in ("reserved", "idle", "spacing")


def test_a_losing_synchronization_between_authorization_and_commit_rolls_back(
    archive: ObservationArchive,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clocks, guard = trusted()
    original = observation_archive._authorize

    def authorize(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        clocks.sync = time_integrity.SyncEvidence.UNKNOWN
        return result

    monkeypatch.setattr(observation_archive, "_authorize", authorize)
    before = snapshot(database)
    with time_integrity.active(guard), pytest.raises(ClockRefused):
        archive.record_event(event(TICK), T0, (scope(),), EVENTS)
    assert snapshot(database) == before


def test_settlement_of_an_owned_reservation_still_commits_after_a_step(
    archive: ObservationArchive,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clocks, guard = trusted()
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (target,), EVENTS)
    with time_integrity.active(guard):
        claim = archive.claim_work(guard.now, EVENTS, GATE, oldest=False).claim
        assert claim is not None
        step_after_authorization(monkeypatch, clocks, 30 * DAY)
        outcome = archive.fail_work(
            claim, guard.now(), EVENTS, GATE, AcquisitionFailure("timeout")
        )
    assert outcome.result == "timeout"
    with closing(sqlite3.connect(database)) as db:
        (held,) = db.execute(
            "SELECT COUNT(*) FROM refresh_sources WHERE reserved_until IS NOT NULL"
        ).fetchone()
    assert held == 0


# --- Availability evidence written by another process ------------------------------------------


def deep_latest(database: Path) -> datetime:
    with closing(sqlite3.connect(database)) as db:
        (value,) = db.execute(
            "SELECT MAX(available_at) FROM observation_retrievals"
        ).fetchone()
    return datetime.fromisoformat(value)


def shallow_latest(archive: ObservationArchive) -> datetime:
    with archive._connect() as db:
        evidence = _read_evidence(db, T0, FUTURE_MARGIN)
    assert evidence.high_water is not None
    return evidence.high_water


def reading(at: datetime) -> WeatherObservation:
    return WeatherObservation(
        STATION.identity, WeatherVariable.TEMPERATURE, 1.0, TICK, at
    )


def write_by_ingest(archive: ObservationArchive, clocks: Clocks) -> None:
    archive.ingest([STATION], [reading(clocks.wall)], station_retrieved_at=clocks.wall)


def write_by_finish_work(archive: ObservationArchive, clocks: Clocks) -> None:
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), clocks.wall, (target,), EVENTS)
    clocks.run(120)
    claim = archive.claim_work(clocks.wall, EVENTS, GATE, oldest=False).claim
    assert claim is not None
    readings = (
        WeatherObservation(
            target.station, knmi_refresh.PARAMETERS["ta"], 1.0, TICK, clocks.wall
        ),
    )
    stored = TickAcquisition(
        target.station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        clocks.wall,
        readings,
        frozenset({TICK}),
    )
    verdict = assess(claim.group, knmi_refresh.variables(("ta",)), stored)
    assert archive.finish_work(claim, clocks.wall, EVENTS, stored, verdict).result == (
        "stored"
    )


def write_by_refresh(archive: ObservationArchive, clocks: Clocks) -> None:
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    reserved = archive.reserve_refresh(target, clocks.wall, knmi_refresh.POLICY)
    assert reserved.reserved_at is not None
    from habiwise.provider_refresh import Acquisition

    acquisition = Acquisition(
        clocks.wall,
        station_for(target),
        (
            WeatherObservation(
                target.station, knmi_refresh.PARAMETERS["ta"], 1.0, TICK, clocks.wall
            ),
        ),
    )
    archive.finish_refresh(
        target,
        reserved.reserved_at,
        RefreshCompletion("stored", "ok", response_at=clocks.wall),
        acquisition,
        clock=lambda: clocks.wall,
    )


def station_for(target: Any) -> WeatherStation:
    return WeatherStation(target.station, "A", Coordinates(51.5, 5.2))


@pytest.mark.parametrize(
    "write", [write_by_ingest, write_by_finish_work, write_by_refresh]
)
def test_every_writer_of_an_availability_stamp_also_writes_an_indexed_one(
    archive: ObservationArchive,
    database: Path,
    write: Callable[[ObservationArchive, Clocks], None],
) -> None:
    """The cheap in-transaction evidence suffices only while this holds.

    `observation_retrievals.available_at` is read only at startup, because no
    index leads with it. Every writer of that stamp must also write an indexed,
    in-transaction-readable stamp at least as late (within the tolerance), so a
    second process that wrote availability after startup is still seen by every
    later write. This test fixes that invariant for each writer.
    """
    clocks = Clocks()
    clocks.sync = SYNC
    clocks.step(30 * DAY)  # a fast clock stamps the availability
    guard = clocks.guard()
    with time_integrity.active(guard):
        write(archive, clocks)
    stamped = deep_latest(database)
    assert stamped > T0 + 29 * DAY
    assert shallow_latest(archive) >= stamped - time_integrity.TOLERANCE


def test_availability_written_by_another_process_after_startup_is_seen_by_the_next_write(
    archive: ObservationArchive,
    database: Path,
) -> None:
    fast = Clocks()
    fast.sync = SYNC
    fast.step(30 * DAY)
    with time_integrity.active(fast.guard()):
        write_by_finish_work(archive, fast)
    clocks, guard = trusted()  # an invocation on the corrected clock
    before = snapshot(database)
    with time_integrity.active(guard), pytest.raises(ClockRefused) as refused:
        archive.record_event(
            event(TICK + 6 * knmi_edr.HISTORY_STEP), T0, (scope(),), EVENTS
        )
    assert "behind-recorded-history" in refused.value.assessment.reasons
    assert snapshot(database) == before


# --- Invocation-owned settlement ----------------------------------------------------------------


def lost(clocks: Clocks) -> None:
    clocks.step(30 * DAY)


def test_an_unrelated_invocations_gate_reservation_cannot_be_released(
    archive: ObservationArchive,
    database: Path,
) -> None:
    first, one = trusted()
    with time_integrity.active(one):
        theirs = archive.reserve_source("kmds", first.wall, GATE)
    assert theirs.attempted_at is not None
    clocks, mine = trusted()  # a later, initially trusted invocation
    with time_integrity.active(mine):
        archive.reserve_source("other-source", clocks.wall, GATE)
        lost(clocks)
        before = snapshot(database)
        with pytest.raises(ClockRefused) as refused:
            archive.release_source(
                "kmds", theirs.attempted_at, RefreshCompletion("stored", "ok")
            )
    assert refused.value.operation is Operation.SETTLE
    assert snapshot(database) == before, "the other reservation is untouched"


def test_an_unrelated_work_claim_cannot_be_failed_by_another_invocation(
    archive: ObservationArchive,
    database: Path,
) -> None:
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (target,), EVENTS)
    first, one = trusted()
    with time_integrity.active(one):
        claim = archive.claim_work(one.now, EVENTS, GATE, oldest=False).claim
    assert claim is not None
    clocks, mine = trusted()
    with time_integrity.active(mine):
        archive.reserve_source("my-own-source", clocks.wall, GATE)
        lost(clocks)
        before = snapshot(database)
        with pytest.raises(ClockRefused):
            archive.fail_work(claim, mine.now(), EVENTS, GATE, AcquisitionFailure("x"))
    assert snapshot(database) == before


def test_a_refresh_reservation_of_another_invocation_cannot_be_completed(
    archive: ObservationArchive,
    database: Path,
) -> None:
    first, one = trusted()
    with time_integrity.active(one):
        reserved = archive.reserve_refresh(scope("A"), one.now, GATE)
    assert reserved.reserved_at is not None
    clocks, mine = trusted()
    with time_integrity.active(mine):
        archive.reserve_refresh(scope("B"), mine.now, GATE)
        lost(clocks)
        before = snapshot(database)
        with pytest.raises(ClockRefused):
            archive.finish_refresh(
                scope("A"),
                reserved.reserved_at,
                RefreshCompletion("failed", "failed"),
            )
    assert snapshot(database) == before


def test_connection_holds_of_other_invocations_cannot_be_cleared_or_replaced(
    archive: ObservationArchive,
    database: Path,
) -> None:
    clocks, one = trusted()
    failed_at = T0 - timedelta(minutes=30)
    with time_integrity.active(one):
        archive.notification_session(SOURCE, clocks.wall)
        archive.record_connection_failure(
            SOURCE, failed_at, "transient", timedelta(hours=1), failures=2
        )
    later, mine = trusted()
    with time_integrity.active(mine):
        lost(later)
        before = snapshot(database)
        with pytest.raises(ClockRefused):
            archive.clear_connection_hold(SOURCE, failed_at)
        with pytest.raises(ClockRefused):
            archive.record_connection_failure(
                SOURCE, mine.now(), "transient", timedelta(minutes=5), failures=1
            )
    assert snapshot(database) == before


def test_an_invocation_settles_its_own_records_after_losing_the_clock(
    archive: ObservationArchive,
    database: Path,
) -> None:
    clocks, guard = trusted()
    with time_integrity.active(guard):
        gate = archive.reserve_source("kmds", clocks.wall, GATE)
        archive.notification_session(SOURCE, clocks.wall)
        lost(clocks)
        archive.release_source(
            "kmds", gate.attempted_at or clocks.wall, RefreshCompletion("stored", "ok")
        )
        stamp = guard.now()
        archive.record_connection_failure(
            SOURCE, stamp, "transient", timedelta(minutes=5), failures=1
        )
        archive.clear_connection_hold(SOURCE, stamp)  # its own hold, cleared again
        assert archive.connection_failures(SOURCE) == 0


def test_the_settlement_exception_authorizes_nothing_else(
    archive: ObservationArchive,
    database: Path,
) -> None:
    """An invocation that owns a reservation still cannot start anything new."""
    clocks, guard = trusted()
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (target,), EVENTS)
    with time_integrity.active(guard):
        claim = archive.claim_work(guard.now, EVENTS, GATE, oldest=False).claim
        archive.notification_session(SOURCE, clocks.wall)
        assert claim is not None
        lost(clocks)
        before = snapshot(database)
        refused: dict[str, bool] = {}
        attempts: dict[str, Callable[[ObservationArchive], object]] = {
            **WRITES,
            "ingest": lambda a: a.ingest(
                [STATION], [reading(T0)], station_retrieved_at=T0
            ),
            "reserve_refresh": lambda a: a.reserve_refresh(scope("B"), guard.now, GATE),
            "finish_work": lambda a: a.finish_work(
                claim,
                guard.now,
                EVENTS,
                TickAcquisition(
                    target.station,
                    knmi_edr.COLLECTION,
                    knmi_edr.DATASET_VERSION,
                    T0,
                    (),
                    frozenset(),
                ),
                {},
            ),
        }
        for name, write in attempts.items():
            try:
                write(archive)
            except ClockRefused:
                refused[name] = True
            else:
                refused[name] = False
    assert all(refused.values()), [name for name, ok in refused.items() if not ok]
    assert snapshot(database) == before


def test_a_reservation_that_failed_to_commit_is_not_owned(
    archive: ObservationArchive,
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clocks, guard = trusted()
    original = observation_archive._authorize

    def authorize(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        clocks.step(30 * DAY)
        return result

    monkeypatch.setattr(observation_archive, "_authorize", authorize)
    with time_integrity.active(guard):
        with pytest.raises(ClockRefused):
            archive.reserve_source("kmds", clocks.wall, GATE)
        monkeypatch.undo()
        with pytest.raises(ClockRefused):
            archive.release_source("kmds", T0, RefreshCompletion("stored", "ok"))
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT COUNT(*) FROM refresh_sources").fetchone() == (0,)
