"""Gap recovery, reconciliation and persistent fairness for KNMI observation work."""

import hashlib
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from habiwise import _recovery_cli, knmi_edr, knmi_notifications, knmi_refresh
from habiwise.event_collection import (
    Claim,
    ProviderEvent,
    TickAcquisition,
    assess,
    plan_groups,
)
from habiwise.observation_archive import ArchiveError, ObservationArchive
from habiwise.observation_archive_cli import main
from habiwise.provider_refresh import RefreshScope
from habiwise.recovery import RecoveryPlan
from habiwise.weather_observations import (
    ObservationQuality,
    StationIdentity,
    WeatherObservation,
)

NOW = datetime(2026, 12, 15, 15, 3, 40, tzinfo=UTC)
LAST_DUE = datetime(2026, 12, 15, 14, 50, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
EVENTS = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
RECOVERY = knmi_refresh.RECOVERY_POLICY
SOURCE = knmi_notifications.SOURCE


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    store = ObservationArchive(tmp_path / "recovery.sqlite3")
    store.initialize()
    return store


def scopes(
    *stations: str, parameters: tuple[str, ...] = ("ta", "ff")
) -> tuple[RefreshScope, ...]:
    return knmi_refresh.scopes(stations or ("A",), parameters)


def plan(
    archive: ObservationArchive,
    now: datetime = NOW,
    *,
    admit: bool = True,
    selection: tuple[RefreshScope, ...] | None = None,
    policy: object = RECOVERY,
    events: object = EVENTS,
    **options: object,
) -> RecoveryPlan:
    return archive.plan_recovery(
        selection or scopes(),
        now,
        policy,  # type: ignore[arg-type]
        events,  # type: ignore[arg-type]
        admit=admit,
        session=SOURCE,
        **options,  # type: ignore[arg-type]
    )


def event(kind: str, valid: datetime, name: str | None = None) -> ProviderEvent:
    name = name or f"{kind}-{valid:%d%H%M}"
    return ProviderEvent(
        SOURCE,
        hashlib.sha256(name.encode()).hexdigest(),
        kind,
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - STEP,
        valid,
        None,
    )


def answer(
    claim: Claim,
    at: datetime,
    values: dict[datetime, dict[str, float | None]] | None = None,
) -> TickAcquisition:
    group = claim.group
    claimed = {item.valid_at for item in group.items}
    if values is None:
        values = {tick: dict.fromkeys(group.parameters, 1.0) for tick in claimed}
    values = {tick: value for tick, value in values.items() if tick in claimed}
    station = StationIdentity(knmi_edr.PROVIDER, group.station_id)
    observations = tuple(
        WeatherObservation(
            station,
            knmi_refresh.PARAMETERS[name],
            value,
            tick,
            at,
            quality=ObservationQuality.MISSING
            if value is None
            else ObservationQuality.UNKNOWN,
        )
        for tick, readings in sorted(values.items())
        for name, value in readings.items()
    )
    return TickAcquisition(
        station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        at,
        observations,
        frozenset(values),
    )


def drain(
    archive: ObservationArchive,
    start: datetime,
    values: dict[datetime, dict[str, float | None]] | None = None,
    *,
    limit: int = 50,
) -> list[Claim]:
    """Claim and finish every eligible group, honouring the ten-second source spacing."""
    claims = []
    clock = start
    for _ in range(limit):
        result = archive.claim_work(clock, EVENTS, GATE, oldest=False)
        if result.claim is None:
            break
        claim = result.claim
        acquisition = answer(claim, clock, values)
        assessment = assess(
            claim.group, knmi_refresh.variables(claim.group.parameters), acquisition
        )
        outcome = archive.finish_work(claim, clock, EVENTS, acquisition, assessment)
        assert outcome.result == "stored"
        claims.append(claim)
        clock += timedelta(seconds=11)
    return claims


def _stored(instant: datetime) -> str:
    return instant.isoformat(timespec="microseconds")


def ticks_between(first: datetime, last: datetime) -> list[datetime]:
    count = int((last - first) / STEP) + 1
    return [first + STEP * index for index in range(count)]


def states(archive: ObservationArchive) -> dict[str, int]:
    return archive.collection_summary(SOURCE, NOW + timedelta(days=1), EVENTS).work


def raw(archive: ObservationArchive, query: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(archive.path)) as db:
        return [tuple(row) for row in db.execute(query)]


# Establishing coverage


def test_new_installation_starts_collecting_now_not_in_2012(
    archive: ObservationArchive,
) -> None:
    result = plan(archive)
    (scope,) = result.scopes
    assert scope.established and scope.missing == 0 and scope.new == 0
    assert scope.coverage_start == LAST_DUE + STEP == scope.cursor_after
    assert states(archive) == {}
    again = plan(archive).scopes[0]
    assert not again.established and again.examined == 0


def test_explicit_start_is_bounded_by_the_recovery_horizon(
    archive: ObservationArchive,
) -> None:
    with pytest.raises(ArchiveError, match="horizon"):
        plan(archive, since=NOW - timedelta(days=8))
    assert raw(archive, "SELECT COUNT(*) FROM recovery_scopes") == [(0,)]


def test_preview_reports_the_admission_and_changes_nothing(
    archive: ObservationArchive,
) -> None:
    since = LAST_DUE - STEP * 11
    preview = plan(archive, admit=False, since=since)
    assert not preview.admitted and preview.scopes[0].new == 12
    assert raw(archive, "SELECT COUNT(*) FROM notification_work") == [(0,)]
    assert raw(archive, "SELECT COUNT(*) FROM recovery_scopes") == [(0,)]
    admitted = plan(archive, since=since)
    assert admitted.scopes[0].new == 12 and admitted.total == 12


# Missing-window detection and idempotent admission


def test_missing_ticks_become_recovery_work_without_fabricating_events(
    archive: ObservationArchive,
) -> None:
    first = plan(archive, since=LAST_DUE - STEP * 11).scopes[0]
    assert (first.examined, first.missing, first.new) == (12, 12, 12)
    assert first.missing_ranges == ((LAST_DUE - STEP * 11, LAST_DUE),)
    assert states(archive) == {"eligible": 12}
    assert raw(archive, "SELECT DISTINCT motivation FROM notification_work") == [
        ("recovery",)
    ]
    assert raw(archive, "SELECT COUNT(*) FROM notification_events") == [(0,)]
    assert raw(archive, "SELECT COUNT(*) FROM notification_event_work") == [(0,)]
    repeat = plan(archive).scopes[0]
    assert (repeat.new, repeat.examined) == (0, 0)
    rescan = plan(archive, since=LAST_DUE - STEP * 11).scopes[0]
    assert rescan.new == 0 and rescan.cursor_after == LAST_DUE + STEP


def test_archived_ticks_are_not_missing_and_gaps_are_disjoint_ranges(
    archive: ObservationArchive,
) -> None:
    present = [LAST_DUE - STEP * n for n in (0, 1, 2, 5, 6, 9)]
    for tick in present:
        archive.record_event(
            event("created", tick), tick + timedelta(minutes=1), scopes(), EVENTS
        )
    drain(archive, NOW)
    result = plan(archive, since=LAST_DUE - STEP * 9).scopes[0]
    assert (result.examined, result.missing, result.new) == (10, 4, 4)
    assert result.missing_ranges == (
        (LAST_DUE - STEP * 8, LAST_DUE - STEP * 7),
        (LAST_DUE - STEP * 4, LAST_DUE - STEP * 3),
    )


@pytest.mark.parametrize(
    "values",
    [
        {"ta": None, "ff": 2.0},
        {"ta": 1.0},
        {},
    ],
    ids=["explicit-null", "omitted-parameter", "tick-without-measurements"],
)
def test_partial_responses_are_processed_ticks_not_gaps(
    archive: ObservationArchive, values: dict[str, float | None]
) -> None:
    archive.record_event(event("created", LAST_DUE), LAST_DUE, scopes(), EVENTS)
    drain(archive, NOW, {LAST_DUE: values})
    result = plan(archive, since=LAST_DUE).scopes[0]
    assert (result.examined, result.missing, result.new) == (1, 0, 0)
    assert result.partial_ticks == 1


def test_not_yet_due_ticks_are_excluded(archive: ObservationArchive) -> None:
    early = LAST_DUE + STEP + timedelta(minutes=4)
    scope = plan(archive, early, since=LAST_DUE).scopes[0]
    assert scope.examined == 1  # the 15:00 tick is due only at 15:05
    scope = plan(archive, early + timedelta(minutes=1)).scopes[0]
    assert scope.examined == 1 and scope.new == 1


def test_selection_changes_get_their_own_coverage_and_other_parameters_do_not_hide_gaps(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("created", LAST_DUE), LAST_DUE, scopes(), EVENTS)
    drain(archive, NOW)
    plan(archive, since=LAST_DUE)
    other = plan(archive, selection=scopes(parameters=("ta",)), since=LAST_DUE).scopes[
        0
    ]
    # The ta-only scope sees the same observation row, so the tick is not missing there.
    assert other.established and other.missing == 0
    second_station = plan(archive, selection=scopes("B"), since=LAST_DUE).scopes[0]
    assert second_station.missing == 1 and second_station.new == 1
    assert len(raw(archive, "SELECT * FROM recovery_scopes")) == 3


def test_a_completed_historical_import_does_not_hide_a_recent_gap(
    archive: ObservationArchive,
) -> None:
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("INSERT INTO stations(provider, station_id) VALUES ('KNMI', 'A')")
        db.execute(
            """INSERT INTO historical_imports(station_key, source, dataset_version, start_at,
            end_at, parameters, imported_at, observation_count, acquisition_kind)
            VALUES (1, 'x', '1', '2026-12-15T12:00:00.000000+00:00',
            '2026-12-15T15:00:00.000000+00:00', '["ff","ta"]',
            '2026-12-15T15:00:00.000000+00:00', 0, 'historical')"""
        )
    result = plan(archive, since=LAST_DUE - STEP * 5).scopes[0]
    assert result.missing == result.new == 6


def test_outage_beyond_the_horizon_is_reported_as_unresolved_never_scanned(
    archive: ObservationArchive,
) -> None:
    start = NOW - timedelta(days=6)
    plan(archive, start, since=start)
    later = NOW + timedelta(days=4)
    result = plan(archive, later).scopes[0]
    first_tick = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    horizon = datetime(2026, 12, 12, 15, 10, tzinfo=UTC)
    assert result.unresolved == (first_tick, horizon)
    assert result.cursor_before == first_tick
    # Only ticks inside the horizon are examined and admitted, within the batch bound.
    assert result.new == RECOVERY.admit_limit and result.deferred > 0
    assert raw(
        archive,
        f"SELECT COUNT(*) FROM notification_work WHERE valid_at < '{_stored(horizon)}'",
    ) == [(0,)]
    (progress,) = archive.recovery_progress(knmi_refresh.SOURCE)
    assert progress.unresolved == result.unresolved
    cleared = plan(archive, later, clear_unresolved=True).scopes[0]
    assert cleared.unresolved is None


# Interaction with event work


def test_pending_event_work_is_reused_and_untouched(
    archive: ObservationArchive,
) -> None:
    created = LAST_DUE - STEP
    archive.record_event(event("created", created), NOW, scopes(), EVENTS)
    before = raw(
        archive, "SELECT id, generation, due_at, motivation FROM notification_work"
    )
    result = plan(archive, since=created).scopes[0]
    assert (result.missing, result.already_pending, result.new) == (2, 1, 1)
    after = raw(
        archive,
        "SELECT id, generation, due_at, motivation FROM notification_work ORDER BY id",
    )
    assert after[0] == before[0]  # fencing state and coalescing deadline are untouched
    assert after[1][3] == "recovery"


def test_genuine_event_overrides_local_provenance_and_stays_linked(
    archive: ObservationArchive,
) -> None:
    plan(archive, since=LAST_DUE)
    receipt = archive.record_event(event("updated", LAST_DUE), NOW, scopes(), EVENTS)
    assert (receipt.new_work, receipt.merged_work) == (0, 1)
    assert raw(archive, "SELECT motivation, generation FROM notification_work") == [
        ("correction", 2)
    ]
    assert raw(archive, "SELECT COUNT(*) FROM notification_event_work") == [(1,)]


def test_event_arriving_while_recovery_work_is_claimed_keeps_the_newer_requirement(
    archive: ObservationArchive,
) -> None:
    plan(archive, since=LAST_DUE)
    claim = archive.claim_work(NOW, EVENTS, GATE, oldest=False).claim
    assert claim is not None and claim.group.origin == "recovery"
    archive.record_event(event("updated", LAST_DUE), NOW, scopes(), EVENTS)
    acquisition = answer(claim, NOW)
    assessment = assess(
        claim.group, knmi_refresh.variables(claim.group.parameters), acquisition
    )
    outcome = archive.finish_work(claim, NOW, EVENTS, acquisition, assessment)
    assert outcome.ticks == {"updated": 1}
    assert raw(archive, "SELECT state, generation FROM notification_work") == [
        ("pending", 2)
    ]
    summary = archive.collection_summary(SOURCE, NOW, EVENTS)
    assert (
        summary.pending_events == 1
    )  # the genuine event is not settled by the recovery request


def test_event_and_recovery_ticks_never_share_one_request(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("created", LAST_DUE), NOW, scopes(), EVENTS)
    plan(archive, since=LAST_DUE - STEP * 2)
    items = archive.pending_work(10)
    groups = plan_groups(items, NOW + timedelta(minutes=1), EVENTS)
    assert sorted((group.origin, len(group.items)) for group in groups) == [
        ("event", 1),
        ("recovery", 2),
    ]


# Acquisition provenance


def test_recovered_observations_are_labelled_and_become_available_when_recorded(
    archive: ObservationArchive,
) -> None:
    plan(archive, since=LAST_DUE)
    recorded = NOW + timedelta(hours=1)
    drain(archive, recorded)
    station = StationIdentity(knmi_edr.PROVIDER, "A")
    rows = archive.query_observations(station)
    assert len(rows) == 2 and {row.observation.valid_at for row in rows} == {LAST_DUE}
    assert all(row.last_import is not None for row in rows)
    assert {row.last_import.acquisition_kind for row in rows if row.last_import} == {
        "recovery"
    }
    assert {row.last_available_at for row in rows} == {recorded}
    # A recovered tick is invisible to an as-of query before its local availability.
    assert (
        archive.query_observations(station, as_of=recorded - timedelta(seconds=1)) == []
    )
    # Recovery snapshots are not historical resume checkpoints.
    assert raw(archive, "SELECT acquisition_kind FROM historical_imports") == [
        ("recovery",)
    ]
    assert raw(
        archive,
        "SELECT COUNT(*) FROM historical_imports WHERE acquisition_kind = 'historical'",
    ) == [(0,)]


def test_event_driven_snapshots_keep_their_own_label(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("created", LAST_DUE), NOW, scopes(), EVENTS)
    drain(archive, NOW + timedelta(minutes=2))
    assert raw(archive, "SELECT acquisition_kind FROM historical_imports") == [
        ("event",)
    ]


# Capacity


def test_admission_is_bounded_and_resumes_from_the_first_unadmitted_tick(
    archive: ObservationArchive,
) -> None:
    small = replace(RECOVERY, admit_limit=5)
    since = LAST_DUE - STEP * 11
    first = plan(archive, policy=small, since=since).scopes[0]
    assert (first.new, first.deferred) == (5, 7)
    assert first.cursor_after == since + STEP * 5
    again = plan(archive, policy=small).scopes[0]
    assert (again.new, again.deferred, again.already_pending) == (5, 2, 0)
    last = plan(archive, policy=small).scopes[0]
    assert (last.new, last.deferred) == (2, 0)
    assert last.cursor_after == LAST_DUE + STEP
    assert states(archive) == {"eligible": 12}


def test_recovery_leaves_headroom_for_provider_notifications(
    archive: ObservationArchive,
) -> None:
    tight = replace(EVENTS, max_pending_work=20)
    roomy = replace(RECOVERY, pending_headroom=15)
    result = plan(
        archive, events=tight, policy=roomy, since=LAST_DUE - STEP * 11
    ).scopes[0]
    assert (result.new, result.deferred) == (5, 7)
    for index in range(15):
        receipt = archive.record_event(
            event("created", LAST_DUE - STEP * (20 + index)), NOW, scopes(), tight
        )
        assert receipt.new_work == 1
    assert archive.collection_summary(SOURCE, NOW, tight).work == {
        "coalescing": 15,
        "eligible": 5,
    }


def test_interrupted_scan_resumes_without_skipping_after_restart(
    archive: ObservationArchive,
) -> None:
    small = replace(RECOVERY, admit_limit=4)
    plan(archive, policy=small, since=LAST_DUE - STEP * 7)
    reopened = ObservationArchive(archive.path)
    (progress,) = reopened.recovery_progress(knmi_refresh.SOURCE)
    assert progress.cursor == LAST_DUE - STEP * 3
    finished = plan(reopened, policy=small).scopes[0]
    assert finished.new == 4 and finished.cursor_after == LAST_DUE + STEP
    assert len(raw(reopened, "SELECT DISTINCT valid_at FROM notification_work")) == 8


# Reconciliation and revisits


def finish_ticks(
    archive: ObservationArchive, count: int, result: dict[str, float | None]
) -> list[datetime]:
    ticks = [LAST_DUE - STEP * n for n in range(count)]
    for tick in ticks:
        archive.record_event(
            event("created", tick), tick + timedelta(minutes=1), scopes(), EVENTS
        )
    drain(archive, NOW, {tick: result for tick in ticks})
    return ticks


def test_partial_ticks_are_revisited_after_a_cooldown_at_most_a_bounded_number_of_times(
    archive: ObservationArchive,
) -> None:
    ticks = finish_ticks(archive, 3, {"ta": 1.0})
    plan(archive, since=min(ticks))
    soon = plan(archive, NOW + timedelta(hours=1)).scopes[0]
    assert (
        soon.revisited == 0
        and soon.partial_ticks == 3
        and soon.next_revisit is not None
    )
    now = NOW + RECOVERY.partial_cooldown + timedelta(hours=1)
    for revisit in range(RECOVERY.max_revisits):
        result = plan(archive, now).scopes[0]
        assert result.revisited == 3, revisit
        assert (
            plan(archive, now).scopes[0].revisited == 0
        )  # pending work is not revisited
        drain(archive, now, {tick: {"ta": 1.0} for tick in ticks})
        now += RECOVERY.partial_cooldown + timedelta(hours=1)
    final = plan(archive, now).scopes[0]
    assert final.revisited == 0 and final.next_revisit is None
    assert raw(archive, "SELECT MAX(recovery_count) FROM notification_work") == [
        (RECOVERY.max_revisits,)
    ]


def exhaust(archive: ObservationArchive, tick: datetime) -> None:
    """Make one tick incomplete: five successful responses without it."""
    archive.record_event(event("created", tick), tick, scopes(), EVENTS)
    clock = NOW
    for _ in range(EVENTS.max_attempts):
        result = archive.claim_work(clock, EVENTS, GATE, oldest=False)
        assert result.claim is not None
        acquisition = TickAcquisition(
            StationIdentity(knmi_edr.PROVIDER, "A"),
            knmi_edr.COLLECTION,
            knmi_edr.DATASET_VERSION,
            clock,
            (),
            frozenset(),
        )
        assessment = assess(
            result.claim.group, knmi_refresh.variables(("ff", "ta")), acquisition
        )
        archive.finish_work(result.claim, clock, EVENTS, acquisition, assessment)
        clock += timedelta(hours=2)
    assert states(archive)["incomplete"] == 1


def test_incomplete_ticks_wait_for_a_cooldown_and_invalid_ticks_are_never_retried(
    archive: ObservationArchive,
) -> None:
    exhaust(archive, LAST_DUE)
    plan(archive, since=LAST_DUE)
    finished = raw(archive, "SELECT finished_at FROM notification_work")[0][0]
    stamp = datetime.fromisoformat(str(finished))
    early = plan(archive, stamp + timedelta(hours=1)).scopes[0]
    assert early.revisited == 0 and early.incomplete_ticks == 1
    assert early.next_revisit == stamp + RECOVERY.incomplete_cooldown
    late = plan(
        archive, stamp + RECOVERY.incomplete_cooldown + timedelta(minutes=1)
    ).scopes[0]
    assert late.revisited == 1
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            "UPDATE notification_work SET state = 'invalid', finished_at = ?, recovery_count = 0 WHERE valid_at = ?",
            (stamp.isoformat(), _stored(LAST_DUE)),
        )
    invalid = plan(archive, stamp + timedelta(days=2)).scopes[0]
    assert invalid.invalid_ticks == 1 and invalid.revisited == 0
    query = (
        f"SELECT state FROM notification_work WHERE valid_at = '{_stored(LAST_DUE)}'"
    )
    assert raw(archive, query) == [("invalid",)]


def test_a_lost_broker_session_schedules_a_bounded_sweep_of_recent_ticks_once(
    archive: ObservationArchive,
) -> None:
    ticks = finish_ticks(archive, 6, {"ta": 1.0, "ff": 1.0})
    plan(archive, since=min(ticks))
    archive.notification_session(SOURCE, NOW, connected=True)
    assert plan(archive).scopes[0].reconciled == 0  # a resumed session needs no sweep
    archive.notification_session(SOURCE, NOW + timedelta(minutes=1), connected=False)
    (session,) = [archive.collection_summary(SOURCE, NOW, EVENTS).session]
    assert session is not None and session.gap_since == NOW
    result = plan(archive, NOW + timedelta(minutes=2)).scopes[0]
    assert result.reconciled == 6
    assert plan(archive, NOW + timedelta(minutes=3)).scopes[0].reconciled == 0
    summary = archive.collection_summary(SOURCE, NOW, EVENTS).session
    assert summary is not None and summary.gap_since is None
    swept = f"SELECT DISTINCT motivation FROM notification_work WHERE state = 'pending' AND valid_at <= '{_stored(LAST_DUE)}'"
    assert raw(archive, swept) == [("reconciliation",)]


def test_a_sweep_is_resumable_and_respects_the_admission_bound(
    archive: ObservationArchive,
) -> None:
    ticks = finish_ticks(archive, 6, {"ta": 1.0, "ff": 1.0})
    small = replace(RECOVERY, admit_limit=4)
    plan(archive, policy=small, since=min(ticks))
    first = plan(archive, policy=small, sweep_from=min(ticks)).scopes[0]
    assert first.reconciled == 4 and first.sweep_remaining == 2
    second = plan(archive, policy=small).scopes[0]
    assert second.reconciled == 2 and second.sweep_remaining == 0
    assert raw(archive, "SELECT sweep_cursor FROM recovery_scopes") == [(None,)]


@pytest.mark.parametrize("offset_us", [0, 1, 1_000_001])
def test_sweep_aligns_up_and_resumes_at_first_unadmitted_tick(
    archive: ObservationArchive, offset_us: int
) -> None:
    first = min(finish_ticks(archive, 6, {"ta": 1.0, "ff": 1.0}))
    plan(archive, since=first)
    small = replace(RECOVERY, admit_limit=2)
    result = plan(
        archive, policy=small, sweep_from=first + timedelta(microseconds=offset_us)
    ).scopes[0]
    included = first + (STEP if offset_us else timedelta())
    assert result.reconciled == 2
    reopened = ObservationArchive(archive.path)
    (progress,) = reopened.recovery_progress(knmi_refresh.SOURCE)
    assert progress.sweep == (included + 2 * STEP, LAST_DUE + STEP)
    assert plan(reopened, policy=small).scopes[0].reconciled == 2
    assert plan(reopened, policy=small).scopes[0].reconciled == (1 if offset_us else 2)


@pytest.mark.parametrize("age", [timedelta(days=7), timedelta(days=9)])
def test_persisted_sweep_expires_even_after_terminal_rows_are_pruned(
    archive: ObservationArchive, age: timedelta
) -> None:
    first = min(finish_ticks(archive, 6, {"ta": 1.0, "ff": 1.0}))
    plan(archive, since=first)
    small = replace(RECOVERY, admit_limit=1)
    assert plan(archive, policy=small, sweep_from=first).scopes[0].sweep_remaining == 5
    later = NOW + age
    archive.prune_notifications(later, EVENTS)
    assert bool(
        raw(archive, "SELECT id FROM notification_work WHERE state = 'completed'")
    ) == (age < EVENTS.retention)
    reopened = ObservationArchive(archive.path)
    for _ in range(3):
        result = plan(reopened, later).scopes[0]
        assert result.reconciled == 0 and result.sweep_remaining == 0
    (progress,) = reopened.recovery_progress(knmi_refresh.SOURCE)
    assert progress.sweep is None
    assert progress.unresolved is not None
    assert raw(
        reopened,
        "SELECT COUNT(*) FROM notification_work WHERE motivation = 'reconciliation'",
    ) == [(1,)]


def test_lost_session_records_all_established_selections_before_clearing_marker(
    archive: ObservationArchive,
) -> None:
    first = min(finish_ticks(archive, 2, {"ta": 1.0, "ff": 1.0}))
    plan(archive, since=first)
    other_parameters = scopes("A", parameters=("ta",))
    plan(archive, since=first, selection=other_parameters)
    plan(archive, since=first, selection=scopes("B"))
    archive.notification_session(SOURCE, NOW, connected=True)
    later = NOW + timedelta(minutes=1)
    archive.notification_session(SOURCE, later, connected=False)
    assert plan(archive, NOW).sweep_since is None
    session = archive.collection_summary(SOURCE, later, EVENTS).session
    assert session is not None and session.gap_since == NOW
    plan(archive, later, admit=False)
    assert all(s.sweep is None for s in archive.recovery_progress(knmi_refresh.SOURCE))
    plan(archive, later, selection=(*scopes("A"), *scopes("C")))
    reopened = ObservationArchive(archive.path)
    progress = {
        (s.station_id, s.parameters): s.sweep
        for s in reopened.recovery_progress(knmi_refresh.SOURCE)
    }
    assert progress["B", ("ff", "ta")] == (first, LAST_DUE + STEP)
    assert progress["A", ("ta",)] == (first, LAST_DUE + STEP)
    assert progress["C", ("ff", "ta")] is None
    assert plan(reopened, later, selection=other_parameters).scopes[0].reconciled == 2
    assert plan(reopened, later, selection=other_parameters).scopes[0].reconciled == 0
    assert plan(reopened, later, selection=scopes("B")).scopes[0].sweep_remaining == 0


@pytest.mark.parametrize("established_with_history", [False, True])
def test_stale_plan_keeps_cursor_and_explicit_extension_still_works(
    archive: ObservationArchive, established_with_history: bool
) -> None:
    initial = LAST_DUE - STEP if established_with_history else None
    advanced = plan(archive, since=initial).scopes[0]
    for stamp in (NOW, NOW - STEP):
        stale = plan(archive, stamp).scopes[0]
        assert stale.examined == 0 and stale.cursor_after == advanced.cursor_after
    extended = plan(archive, NOW - STEP, since=LAST_DUE - 2 * STEP).scopes[0]
    assert extended.coverage_start == LAST_DUE - 2 * STEP
    assert extended.new >= 1


def test_concurrent_stale_planning_cannot_rewind_a_newly_established_scope(
    archive: ObservationArchive,
) -> None:
    waiting = Event()
    release = Event()

    class DelayedArchive(ObservationArchive):
        @contextmanager
        def _connect(
            self, *, write: bool = False, create: bool = False, **gate: Any
        ) -> Iterator[sqlite3.Connection]:
            waiting.set()
            assert release.wait(timeout=5)
            with super()._connect(write=write, create=create, **gate) as db:
                yield db

    with ThreadPoolExecutor(max_workers=1) as pool:
        stale = pool.submit(plan, DelayedArchive(archive.path), NOW - STEP)
        try:
            assert waiting.wait(timeout=5)
            committed = plan(archive).scopes[0]
        finally:
            release.set()
        assert stale.result(timeout=5).scopes[0].cursor_after == committed.cursor_after


@pytest.mark.parametrize("partial", [False, True])
def test_sweeps_honor_cooldown_and_persisted_revisit_limit(
    archive: ObservationArchive, partial: bool
) -> None:
    if partial:
        finish_ticks(archive, 1, {"ta": 1.0})
    else:
        exhaust(archive, LAST_DUE)
    (finished, state) = raw(
        archive, "SELECT finished_at, state FROM notification_work"
    )[0]
    finished_at = datetime.fromisoformat(str(finished))
    cooldown = RECOVERY.partial_cooldown if partial else RECOVERY.incomplete_cooldown
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            "UPDATE notification_work SET recovery_count = ?",
            (RECOVERY.max_revisits - 1,),
        )
    plan(archive, since=LAST_DUE)
    early = plan(
        archive, finished_at + cooldown - timedelta(microseconds=1), sweep_from=LAST_DUE
    ).scopes[0]
    assert early.revisited == early.reconciled == 0
    reopened = ObservationArchive(archive.path)
    late = plan(reopened, finished_at + cooldown, sweep_from=LAST_DUE).scopes[0]
    assert late.reconciled == 1
    with closing(sqlite3.connect(reopened.path)) as db, db:
        db.execute(
            "UPDATE notification_work SET state = ?, result = ?, finished_at = ? WHERE valid_at = ?",
            (
                state,
                "partial" if partial else "incomplete",
                _stored(finished_at + cooldown),
                _stored(LAST_DUE),
            ),
        )
    capped = plan(reopened, finished_at + 2 * cooldown, sweep_from=LAST_DUE).scopes[0]
    assert capped.revisited == capped.reconciled == 0
    assert raw(
        reopened,
        "SELECT recovery_count FROM notification_work WHERE valid_at = "
        f"'{_stored(LAST_DUE)}'",
    ) == [(RECOVERY.max_revisits,)]


def test_cli_sweep_aligns_its_wall_clock_timestamp(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = min(finish_ticks(archive, 6, {"ta": 1.0, "ff": 1.0}))
    plan(archive, since=first)
    monkeypatch.setattr(
        _recovery_cli, "_utc_now", lambda: NOW + timedelta(microseconds=1)
    )
    assert (
        main(
            [
                "--database",
                str(archive.path),
                "recover-knmi",
                "--station",
                "A",
                "--parameters",
                "ta,ff",
                "--sweep-hours",
                "1",
                "--admit",
            ]
        )
        == 0
    )
    assert "Reconciled 5" in capsys.readouterr().out


def test_reconciled_unchanged_responses_keep_revision_semantics(
    archive: ObservationArchive,
) -> None:
    (tick,) = finish_ticks(archive, 1, {"ta": 1.0, "ff": 1.0})
    plan(archive, since=tick)
    plan(archive, sweep_from=tick)
    contents = "SELECT COUNT(*) FROM observation_content"
    before = raw(archive, contents)
    drain(archive, NOW + timedelta(hours=1), {tick: {"ta": 1.0, "ff": 1.0}})
    assert (
        raw(archive, contents) == before
    )  # unchanged content adds a receipt, no revision
    assert raw(archive, "SELECT COUNT(*) FROM observation_retrievals") == [(4,)]
    plan(archive, sweep_from=tick)
    drain(archive, NOW + timedelta(hours=2), {tick: {"ta": 2.0, "ff": 1.0}})
    assert raw(archive, contents) == [(int(str(before[0][0])) + 1,)]
    assert raw(
        archive, "SELECT acquisition_kind FROM historical_imports ORDER BY id"
    ) == [("event",), ("recovery",), ("recovery",)]


# Persistent fairness


def test_every_fifth_claim_serves_the_longest_waiting_work_even_with_a_budget_of_one(
    archive: ObservationArchive,
) -> None:
    old = LAST_DUE - timedelta(days=2)
    archive.record_event(
        event("updated", old), NOW - timedelta(hours=3), scopes("B"), EVENTS
    )
    clock = NOW
    served = []
    for index in range(10):
        created = LAST_DUE + STEP * index
        archive.record_event(event("created", created), clock, scopes("A"), EVENTS)
        clock = max(clock + EVENTS.coalesce, created + timedelta(minutes=1))
        archive = ObservationArchive(archive.path)  # every cycle is a new process
        result = archive.claim_work(clock, EVENTS, GATE, oldest=False)
        assert result.claim is not None
        served.append(result.claim.group.station_id)
        acquisition = answer(result.claim, clock)
        assessment = assess(
            result.claim.group, knmi_refresh.variables(("ff", "ta")), acquisition
        )
        archive.finish_work(result.claim, clock, EVENTS, acquisition, assessment)
        clock += timedelta(seconds=11)
    assert served[:4] == ["A"] * 4 and served[4] == "B"
    assert served.count("B") == 1


def test_provider_deferral_does_not_advance_the_priority_streak(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("created", LAST_DUE), NOW, scopes("A"), EVENTS)
    first = archive.claim_work(NOW + timedelta(minutes=2), EVENTS, GATE, oldest=False)
    assert first.claim is not None
    blocked = archive.claim_work(NOW + timedelta(minutes=2), EVENTS, GATE, oldest=False)
    assert blocked.claim is None and blocked.decision != "reserved"
    assert raw(archive, "SELECT priority_streak FROM collection_state") == [(0,)]


# Schema


def test_incompatible_development_archives_are_rejected_without_changes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "older.sqlite3"
    ObservationArchive(path).initialize()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TABLE recovery_scopes")
    before = path.read_bytes()
    with pytest.raises(ArchiveError, match="earlier development schema"):
        ObservationArchive(path).plan_recovery(
            scopes(), NOW, RECOVERY, EVENTS, admit=True
        )
    assert path.read_bytes() == before


def test_an_idle_planning_call_writes_nothing(archive: ObservationArchive) -> None:
    plan(archive, since=LAST_DUE - STEP * 2)
    before = archive.path.read_bytes()
    repeated = plan(archive, NOW + timedelta(minutes=1)).scopes[0]
    assert (repeated.examined, repeated.new, repeated.revisited) == (0, 0, 0)
    assert archive.path.read_bytes() == before


def test_missing_edr_key_guidance_is_static_and_never_echoes_a_configured_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(knmi_edr.API_KEY_ENV, raising=False)
    monkeypatch.setenv(knmi_notifications.API_KEY_ENV, "dummy-notification-key")
    command = ["--database", str(tmp_path / "a.sqlite3"), "collect-knmi"]
    command += ["--station", "A", "--parameters", "ta", "--execute"]
    assert main(command) == 2
    captured = capsys.readouterr()
    assert "dummy-notification-key" not in captured.out
    assert (
        captured.err
        == "Set a valid HABIWISE_KNMI_EDR_API_KEY in the local environment.\n"
    )
    assert "dummy-notification-key" not in captured.err
