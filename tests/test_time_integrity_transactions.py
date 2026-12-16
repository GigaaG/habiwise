"""Clock trust at the durable decision boundaries, with evidence read inside each transaction."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _time_support import (
    EVENTS,
    RECOVERY,
    SOURCE,
    STEP,
    T0,
    TICK,
    Clocks,
    cursor,
    event,
    execute,
    snapshot,
)

from habiwise import knmi_edr, knmi_refresh, time_integrity
from habiwise.event_collection import (
    TickAcquisition,
    assess,
    run_cycle,
)
from habiwise.home import Coordinates
from habiwise.observation_archive import FUTURE_MARGIN, ObservationArchive
from habiwise.provider_refresh import RefreshCompletion, RefreshScope
from habiwise.time_integrity import (
    ClockRefused,
    Evidence,
    Operation,
    SyncEvidence,
    TimeGuard,
)
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MetadataOrigin,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
)

DAY = timedelta(days=1)
STATION = WeatherStation(
    StationIdentity("fictional", "001"),
    "Fictional ridge",
    Coordinates(51.5, 5.2),
    StationClassification.COMMUNITY,
    elevation_m=StationMetadata(MetadataOrigin.ABSENT),
    country_code=StationMetadata(MetadataOrigin.ABSENT),
    region=StationMetadata(MetadataOrigin.ABSENT),
    supported_variables=StationMetadata(MetadataOrigin.ABSENT),
    reporting_interval=StationMetadata(MetadataOrigin.ABSENT),
)
GATE = knmi_refresh.POLICY
SYNC = SyncEvidence.SYNCHRONIZED
UNKNOWN = SyncEvidence.UNKNOWN


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "time.sqlite3"


@pytest.fixture
def archive(database: Path) -> ObservationArchive:
    result = ObservationArchive(database)
    result.initialize()
    return result


def scope(station: str = "A") -> RefreshScope:
    return knmi_refresh.scopes([station], ["ta"])[0]


def trusted(clocks: Clocks | None = None) -> tuple[Clocks, TimeGuard]:
    clocks = clocks or Clocks()
    clocks.sync = SYNC
    return clocks, clocks.guard()


def settle_old_event(archive: ObservationArchive, age: timedelta) -> None:
    """One finished event and its work, `age` older than TICK, ready for retention."""
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    old = TICK - age
    archive.record_event(event(old), old + timedelta(minutes=5), (target,), EVENTS)
    at = old + timedelta(minutes=10)
    claim = archive.claim_work(at, EVENTS, GATE, oldest=False).claim
    assert claim is not None
    readings = (
        WeatherObservation(target.station, knmi_refresh.PARAMETERS["ta"], 1.0, old, at),
    )
    stored = TickAcquisition(
        target.station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        at,
        readings,
        frozenset({old}),
    )
    verdict = assess(claim.group, knmi_refresh.variables(("ta",)), stored)
    assert archive.finish_work(claim, at, EVENTS, stored, verdict).result == "stored"


# --- Writes are gated, and a refusal changes nothing -------------------------------------

Write = Callable[[ObservationArchive], object]
WRITES: dict[str, Write] = {
    "record_event": lambda archive: archive.record_event(
        event(TICK),
        T0,
        (scope(),),
        EVENTS,
    ),
    "notification_session": lambda archive: archive.notification_session(SOURCE, T0),
    "record_rejection": lambda archive: archive.record_rejection(SOURCE, T0),
    "record_subscription": lambda archive: archive.record_subscription(SOURCE, T0),
    "plan_recovery_admit": lambda archive: archive.plan_recovery(
        [scope()],
        T0,
        RECOVERY,
        EVENTS,
        session=SOURCE,
        since=T0 - 2 * DAY,
        admit=True,
    ),
    "reserve_source": lambda archive: archive.reserve_source("kmds", T0, GATE),
    "claim_work": lambda archive: archive.claim_work(T0, EVENTS, GATE, oldest=False),
    "prune_notifications": lambda archive: archive.prune_notifications(T0, EVENTS),
}


def untrusted_guards() -> dict[str, tuple[Clocks, TimeGuard]]:
    unknown = Clocks()
    unsynchronized = Clocks()
    unsynchronized.sync = SyncEvidence.UNSYNCHRONIZED
    stepped = Clocks()
    stepped.sync = SYNC
    guards = {
        "unknown": (unknown, unknown.guard()),
        "unsynchronized": (unsynchronized, unsynchronized.guard()),
        "stepped": (stepped, stepped.guard()),
    }
    stepped.step(30 * DAY)
    return guards


@pytest.mark.parametrize("write", sorted(WRITES))
@pytest.mark.parametrize("flavor", ["unknown", "unsynchronized", "stepped"])
def test_an_untrusted_clock_cannot_mutate_the_archive_through_any_write(
    archive: ObservationArchive, database: Path, write: str, flavor: str
) -> None:
    _, guard = untrusted_guards()[flavor]
    before = snapshot(database)
    with time_integrity.active(guard), pytest.raises(ClockRefused) as refused:
        WRITES[write](archive)
    assert refused.value.boundary
    assert snapshot(database) == before


@pytest.mark.parametrize("write", sorted(set(WRITES) - {"prune_notifications"}))
def test_an_attested_clock_may_receive_admit_and_acquire_but_never_prune(
    archive: ObservationArchive, write: str
) -> None:
    clocks = Clocks()
    guard = clocks.guard(attested=True)
    with time_integrity.active(guard):
        WRITES[write](archive)  # no refusal
        with pytest.raises(ClockRefused):
            archive.prune_notifications(T0, EVENTS)


def test_every_write_names_its_operation_so_no_write_bypasses_the_gate(
    archive: ObservationArchive,
) -> None:
    with pytest.raises(RuntimeError, match="must name its time operation"):
        with archive._connect(write=True):
            pass


def test_previews_and_reads_stay_available_and_change_nothing_under_any_clock(
    archive: ObservationArchive, database: Path
) -> None:
    for _, guard in untrusted_guards().values():
        before = snapshot(database)
        with time_integrity.active(guard):
            plan = archive.plan_recovery(
                [scope()],
                T0,
                RECOVERY,
                EVENTS,
                session=SOURCE,
                since=T0 - 2 * DAY,
                admit=False,
            )
            assert not plan.admitted
            archive.pending_work(10)
            archive.collection_summary(SOURCE, T0, EVENTS)
        assert snapshot(database) == before


# --- Evidence is read inside the transaction -----------------------------------------------


def test_another_process_poisoning_the_archive_after_startup_is_seen_by_the_next_write(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()  # startup evidence is empty and the clock is trusted
    with time_integrity.active(guard):
        archive.record_event(event(TICK), T0, (scope(),), EVENTS)
        execute(  # a second process records a stamp from a clock 30 days ahead
            database,
            "INSERT INTO notification_sessions(source, client_id, created_at) VALUES (?, ?, ?)",
            "other",
            "c",
            (T0 + 30 * DAY).isoformat().replace("+00:00", "Z"),
        )
        before = snapshot(database)
        with pytest.raises(ClockRefused) as refused:
            archive.record_event(event(TICK + STEP), T0, (scope(),), EVENTS)
    assert "behind-recorded-history" in refused.value.assessment.reasons
    assert snapshot(database) == before
    assert clocks.sync is SYNC, (
        "synchronization evidence cannot outvote recorded history"
    )


def test_losing_synchronization_during_a_run_stops_the_next_durable_decision(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()
    with time_integrity.active(guard):
        archive.record_event(event(TICK), T0, (scope(),), EVENTS)
        clocks.sync = UNKNOWN
        before = snapshot(database)
        with pytest.raises(ClockRefused):
            archive.record_event(event(TICK + STEP), T0, (scope(),), EVENTS)
        assert snapshot(database) == before
        clocks.sync = SYNC  # evidence returns; this was never a step
        archive.record_event(event(TICK + STEP), T0, (scope(),), EVENTS)


def test_a_write_that_started_trusted_is_not_authorized_for_a_later_boundary(
    archive: ObservationArchive,
) -> None:
    """Each transaction asks again; one earlier approval is not a standing permit."""
    clocks, guard = trusted()
    decisions: list[bool] = []
    with time_integrity.active(guard):
        for step in range(3):
            clocks.sync = SYNC if step != 1 else UNKNOWN
            try:
                archive.record_rejection(SOURCE, T0)
                decisions.append(True)
            except ClockRefused:
                decisions.append(False)
    assert decisions == [True, False, True]


@pytest.mark.parametrize("column", ["received_at", "last_delivery_at"])
def test_a_late_redelivery_stamp_from_a_fast_clock_is_evidence(
    archive: ObservationArchive, database: Path, column: str
) -> None:
    archive.record_event(event(TICK), T0, (scope(),), EVENTS)
    execute(
        database,
        f"UPDATE notification_events SET {column} = ?",
        (T0 + 9 * DAY).isoformat().replace("+00:00", "Z"),
    )
    evidence = archive.time_evidence(T0)
    assert evidence.high_water == T0 + 9 * DAY
    assert evidence.high_water_from == f"notification_events.{column}"
    _, guard = trusted()
    with time_integrity.active(guard), pytest.raises(ClockRefused):
        archive.record_event(event(TICK), T0, (scope(),), EVENTS)


def test_stored_availability_stamps_are_evidence_at_startup(
    archive: ObservationArchive, database: Path
) -> None:
    clocks = Clocks(wall=T0 + 9 * DAY)
    clocks.sync = SYNC
    far = clocks.wall
    stored = (
        WeatherObservation(
            STATION.identity, WeatherVariable.TEMPERATURE, 1.0, TICK, far
        ),
    )
    with time_integrity.active(clocks.guard()):  # a run on a clock 9 days too fast
        archive.ingest([STATION], stored, station_retrieved_at=far)
    evidence = archive.time_evidence(T0)
    assert evidence.high_water is not None and evidence.high_water >= far - timedelta(
        seconds=5
    )
    assert evidence.high_water_from.startswith(
        ("observation_retrievals.", "station_retrievals.")
    )
    back = Clocks()  # the next invocation runs on the corrected clock
    back.sync = SYNC
    assessment = back.guard(evidence).assess()
    assert assessment.state is time_integrity.TimeState.ANOMALOUS
    assert "behind-recorded-history" in assessment.reasons


def test_an_import_stamp_from_a_fast_clock_is_evidence(
    archive: ObservationArchive, database: Path
) -> None:
    archive.ingest([STATION], [], station_retrieved_at=T0)
    with closing(sqlite3.connect(database)) as db, db:
        (key,) = db.execute("SELECT id FROM stations").fetchone()
        db.execute(
            """
            INSERT INTO historical_imports(station_key, source, dataset_version, start_at,
                end_at, parameters, imported_at, observation_count, acquisition_kind)
            VALUES (?, 'x', 'v', '2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', '[]',
                ?, 0, 'historical')
            """,
            (key, (T0 + 12 * DAY).isoformat().replace("+00:00", "Z")),
        )
    evidence = archive.time_evidence(T0)
    assert evidence.high_water == T0 + 12 * DAY
    assert evidence.high_water_from == "historical_imports.imported_at"


def test_deadlines_that_are_legitimately_in_the_future_are_not_evidence(
    archive: ObservationArchive, database: Path
) -> None:
    archive.record_event(event(TICK), T0, (scope(),), EVENTS)
    archive.reserve_source("kmds", T0, GATE)
    evidence = archive.time_evidence(T0)
    assert evidence.high_water is not None and evidence.high_water <= T0 + timedelta(
        minutes=1
    )


def test_evidence_of_an_absent_archive_is_empty(tmp_path: Path) -> None:
    assert ObservationArchive(tmp_path / "none.sqlite3").time_evidence(T0) == Evidence()


# --- Retention ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sync", "attested", "pruned"),
    [(SYNC, False, True), (UNKNOWN, True, False), (UNKNOWN, False, False)],
)
def test_receipt_side_pruning_at_capacity_needs_a_trusted_clock(
    archive: ObservationArchive,
    database: Path,
    sync: SyncEvidence,
    attested: bool,
    pruned: bool,
) -> None:
    settle_old_event(archive, timedelta(days=12))
    full = replace(EVENTS, event_admission_limit=1)
    clocks = Clocks(wall=TICK + timedelta(minutes=3))
    clocks.sync = sync
    guard = clocks.guard(attested=attested)
    before = snapshot(database)
    with time_integrity.active(guard):
        if pruned:
            archive.record_event(event(TICK), clocks.wall, (scope(),), full)
            assert len(snapshot(database)["notification_events"]) == 1
        elif attested:
            # Backpressure, not history deletion: deliver nothing, delete nothing.
            with pytest.raises(ValueError, match="admission limit"):
                archive.record_event(event(TICK), clocks.wall, (scope(),), full)
            assert snapshot(database) == before
        else:
            with pytest.raises(ClockRefused):
                archive.record_event(event(TICK), clocks.wall, (scope(),), full)
            assert snapshot(database) == before


def test_housekeeping_after_a_cycle_is_skipped_not_refused_without_trust(
    archive: ObservationArchive, database: Path
) -> None:
    settle_old_event(archive, timedelta(days=12))
    clocks = Clocks(wall=TICK)
    guard = clocks.guard(attested=True)
    before = snapshot(database)
    with time_integrity.active(guard):
        cycle = run_cycle(
            archive,
            EVENTS,
            GATE,
            knmi_refresh.variables,
            lambda claim: pytest.fail("nothing is eligible"),
            clock=time_integrity.now,
            sleep=lambda seconds: None,
            budget=1,
            may_prune=lambda: time_integrity.permits(Operation.PRUNE),
        )
    assert cycle.pruned == 0
    assert snapshot(database) == before


# --- Poisoned scan cursors ------------------------------------------------------------------


def poison(archive: ObservationArchive, database: Path, ahead: timedelta) -> datetime:
    """An archive whose cursor was advanced by a fast clock, with no unresolved marker."""
    archive.plan_recovery(
        [scope()],
        T0,
        RECOVERY,
        EVENTS,
        session=SOURCE,
        since=T0 - 2 * DAY,
        admit=True,
    )
    poisoned = (T0 + ahead).isoformat().replace("+00:00", "Z")
    execute(database, "UPDATE recovery_scopes SET scan_cursor = ?", poisoned)
    return T0 + ahead


def plan(
    archive: ObservationArchive,
    now: datetime,
    *,
    admit: bool = True,
    repair_future_cursor: bool = False,
) -> object:
    return archive.plan_recovery(
        [scope()],
        now,
        RECOVERY,
        EVENTS,
        session=SOURCE,
        admit=admit,
        repair_future_cursor=repair_future_cursor,
    )


def test_a_correct_clock_does_not_repair_a_cursor_that_ran_ahead(
    archive: ObservationArchive, database: Path
) -> None:
    ahead = poison(archive, database, 9 * DAY)
    before = snapshot(database)
    result = plan(archive, T0 + timedelta(hours=1))
    (held,) = result.scopes  # type: ignore[attr-defined]
    assert held.future_cursor == ahead
    assert held.admitted == 0 and held.unresolved is None
    assert snapshot(database) == before, "the held scope was not touched"
    assert cursor(database) == ahead


def test_the_stored_cursor_is_found_by_evidence_without_an_unresolved_marker(
    archive: ObservationArchive, database: Path
) -> None:
    ahead = poison(archive, database, 9 * DAY)
    evidence = archive.time_evidence(T0 + timedelta(hours=1))
    (held,) = evidence.future_scopes
    assert (held.station_id, held.cursor, held.unresolved) == ("A", ahead, False)
    assert evidence.future_progress


def test_a_cursor_within_the_reporting_margin_is_not_suspect(
    archive: ObservationArchive, database: Path
) -> None:
    poison(archive, database, FUTURE_MARGIN - timedelta(seconds=1))
    assert not archive.time_evidence(T0).future_progress


def test_other_scopes_keep_working_while_one_scope_is_held(
    archive: ObservationArchive, database: Path
) -> None:
    poison(archive, database, 9 * DAY)
    both = knmi_refresh.scopes(["A", "B"], ["ta"])
    plan_result = archive.plan_recovery(
        both, T0, RECOVERY, EVENTS, session=SOURCE, since=T0 - 2 * DAY, admit=True
    )
    by_station = {item.station_id: item for item in plan_result.scopes}
    assert by_station["A"].future_cursor is not None
    assert by_station["B"].future_cursor is None and by_station["B"].new > 0


def test_explicit_repair_moves_only_the_scan_pointer_and_keeps_every_obligation(
    archive: ObservationArchive, database: Path
) -> None:
    ahead = poison(archive, database, 9 * DAY)
    archive.record_event(event(TICK), T0, (scope(),), EVENTS)
    before = snapshot(database)
    clocks, guard = trusted(Clocks(wall=T0 + timedelta(hours=1)))
    with time_integrity.active(guard):
        result = plan(archive, clocks.wall, repair_future_cursor=True)
    after = snapshot(database)
    (fixed,) = result.scopes  # type: ignore[attr-defined]
    assert fixed.future_cursor is None and fixed.cursor_before < ahead
    assert cursor(database) < ahead, "the pointer moved back and was re-scanned"
    for table in ("observations", "observation_retrievals", "notification_events"):
        assert after[table] == before[table], table
    assert {row[0] for row in before["notification_work"]} <= {
        row[0] for row in after["notification_work"]
    }, "no existing obligation was removed"
    # Whatever lies older than the horizon is reported, never claimed.
    coverage = datetime.fromisoformat(str(after["recovery_scopes"][0][3]))
    assert coverage <= cursor(database)


def test_repair_is_refused_without_positive_evidence_and_with_attestation_alone(
    archive: ObservationArchive, database: Path
) -> None:
    poison(archive, database, 9 * DAY)
    before = snapshot(database)
    for attested in (False, True):
        clocks = Clocks()  # synchronization unknown
        with (
            time_integrity.active(clocks.guard(attested=attested)),
            pytest.raises(ClockRefused),
        ):
            plan(archive, T0, repair_future_cursor=True)
    assert snapshot(database) == before


def test_repair_is_available_on_a_synchronized_clock_that_history_contradicts(
    archive: ObservationArchive, database: Path
) -> None:
    ahead = poison(archive, database, 9 * DAY)
    execute(  # the earlier fast run also stamped the scan time
        database,
        "UPDATE recovery_scopes SET scanned_at = ?",
        ahead.isoformat().replace("+00:00", "Z"),
    )
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard(archive.time_evidence(clocks.wall))
    assert guard.startup.state is time_integrity.TimeState.ANOMALOUS
    with time_integrity.active(guard):
        with pytest.raises(ClockRefused):
            plan(archive, T0)  # ordinary admission still waits for the clock
        plan(archive, T0, repair_future_cursor=True)  # explicit repair does not
    assert cursor(database) < ahead


# --- In-flight accounting ---------------------------------------------------------------------


def test_a_rate_limit_is_recorded_even_when_the_clock_stepped_during_the_request(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()
    with time_integrity.active(guard):
        status = archive.reserve_source("kmds", clocks.wall, GATE)
        assert status.decision == "reserved"
        clocks.step(30 * DAY)  # the step happens while the request is in flight
        assert not guard.permits(Operation.ACQUIRE)
        archive.release_source(
            "kmds",
            status.attempted_at or clocks.wall,
            RefreshCompletion(
                "rate-limited",
                "failed",
                next_source_attempt=T0 + timedelta(hours=1),
            ),
        )
    with closing(sqlite3.connect(database)) as db:
        (held,) = db.execute(
            "SELECT health, next_attempt FROM refresh_sources"
        ).fetchall()
    assert held[0] == "failed"
    assert datetime.fromisoformat(held[1]) < T0 + timedelta(hours=2), (
        "the hold is stamped with anchored time, not the stepped wall clock"
    )


def test_a_response_cannot_be_stored_after_the_clock_stepped_but_the_reservation_stays(
    archive: ObservationArchive, database: Path
) -> None:
    (target,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (target,), EVENTS)
    clocks, guard = trusted()
    with time_integrity.active(guard):
        claim = archive.claim_work(guard.now, EVENTS, GATE, oldest=False).claim
        assert claim is not None
        reserved = snapshot(database)
        clocks.step(30 * DAY)
        readings = (
            WeatherObservation(
                target.station, knmi_refresh.PARAMETERS["ta"], 1.0, TICK, guard.now()
            ),
        )
        acquisition = TickAcquisition(
            target.station,
            knmi_edr.COLLECTION,
            knmi_edr.DATASET_VERSION,
            guard.now(),
            readings,
            frozenset({TICK}),
        )
        verdict = assess(claim.group, knmi_refresh.variables(("ta",)), acquisition)
        with pytest.raises(ClockRefused) as refused:
            archive.finish_work(claim, guard.now(), EVENTS, acquisition, verdict)
    assert refused.value.boundary == "finish_work"
    after = snapshot(database)
    assert after == reserved, "no observation and no fabricated availability stamp"
    assert after["observations"] == []
    assert any(row for row in after["refresh_sources"]), "the reservation stays held"


def test_a_failure_streak_is_recorded_after_reception_lost_its_clock(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()
    with time_integrity.active(guard):
        archive.notification_session(SOURCE, clocks.wall)
        clocks.step(-30 * DAY)
        archive.record_connection_failure(
            SOURCE, guard.now(), "transient", timedelta(minutes=5), failures=2
        )
        assert archive.connection_failures(SOURCE) == 2


def test_sibling_commands_in_other_threads_cannot_authorize_each_other(
    archive: ObservationArchive,
) -> None:
    """An untrusted run in one thread must not borrow the trust of a trusted one."""
    import threading

    outcomes: list[str] = []
    _, good = trusted()
    bad = Clocks().guard()
    gate = threading.Barrier(2)

    def attempt(guard: TimeGuard) -> None:
        with time_integrity.active(guard):
            gate.wait(timeout=5)
            try:
                archive.record_rejection(SOURCE, T0)
                outcomes.append("allowed")
            except ClockRefused:
                outcomes.append("refused")

    threads = [threading.Thread(target=attempt, args=(g,)) for g in (good, bad)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(outcomes) == ["allowed", "refused"]


def test_the_archive_layer_alone_follows_a_forward_jump_into_the_future(
    database: Path,
) -> None:
    """Library use without a guard is unprotected. The boundary exists for this reason."""
    archive = ObservationArchive(database)
    archive.initialize()
    (recovery_scope,) = knmi_refresh.scopes(["A"], ["ta"])
    since = T0 - timedelta(days=2)
    archive.plan_recovery(
        [recovery_scope], T0, RECOVERY, EVENTS, session=SOURCE, since=since, admit=True
    )
    honest = cursor(database)
    assert honest <= T0
    jumped = T0 + 30 * DAY
    assert time_integrity.current() is None  # no guard is installed here
    plan = archive.plan_recovery([recovery_scope], jumped, RECOVERY, EVENTS, admit=True)
    (result,) = plan.scopes
    assert cursor(database) > T0 + timedelta(days=5), "the cursor ran into the future"
    assert result.unresolved is not None, "valid ticks were declared unresolved"
    assert result.new > 0, "work was admitted for ticks that had not happened"
    # A later correction cannot undo it: the cursor stays ahead of real time.
    archive.plan_recovery(
        [recovery_scope], T0 + timedelta(hours=1), RECOVERY, EVENTS, admit=True
    )
    assert cursor(database) > T0 + timedelta(days=5)
    # Nothing is silently lost: every tick between the honest cursor and the
    # advanced one has admitted work or lies in the reported unresolved range.
    with closing(sqlite3.connect(database)) as db:
        worked = {
            datetime.fromisoformat(row[0])
            for row in db.execute("SELECT valid_at FROM notification_work")
        }
    low, high = result.unresolved
    tick = honest
    while tick < cursor(database):
        assert tick in worked or low <= tick < high, tick
        tick += STEP


# --- Loops: every request and every import asks again ----------------------------------------


def test_a_step_between_two_refresh_reservations_stops_the_second(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()
    first, second = scope("A"), scope("B")
    with time_integrity.active(guard):
        assert archive.reserve_refresh(first, guard.now, GATE).decision == "reserved"
        clocks.step(30 * DAY)
        before = snapshot(database)
        with pytest.raises(ClockRefused) as refused:
            archive.reserve_refresh(second, guard.now, GATE)
    assert refused.value.boundary == "reserve_refresh"
    assert snapshot(database) == before


def test_a_step_during_an_import_stores_nothing_and_leaves_the_archive_unchanged(
    archive: ObservationArchive, database: Path
) -> None:
    clocks, guard = trusted()
    reading = WeatherObservation(
        STATION.identity, WeatherVariable.TEMPERATURE, 1.0, TICK, T0
    )
    before = snapshot(database)
    with time_integrity.active(guard):
        archive.ingest([STATION], [reading], station_retrieved_at=T0)
        stored = snapshot(database)
        assert stored != before
        clocks.step(DAY * 9)
        with pytest.raises(ClockRefused):
            archive.ingest([STATION], [reading], station_retrieved_at=T0)
    assert snapshot(database) == stored
