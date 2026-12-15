"""Durable KNMI event receipt, coalesced work and shared request coordination."""

import hashlib
import sqlite3
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import paho.mqtt.client as mqtt
import pytest

from habiwise import (
    _event_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive_cli,
)
from habiwise.event_collection import (
    Claim,
    CycleResult,
    ProviderEvent,
    TickAcquisition,
    WorkItem,
    assess,
    choose,
    plan_groups,
    run_cycle,
)
from habiwise.home import Coordinates
from habiwise.observation_archive import (
    ArchiveError,
    HistoricalChunk,
    ObservationArchive,
)
from habiwise.provider_refresh import (
    Acquisition,
    AcquisitionFailure,
    RefreshCompletion,
    RefreshScope,
    inspect,
)
from habiwise.provider_refresh import (
    run_cycle as refresh_cycle,
)
from habiwise.weather_observations import (
    ObservationQuality,
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)

TICK = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
NOW = TICK + timedelta(minutes=3, seconds=40)
POLICY = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
STEP = knmi_edr.HISTORY_STEP


@dataclass
class Clock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)

    def __post_init__(self) -> None:
        self.slept: list[float] = []


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    store = ObservationArchive(tmp_path / "events.sqlite3")
    store.initialize()
    return store


def scopes(
    *stations: str, parameters: tuple[str, ...] = ("ta", "ff")
) -> tuple[RefreshScope, ...]:
    return knmi_refresh.scopes(stations or ("A",), parameters)


def event(
    kind: str = "created", valid: datetime = TICK, identity: str | None = None
) -> ProviderEvent:
    name = identity or f"{kind}-{valid:%H%M}"
    return ProviderEvent(
        knmi_notifications.SOURCE,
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
    """Return every claimed tick with numeric values unless values says otherwise."""
    group = claim.group
    if values is None:
        values = {
            item.valid_at: dict.fromkeys(group.parameters, 1.0) for item in group.items
        }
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


def claim(archive: ObservationArchive, now: datetime, *, oldest: bool = False) -> Claim:
    result = archive.claim_work(now, POLICY, GATE, oldest=oldest)
    assert result.claim is not None, result.decision
    return result.claim


def finish(
    archive: ObservationArchive,
    reserved: Claim,
    now: datetime,
    values: dict[datetime, dict[str, float | None]] | None = None,
) -> dict[str, int]:
    acquisition = answer(reserved, now, values)
    assessment = assess(
        reserved.group, knmi_refresh.variables(reserved.group.parameters), acquisition
    )
    outcome = archive.finish_work(reserved, now, POLICY, acquisition, assessment)
    assert outcome.result == "stored"
    return outcome.ticks


def conditions(archive: ObservationArchive, now: datetime) -> dict[str, int]:
    return archive.collection_summary(knmi_notifications.SOURCE, now, POLICY).work


# Durable receipt and deduplication


def test_duplicate_event_after_restart_creates_no_work(
    archive: ObservationArchive,
) -> None:
    selection = scopes("A", "B")
    first = archive.record_event(event(), NOW, selection, POLICY)
    assert (first.outcome, first.new_work) == ("new", 2)
    reopened = ObservationArchive(archive.path)
    repeat = reopened.record_event(
        event(), NOW + timedelta(seconds=5), selection, POLICY
    )
    assert (repeat.outcome, repeat.new_work, repeat.merged_work) == ("duplicate", 0, 0)
    summary = reopened.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, summary.deliveries, summary.duplicate_deliveries) == (
        1,
        2,
        1,
    )
    assert summary.work == {"coalescing": 2}
    assert [item.generation for item in reopened.pending_work(10)] == [1, 1]


def test_conflicting_content_keeps_the_original_event(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(identity="same"), NOW, scopes(), POLICY)
    other = event(valid=TICK + STEP, identity="same")
    receipt = archive.record_event(other, NOW, scopes(), POLICY)
    assert (receipt.outcome, receipt.new_work) == ("conflict", 0)
    (item,) = archive.pending_work(10)
    assert item.valid_at == TICK and item.generation == 1
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, summary.conflicts, summary.deliveries) == (1, 1, 1)


def test_created_and_updated_events_for_one_file_stay_distinct_and_combine(
    archive: ObservationArchive,
) -> None:
    created = archive.record_event(event("created"), NOW, scopes(), POLICY)
    updated = archive.record_event(
        event("updated"), NOW + timedelta(seconds=30), scopes(), POLICY
    )
    assert (created.new_work, updated.merged_work) == (1, 1)
    (item,) = archive.pending_work(10)
    assert (item.generation, item.due_at, item.motivation) == (
        2,
        NOW + POLICY.coalesce,
        "publication",
    )
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, summary.pending_events) == (2, 2)
    reserved = claim(archive, NOW + POLICY.coalesce)
    assert [entry.valid_at for entry in reserved.group.items] == [TICK]
    assert finish(archive, reserved, NOW + POLICY.coalesce) == {"complete": 1}
    summary = archive.collection_summary(
        knmi_notifications.SOURCE, NOW + POLICY.coalesce, POLICY
    )
    assert (summary.pending_events, summary.work) == (0, {"completed": 1})


def test_out_of_order_update_then_created_share_one_pending_item(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("updated"), NOW, scopes(), POLICY)
    (item,) = archive.pending_work(10)
    assert item.motivation == "correction"
    archive.record_event(
        event("created"), NOW + timedelta(seconds=10), scopes(), POLICY
    )
    (item,) = archive.pending_work(10)
    assert (item.motivation, item.generation, item.due_at) == (
        "publication",
        2,
        NOW + POLICY.coalesce,
    )


# Planning and coalescing


def test_coalescing_deadline_is_bounded_by_the_first_receipt(
    archive: ObservationArchive,
) -> None:
    for offset, identity in ((0, "a"), (30, "b"), (59, "c")):
        archive.record_event(
            event("updated", identity=identity),
            NOW + timedelta(seconds=offset),
            scopes(),
            POLICY,
        )
    early = archive.claim_work(NOW + timedelta(seconds=59), POLICY, GATE, oldest=False)
    assert (early.decision, early.next_due) == ("idle", NOW + POLICY.coalesce)
    assert claim(archive, NOW + POLICY.coalesce).group.items[0].generation == 3


def item(
    valid: datetime,
    *,
    station: str = "A",
    parameters: tuple[str, ...] = ("ff", "ta"),
    motivation: str = "publication",
    pending_since: datetime = NOW,
    identifier: int = 0,
) -> WorkItem:
    return WorkItem(
        identifier,
        knmi_refresh.SOURCE,
        station,
        parameters,
        valid,
        "pending",
        motivation,
        1,
        0,
        pending_since,
        NOW,
        0,
        None,
    )


def test_adjacent_ticks_combine_within_bounds_and_incompatible_scopes_stay_apart() -> (
    None
):
    ticks = [TICK - STEP * index for index in range(POLICY.max_ticks + 1)]
    gap = TICK - STEP * (POLICY.max_ticks + 3)
    items = [item(tick) for tick in [*ticks, gap]] + [
        item(TICK, station="B"),
        item(TICK, parameters=("ta",)),
    ]
    groups = plan_groups(items, NOW, POLICY)
    sizes = sorted(
        (len(group.items), group.station_id, group.parameters) for group in groups
    )
    assert sizes == [
        (1, "A", ("ff", "ta")),
        (1, "A", ("ff", "ta")),
        (1, "A", ("ta",)),
        (1, "B", ("ff", "ta")),
        (POLICY.max_ticks, "A", ("ff", "ta")),
    ]
    longest = max(groups, key=lambda group: len(group.items))
    assert longest.last - longest.first == STEP * (POLICY.max_ticks - 1)


def test_current_publications_first_and_the_fairness_slot_serves_older_work() -> None:
    old = item(
        TICK - timedelta(days=3),
        motivation="correction",
        pending_since=NOW - timedelta(hours=5),
        station="C",
    )
    recent = item(TICK - timedelta(hours=3), motivation="correction", station="B")
    current = item(TICK, station="A")
    groups = plan_groups([old, recent, current], NOW, POLICY)
    assert [group.priority for group in groups] == [0, 1, 2]
    assert [group.station_id for group in groups] == ["A", "B", "C"]
    assert choose(groups, oldest=False) == groups[0]
    assert choose(groups, oldest=True) == groups[2]


def test_cycle_budget_reserves_its_last_request_for_the_longest_waiting_work(
    archive: ObservationArchive,
) -> None:
    clock = Clock()
    old_tick = TICK - timedelta(days=2)
    archive.record_event(
        event("updated", old_tick), NOW - timedelta(hours=6), scopes("D"), POLICY
    )
    for station in ("A", "B", "C"):
        archive.record_event(
            event("created", identity=station), NOW, scopes(station), POLICY
        )
    clock.advance(seconds=60)
    requested: list[tuple[str, datetime]] = []

    def acquire(reserved: Claim) -> TickAcquisition:
        requested.append((reserved.group.station_id, reserved.group.first))
        clock.advance(seconds=1)
        return answer(reserved, clock())

    result = run_cycle(
        archive,
        POLICY,
        GATE,
        knmi_refresh.variables,
        acquire,
        clock=clock,
        sleep=clock.sleep,
    )
    assert requested == [("A", TICK), ("B", TICK), ("D", old_tick)]
    assert result.requests == 3 and clock.slept == [9.0, 9.0]
    assert conditions(archive, clock()) == {"completed": 3, "eligible": 1}


def test_cycle_never_waits_for_backoff_and_reports_idle_next_due(
    archive: ObservationArchive,
) -> None:
    clock = Clock()
    archive.record_event(event(), NOW, scopes("A", "B"), POLICY)
    calls = []

    def acquire(reserved: Claim) -> TickAcquisition:
        calls.append(reserved.group.station_id)
        raise AcquisitionFailure("timeout", source_wide=True)

    def cycle() -> CycleResult:
        return run_cycle(
            archive,
            POLICY,
            GATE,
            knmi_refresh.variables,
            acquire,
            clock=clock,
            sleep=clock.sleep,
        )

    idle = cycle()
    assert idle.requests == 0 and idle.stopped is not None
    assert (idle.stopped.decision, idle.stopped.next_due) == (
        "idle",
        NOW + POLICY.coalesce,
    )
    clock.advance(seconds=60)
    failed = cycle()
    assert [outcome.result for outcome in failed.outcomes] == ["timeout"]
    assert calls == ["A"] and clock.slept == []
    assert failed.stopped is not None and failed.stopped.decision == "backoff"
    assert failed.stopped.gate is not None
    assert failed.stopped.gate.opens_at == clock() + GATE.initial_backoff


def test_short_cycles_do_not_reach_the_oldest_work_slot(
    archive: ObservationArchive,
) -> None:
    old = TICK - timedelta(days=2)
    archive.record_event(event("updated", old), NOW - STEP, scopes("B"), POLICY)
    clock = Clock(NOW)
    calls = []

    def limited(reserved: Claim) -> TickAcquisition:
        calls.append(reserved.group.station_id)
        raise AcquisitionFailure("rate-limited", source_wide=True)

    for index in range(4):
        created = TICK + STEP * index
        archive.record_event(event(valid=created), clock(), scopes("A"), POLICY)
        clock.now = max(clock() + POLICY.coalesce, created)
        result = run_cycle(
            archive,
            POLICY,
            GATE,
            knmi_refresh.variables,
            limited,
            clock=clock,
            sleep=clock.sleep,
        )
        assert result.requests == 1
        assert result.stopped is not None and result.stopped.decision == "rate-limited"
        assert (
            result.stopped.gate is not None and result.stopped.gate.opens_at is not None
        )
        clock.now = result.stopped.gate.opens_at
    assert calls == ["A"] * 4
    assert any(item.valid_at == old for item in archive.pending_work(10))


# Corrections, revisions and acquisition outcomes


def test_correction_is_eligible_despite_fresh_data_and_a_completed_import(
    archive: ObservationArchive,
) -> None:
    (scope,) = scopes(parameters=("ta",))
    station = scope.station
    original = WeatherObservation(
        station, knmi_refresh.PARAMETERS["ta"], 10.9, TICK, NOW
    )
    chunk = HistoricalChunk(
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        station,
        TICK,
        TICK + STEP,
        ("ta",),
    )
    archive.import_chunk(chunk, (original,), acquired_at=NOW, imported_at=NOW)
    assert archive.completed_chunks((chunk,)) == {chunk}
    (status,) = inspect(archive, (scope,), GATE, now=NOW)
    assert status.freshness == "fresh"

    later = NOW + timedelta(hours=1)
    archive.record_event(event("updated"), later, (scope,), POLICY)
    reserved = claim(archive, later + POLICY.coalesce)
    at = later + POLICY.coalesce
    assert finish(archive, reserved, at, {TICK: {"ta": 10.9}}) == {"complete": 1}
    rows = archive.query_observations(station, history=True)
    assert [row.observation.value for row in rows] == [10.9]
    assert rows[0].last_import is not None and rows[0].last_import.imported_at == at

    archive.record_event(event("updated", identity="second"), at, (scope,), POLICY)
    again = at + POLICY.coalesce
    finish(archive, claim(archive, again), again, {TICK: {"ta": 11.2}})
    rows = archive.query_observations(station, history=True)
    assert [row.observation.value for row in rows] == [10.9, 11.2]
    assert archive.stats().observation_retrievals == 3


def test_update_during_acquisition_is_not_consumed_by_the_older_claim(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event("created"), NOW, scopes(), POLICY)
    at = NOW + POLICY.coalesce
    reserved = claim(archive, at)
    arrival = at + timedelta(seconds=2)
    update = archive.record_event(event("updated"), arrival, scopes(), POLICY)
    assert update.merged_work == 1
    assert finish(archive, reserved, at + timedelta(seconds=3)) == {"updated": 1}
    (item,) = archive.pending_work(10)
    assert (item.generation, item.settled_generation, item.due_at, item.attempts) == (
        2,
        1,
        arrival + POLICY.coalesce,
        0,
    )
    summary = archive.collection_summary(knmi_notifications.SOURCE, at, POLICY)
    assert (summary.events, summary.pending_events) == (2, 1)
    second = claim(archive, arrival + POLICY.coalesce)
    assert finish(archive, second, arrival + POLICY.coalesce) == {"complete": 1}


@pytest.mark.parametrize("fails", [False, True])
def test_in_flight_update_burst_keeps_first_new_deadline(
    archive: ObservationArchive, fails: bool
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    start = NOW + POLICY.coalesce
    reserved = claim(archive, start)
    for offset in (10, 55, 100):
        archive.record_event(
            event("updated", identity=str(offset)),
            start + timedelta(seconds=offset),
            scopes(),
            POLICY,
        )
    done = start + timedelta(seconds=105)
    if fails:
        failure = AcquisitionFailure("http-error")
        outcome = archive.fail_work(reserved, done, POLICY, GATE, failure)
        assert outcome.ticks == {"updated": 1}
    else:
        assert finish(archive, reserved, done) == {"updated": 1}
    (pending,) = archive.pending_work(1)
    assert pending.due_at == start + timedelta(seconds=10) + POLICY.coalesce
    assert (pending.generation, pending.settled_generation, pending.attempts) == (
        4,
        0 if fails else 1,
        0,
    )
    assert claim(archive, done).group.items[0].generation == 4


def test_partial_station_coverage_keeps_the_remaining_work_and_event_open(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes("A", "B", "C"), POLICY)
    clock = Clock(NOW + POLICY.coalesce)
    first = claim(archive, clock())
    finish(archive, first, clock())
    clock.advance(seconds=10)
    second = claim(archive, clock())
    outcome = archive.fail_work(
        second, clock(), POLICY, GATE, AcquisitionFailure("http-error")
    )
    assert outcome.ticks == {"retry": 1}
    summary = archive.collection_summary(knmi_notifications.SOURCE, clock(), POLICY)
    assert summary.work == {"completed": 1, "eligible": 1, "retry-wait": 1}
    assert summary.pending_events == 1


@pytest.mark.parametrize(
    ("values", "ticks"),
    [
        ({TICK: {"ta": 1.0, "ff": 2.0}}, {"complete": 1}),
        ({TICK: {"ta": None, "ff": 2.0}}, {"partial": 1}),
        ({TICK: {"ff": 2.0}}, {"partial": 1}),
        ({TICK: {}}, {"partial": 1}),
        ({}, {"retry": 1}),
        ({TICK - STEP: {"ta": 1.0, "ff": 1.0}}, {"retry": 1}),
    ],
    ids=["complete", "null", "omitted", "no-parameter", "empty", "missing-tick"],
)
def test_response_completeness_decides_completion_or_bounded_retry(
    archive: ObservationArchive,
    values: dict[datetime, dict[str, float | None]],
    ticks: dict[str, int],
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    reserved = claim(archive, NOW + POLICY.coalesce)
    at = NOW + POLICY.coalesce
    if TICK - STEP in values:
        # A response outside the claimed ticks is rejected by the archive.
        acquisition = answer(reserved, at, values)
        outcome = archive.finish_work(
            reserved, at, POLICY, acquisition, {TICK: "not-yet-available"}
        )
        assert outcome.result == "archive-error"
        assert archive.lightweight_stats().observations == 0
        return
    assert finish(archive, reserved, at, values) == ticks


def test_missing_tick_retries_are_bounded_and_a_later_event_reactivates(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    clock = Clock(NOW + POLICY.coalesce)
    delays = []
    for attempt in range(1, POLICY.max_attempts + 1):
        reserved = claim(archive, clock())
        ticks = finish(archive, reserved, clock(), {})
        if attempt < POLICY.max_attempts:
            assert ticks == {"retry": 1}
            (item,) = archive.pending_work(1)
            delays.append(item.due_at - clock())
            clock.now = item.due_at
        else:
            assert ticks == {"incomplete": 1}
    assert delays == [timedelta(minutes=minutes) for minutes in (10, 20, 40, 60)]
    assert archive.pending_work(1) == []
    assert conditions(archive, clock()) == {"incomplete": 1}
    summary = archive.collection_summary(knmi_notifications.SOURCE, clock(), POLICY)
    assert summary.pending_events == 0

    receipt = archive.record_event(event("updated"), clock(), scopes(), POLICY)
    assert receipt.reactivated_work == 1
    (item,) = archive.pending_work(1)
    assert (item.attempts, item.generation, item.motivation) == (0, 2, "correction")


@pytest.mark.parametrize(
    ("reason", "source_wide"),
    [
        ("rate-limited", True),
        ("server-error", True),
        ("credentials-rejected", True),
        ("configuration-required", True),
        ("http-error", False),
        ("archive-error", False),
    ],
)
def test_operational_failure_keeps_data_attempts_and_recovers(
    archive: ObservationArchive, reason: str, source_wide: bool
) -> None:
    clock = Clock(NOW + POLICY.coalesce)
    archive.record_event(event(), NOW, scopes(), POLICY)
    assert finish(archive, claim(archive, clock()), clock(), {}) == {"retry": 1}
    clock.advance(minutes=10)
    for _ in range(5):
        archive = ObservationArchive(archive.path)
        reserved = claim(archive, clock())
        if reason == "archive-error":
            result = archive.finish_work(
                reserved,
                clock(),
                POLICY,
                replace(
                    answer(reserved, clock()), station=StationIdentity("KNMI", "B")
                ),
                {TICK: "complete"},
            )
        else:
            result = archive.fail_work(
                reserved,
                clock(),
                POLICY,
                GATE,
                AcquisitionFailure(
                    reason,
                    source_wide=source_wide,
                    retry_after=timedelta(minutes=75)
                    if reason == "rate-limited"
                    else None,
                ),
            )
        assert result.result == reason
        (pending,) = archive.pending_work(1)
        assert (pending.attempts, pending.result) == (1, reason)
        gate = archive.source_gate(knmi_refresh.SOURCE, clock())
        assert gate.opens_at is not None
        if reason == "rate-limited":
            assert gate.opens_at == clock() + timedelta(minutes=75)
        if reason in ("credentials-rejected", "configuration-required"):
            assert gate.health == reason
        assert not archive.claim_work(clock(), POLICY, GATE, oldest=False).claim
        clock.now = max(pending.due_at, gate.opens_at)
    assert finish(archive, claim(archive, clock()), clock()) == {"complete": 1}


@pytest.mark.parametrize(
    "values", [{}, {TICK: {"ff": 2.0}}, {TICK: {"ta": 1.0, "ff": 2.0}}]
)
def test_event_snapshots_never_satisfy_historical_checkpoints(
    archive: ObservationArchive, values: dict[datetime, dict[str, float | None]]
) -> None:
    (scope,) = scopes()
    archive.record_event(event(), NOW, (scope,), POLICY)
    at = NOW + POLICY.coalesce
    reserved = claim(archive, at)
    finish(archive, reserved, at, values)
    chunk = HistoricalChunk(
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        scope.station,
        TICK,
        TICK + STEP,
        scope.parameters,
    )
    assert archive.completed_chunks((chunk,)) == set()
    with closing(sqlite3.connect(archive.path)) as db:
        assert db.execute(
            "SELECT acquisition_kind, observation_count, reported_ticks FROM historical_imports"
        ).fetchone() == (
            "event",
            sum(map(len, values.values())),
            '["2026-12-15T15:00:00.000000+00:00"]' if values else "[]",
        )
    history = answer(reserved, at + STEP)
    stats = archive.import_chunk(
        chunk,
        history.observations,
        acquired_at=history.retrieved_at,
        imported_at=history.retrieved_at,
    )
    assert stats is not None
    reopened = ObservationArchive(archive.path)
    assert reopened.completed_chunks((chunk,)) == {chunk}
    assert reopened.import_chunk(chunk, ()) is None


@pytest.mark.parametrize("values", [{"ff": None}, {}], ids=["null", "omitted"])
def test_partial_snapshot_does_not_claim_earlier_values(
    archive: ObservationArchive, values: dict[str, float | None]
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    first = NOW + POLICY.coalesce
    station = scopes()[0].station
    finish(archive, claim(archive, first), first)
    archive.record_event(event("updated"), first, scopes(), POLICY)
    second = first + POLICY.coalesce
    assert finish(
        archive, claim(archive, second), second, {TICK: {"ta": 2.0, **values}}
    ) == {"partial": 1}
    (item,) = archive.recent_work(1)
    assert (item.state, item.result) == ("completed", "partial")
    (temperature, wind) = archive.query_observations(station)
    assert temperature.last_import is not None
    assert temperature.last_import.acquired_at == second
    assert wind.last_import is not None
    assert temperature.last_import.reported_ticks == (TICK,)
    assert temperature.last_import.acquisition_kind == "event"
    if values:
        assert wind.observation.value is None and wind.last_import.acquired_at == second
    else:
        assert wind.observation.value == 1.0 and wind.last_import.acquired_at == first


def test_invalid_scope_is_terminal_without_claiming_absence(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    at = NOW + POLICY.coalesce
    result = archive.fail_work(
        claim(archive, at),
        at,
        POLICY,
        GATE,
        AcquisitionFailure("invalid-scope", permanent_scope=True),
    )
    assert result.ticks == {"invalid": 1}
    (work,) = archive.recent_work(1)
    assert (work.state, work.result, work.attempts) == ("invalid", "invalid-scope", 0)
    later = at + timedelta(days=1)
    reopened = ObservationArchive(archive.path)
    repeat = reopened.record_event(event("updated"), later, scopes(), POLICY)
    assert (repeat.invalid_work, repeat.reactivated_work) == (1, 0)
    assert reopened.claim_work(later, POLICY, GATE, oldest=False).decision == "idle"
    assert (
        reopened.collection_summary(
            knmi_notifications.SOURCE, later, POLICY
        ).pending_events
        == 0
    )
    corrected = event("updated", identity="corrected-selection")
    assert reopened.record_event(corrected, later, scopes("B"), POLICY).new_work == 1


def test_configuration_change_creates_new_work_without_reinterpreting_completed_work(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    at = NOW + POLICY.coalesce
    finish(archive, claim(archive, at), at)
    receipt = archive.record_event(
        event("updated"), at, scopes(parameters=("ta",)), POLICY
    )
    assert receipt.new_work == 1
    (pending,) = archive.pending_work(10)
    assert pending.parameters == ("ta",)
    (done,) = archive.recent_work(10)
    assert (done.parameters, done.state, done.result) == (
        ("ff", "ta"),
        "completed",
        "complete",
    )


# Shared coordination and concurrency


def test_refresh_and_event_work_share_the_source_gate(
    archive: ObservationArchive,
) -> None:
    (scope,) = scopes(parameters=("ta",))
    archive.record_event(event(), NOW, (scope,), POLICY)
    at = NOW + POLICY.coalesce
    assert archive.reserve_refresh(scope, at, GATE).decision == "reserved"
    blocked = archive.claim_work(at, POLICY, GATE, oldest=False)
    assert blocked.decision == "in-progress"
    later = at + GATE.reservation_time
    reserved = claim(archive, later)
    limited = AcquisitionFailure(
        "rate-limited", source_wide=True, retry_after=timedelta(minutes=75)
    )
    archive.fail_work(reserved, later, POLICY, GATE, limited)
    (status,) = inspect(archive, (scope,), GATE, now=later)
    assert status.decision == "rate-limited"
    assert status.next_request == later + timedelta(minutes=75)
    calls: list[RefreshScope] = []

    def acquire(selected: RefreshScope) -> Acquisition:
        calls.append(selected)
        return Acquisition(later, None, ())

    refresh_cycle(archive, (scope,), GATE, acquire, clock=lambda: later)
    assert calls == []
    deferred = archive.claim_work(
        later + timedelta(minutes=74), POLICY, GATE, oldest=False
    )
    assert deferred.decision == "rate-limited"
    assert deferred.gate is not None and deferred.gate.opens_at == later + timedelta(
        minutes=75
    )


def test_concurrent_process_cannot_claim_the_same_work(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    at = NOW + POLICY.coalesce
    claim(archive, at)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys\n"
            "from datetime import datetime\n"
            "from habiwise.knmi_refresh import EVENT_POLICY, POLICY\n"
            "from habiwise.observation_archive import ObservationArchive\n"
            "result = ObservationArchive(sys.argv[1]).claim_work("
            "datetime.fromisoformat(sys.argv[2]), EVENT_POLICY, POLICY, oldest=False)\n"
            "print(result.decision, result.claim is None)\n",
            str(archive.path),
            (at + timedelta(seconds=30)).isoformat(),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert child.stdout.split() == ["idle", "True"]


class ContendingArchive(ObservationArchive):
    """Signal before trying to take an already held SQLite writer lock."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.started = Event()

    @contextmanager
    def _connect(
        self, *, write: bool = False, create: bool = False
    ) -> Iterator[sqlite3.Connection]:
        if write:
            self.started.set()
        with super()._connect(write=write, create=create) as db:
            yield db


@pytest.mark.parametrize("route", ["event", "refresh", "import"])
def test_all_managed_reservations_sample_after_waiting_for_write_lock(
    archive: ObservationArchive, route: str
) -> None:
    (scope,) = scopes()
    archive.record_event(event(), NOW, (scope,), POLICY)
    clock = Clock(NOW + POLICY.coalesce)
    started_at = clock()
    writer = ContendingArchive(archive.path)

    def reserve() -> datetime | None:
        if route == "refresh":
            return writer.reserve_refresh(scope, clock, GATE).reserved_at
        if route == "import":
            return writer.reserve_source(scope.source, clock, GATE).attempted_at
        result = writer.claim_work(clock, POLICY, GATE, oldest=False)
        assert result.claim is not None
        return result.claim.attempted_at

    with closing(sqlite3.connect(archive.path, isolation_level=None)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(reserve)
            try:
                assert writer.started.wait(2)
                assert not future.done()
                clock.advance(seconds=4)
            finally:
                lock.rollback()
            assert future.result(timeout=5) == clock()

    archive.release_source(scope.source, clock(), RefreshCompletion("stored", "ok"))
    early = started_at + GATE.request_spacing
    blocked = archive.reserve_source(scope.source, early, GATE)
    assert (blocked.decision, blocked.opens_at) == (
        "spacing",
        clock() + GATE.request_spacing,
    )
    assert archive.reserve_source(
        scope.source, clock() + GATE.request_spacing, GATE
    ).reserved


@pytest.mark.parametrize("route", ["event", "refresh", "import"])
def test_contended_publish_does_not_backdate_readings(
    archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    (scope,) = scopes()
    archive.record_event(event(), NOW, (scope,), POLICY)
    clock = Clock(NOW + POLICY.coalesce)
    if route == "event":
        reserved = claim(archive, clock())
        acquired = answer(reserved, clock())
        readings = acquired.observations
    else:
        readings = tuple(
            WeatherObservation(scope.station, variable, 1.0, TICK, clock())
            for variable in scope.variables
        )
    retrieved_at = clock()
    if route == "refresh":
        assert archive.reserve_refresh(scope, clock(), GATE).decision == "reserved"
    if route == "import":
        assert archive.reserve_source(scope.source, clock(), GATE).reserved

        # The historical importer already samples its default inside the transaction.
        class FakeDateTime(datetime):
            @classmethod
            def now(cls, tz: object = None) -> "FakeDateTime":
                return cls.fromisoformat(clock().isoformat())

        monkeypatch.setattr("habiwise.observation_archive.datetime", FakeDateTime)
    writer = ContendingArchive(archive.path)

    def publish() -> None:
        if route == "event":
            result = writer.finish_work(
                reserved, clock, POLICY, acquired, {TICK: "complete"}
            )
            assert result.result == "stored"
        elif route == "refresh":
            writer.finish_refresh(
                scope,
                retrieved_at,
                RefreshCompletion("stored", "ok", response_at=retrieved_at),
                Acquisition(
                    retrieved_at,
                    WeatherStation(
                        scope.station, "Example station", Coordinates(52, 5)
                    ),
                    readings,
                ),
                clock=clock,
            )
        else:
            chunk = HistoricalChunk(
                knmi_edr.COLLECTION,
                knmi_edr.DATASET_VERSION,
                scope.station,
                TICK,
                TICK + STEP,
                scope.parameters,
            )
            assert (
                writer.import_chunk(
                    chunk,
                    readings,
                    acquired_at=retrieved_at,
                    source_claim=(scope.source, retrieved_at),
                )
                is not None
            )

    with closing(sqlite3.connect(archive.path, isolation_level=None)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(publish)
            try:
                assert writer.started.wait(2)
                assert not future.done()
                clock.advance(seconds=1)
                cutoff = clock()
                assert archive.query_observations(scope.station, as_of=cutoff) == []
                clock.advance(seconds=1)
            finally:
                lock.rollback()
            future.result(timeout=5)

    assert archive.query_observations(scope.station, as_of=cutoff) == []
    rows = archive.query_observations(scope.station, as_of=clock())
    assert len(rows) == len(readings)
    assert all(
        row.first_available_at == row.last_available_at == clock()
        and row.first_retrieved_at == row.last_retrieved_at == retrieved_at
        for row in rows
    )


def test_superseded_claim_cannot_publish_and_interrupted_work_recovers(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    at = NOW + POLICY.coalesce
    stale = claim(archive, at)
    assert conditions(archive, at) == {"in-progress": 1}
    after = at + GATE.reservation_time
    assert conditions(archive, after) == {"interrupted": 1}
    fresh = claim(ObservationArchive(archive.path), after)
    late = archive.finish_work(
        stale, after, POLICY, answer(stale, after), {TICK: "complete"}
    )
    assert late.result == "superseded"
    assert archive.lightweight_stats().observations == 0
    assert finish(archive, fresh, after + timedelta(seconds=1)) == {"complete": 1}
    assert archive.lightweight_stats().observations == 2


def test_archive_write_failure_rolls_back_and_keeps_work_pending(
    archive: ObservationArchive,
) -> None:
    archive.record_event(event(), NOW, scopes(), POLICY)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            """CREATE TRIGGER reject_receipt BEFORE INSERT ON observation_retrievals
               BEGIN SELECT RAISE(ABORT, 'private response text'); END"""
        )
    at = NOW + POLICY.coalesce
    reserved = claim(archive, at)
    acquisition = answer(reserved, at)
    outcome = archive.finish_work(reserved, at, POLICY, acquisition, {TICK: "complete"})
    assert (outcome.result, outcome.ticks) == ("archive-error", {"retry": 1})
    assert archive.lightweight_stats().observations == 0
    (item,) = archive.pending_work(1)
    assert (item.result, item.attempts, item.due_at) == (
        "archive-error",
        0,
        at + POLICY.persistence_retry,
    )
    gate = archive.source_gate(knmi_refresh.SOURCE, at)
    assert (gate.decision, gate.health) == ("spacing", "ok")


def test_receipt_failure_and_backlog_limit_leave_no_partial_event(
    archive: ObservationArchive,
) -> None:
    small = replace(POLICY, max_pending_work=2)
    archive.record_event(event(identity="one"), NOW, scopes("A", "B"), small)
    with pytest.raises(ArchiveError, match="pending work limit"):
        archive.record_event(
            event(identity="two", valid=TICK + STEP), NOW, scopes(), small
        )
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, small)
    assert (summary.events, sum(summary.work.values())) == (1, 2)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            """CREATE TRIGGER reject_link BEFORE INSERT ON notification_event_work
               BEGIN SELECT RAISE(ABORT, 'disk full'); END"""
        )
    with pytest.raises(ArchiveError):
        archive.record_event(event(identity="three"), NOW, scopes("C"), POLICY)
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, sum(summary.work.values())) == (1, 2)


# Retention and schema


def test_retention_prunes_settled_events_and_keeps_pending_work(
    archive: ObservationArchive,
) -> None:
    old = NOW - timedelta(days=9)
    archive.record_event(
        event(valid=TICK - timedelta(days=9), identity="old"), old, scopes(), POLICY
    )
    finish(archive, claim(archive, old + POLICY.coalesce), old + POLICY.coalesce)
    archive.record_event(
        event("updated", TICK - timedelta(days=9), identity="open"),
        old,
        scopes("B"),
        POLICY,
    )
    archive.record_event(event(), NOW, scopes(), POLICY)
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, summary.prunable_events) == (3, 1)
    assert archive.prune_notifications(NOW, POLICY) == 2
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert (summary.events, summary.pending_events) == (2, 2)
    assert summary.work == {"coalescing": 1, "eligible": 1}
    repeat = archive.record_event(
        event(valid=TICK - timedelta(days=9), identity="old"), NOW, scopes(), POLICY
    )
    assert (repeat.outcome, repeat.new_work) == ("new", 1)


def test_storage_bound_prunes_oldest_settled_events_before_retention(
    archive: ObservationArchive,
) -> None:
    bounded = replace(POLICY, max_retained_events=2)
    for index in range(3):
        valid = TICK - STEP * (3 - index)
        at = NOW + timedelta(minutes=index * 2)
        archive.record_event(event(valid=valid), at, scopes(), bounded)
        finish(archive, claim(archive, at + bounded.coalesce), at + bounded.coalesce)
    archive.record_event(event(identity="pending"), NOW, scopes("B"), bounded)
    assert archive.prune_notifications(NOW + timedelta(minutes=10), bounded) == 2
    summary = archive.collection_summary(knmi_notifications.SOURCE, NOW, bounded)
    assert (summary.events, summary.pending_events) == (2, 1)


def test_event_admission_preserves_pending_events_and_recovers(
    archive: ObservationArchive,
) -> None:
    bounded = replace(
        POLICY, max_retained_events=2, event_admission_limit=3, max_pending_work=1
    )
    events = [event("updated", identity=str(index)) for index in range(4)]
    for notification in events[:3]:
        archive.record_event(notification, NOW, scopes(), bounded)
    later = NOW + timedelta(days=9)
    assert archive.prune_notifications(later, bounded) == 0
    with pytest.raises(ArchiveError, match="event admission limit"):
        archive.record_event(events[3], later, scopes(), bounded)
    assert (
        archive.record_event(events[0], later, scopes(), bounded).outcome == "duplicate"
    )
    assert (
        archive.collection_summary(
            knmi_notifications.SOURCE, later, bounded
        ).pending_events
        == 3
    )
    finish(archive, claim(archive, later), later)
    assert (
        archive.record_event(events[3], later, scopes(), bounded).reactivated_work == 1
    )
    assert (
        archive.collection_summary(knmi_notifications.SOURCE, later, bounded).events
        <= 3
    )


def test_earlier_development_archive_without_event_tables_is_rejected(
    archive: ObservationArchive,
) -> None:
    with closing(sqlite3.connect(archive.path)) as db, db:
        for table in (
            "notification_event_work",
            "notification_work",
            "notification_events",
            "notification_sessions",
        ):
            db.execute(f"DROP TABLE {table}")
    original = archive.path.read_bytes()
    with pytest.raises(ArchiveError, match="earlier development schema"):
        archive.record_event(event(), NOW, scopes(), POLICY)
    with pytest.raises(ArchiveError, match="earlier development schema"):
        archive.collection_summary(knmi_notifications.SOURCE, NOW, POLICY)
    assert archive.path.read_bytes() == original


def test_initial_event_layout_is_rejected_without_writing(
    archive: ObservationArchive,
) -> None:
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("ALTER TABLE observation_retrievals DROP COLUMN retrieved_at")
    original = archive.path.read_bytes()
    with pytest.raises(ArchiveError, match="earlier development schema"):
        ObservationArchive(archive.path).initialize()
    assert archive.path.read_bytes() == original


def test_session_client_id_is_stable_and_a_lost_session_requires_subscription(
    archive: ObservationArchive,
) -> None:
    client, subscribed = archive.notification_session(knmi_notifications.SOURCE, NOW)
    assert not subscribed
    assert str(uuid.UUID(client, version=4)) == client
    archive.record_subscription(knmi_notifications.SOURCE, NOW)
    again = archive.notification_session(knmi_notifications.SOURCE, NOW, connected=True)
    assert again == (client, True)
    lost = archive.notification_session(knmi_notifications.SOURCE, NOW, connected=False)
    assert lost == (client, False)


# Operational CLI


def test_cli_preview_and_status_stay_offline(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    unexpected = Mock(side_effect=AssertionError("unexpected network use"))
    monkeypatch.setattr(mqtt, "Client", unexpected)
    monkeypatch.setattr(knmi_edr, "fetch_ticks", unexpected)
    monkeypatch.setattr(_event_cli, "_utc_now", lambda: NOW + POLICY.coalesce)
    missing = tmp_path / "missing.sqlite3"
    selection = ["--station", "A", "--parameters", "ta,ff"]
    for command in (["receive-knmi", *selection], ["process-knmi"]):
        assert observation_archive_cli.main(["--database", str(missing), *command]) == 0
    assert not missing.exists()
    assert "MQTT connections 0" in capsys.readouterr().out
    archive.record_event(event(), NOW, scopes("A", "B"), POLICY)
    original = archive.path.read_bytes()
    database = ["--database", str(archive.path)]
    for command in (["process-knmi"], ["event-status"], ["receive-knmi", *selection]):
        assert observation_archive_cli.main([*database, *command]) == 0
    output = capsys.readouterr().out
    assert "Planned request 1 (priority)  A  ff,ta  2026-12-15T15:00:00Z" in output
    assert "Planned request 2 (priority)  B" in output
    assert "Events 1  Pending 1  Settled 0" in output
    assert "Work pending 2  eligible 2" in output
    assert "Production client ID not yet created" in output
    assert archive.path.read_bytes() == original
    unexpected.assert_not_called()


@pytest.mark.parametrize("another_group", [False, True])
def test_cli_immediate_repeat_respects_eligibility_and_spacing(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    another_group: bool,
) -> None:
    (scope,) = scopes("0-20000-0-06249")
    archive.record_event(event(), NOW, (scope,), POLICY)
    archive.record_event(
        event("updated"), NOW + timedelta(seconds=30), (scope,), POLICY
    )
    (other,) = scopes("B")
    if another_group:
        archive.record_event(event(identity="other-station"), NOW, (other,), POLICY)
    clock = Clock(NOW + POLICY.coalesce)
    monkeypatch.setattr(_event_cli, "_utc_now", clock)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "fictional-key")
    station = scope.station
    readings = tuple(
        WeatherObservation(station, knmi_refresh.PARAMETERS[name], value, TICK, clock())
        for name, value in (("ff", 27.54), ("ta", 10.9))
    )
    response = knmi_edr.StationObservations(
        station, None, clock(), readings, (), 1, (TICK,)
    )

    def fetch_group(
        station_id: str, *args: object, **kwargs: object
    ) -> knmi_edr.StationObservations:
        if station_id == other.station.station_id:
            return replace(
                response,
                station=other.station,
                retrieved_at=clock(),
                observations=tuple(
                    replace(reading, station=other.station, retrieved_at=clock())
                    for reading in readings
                ),
            )
        return response

    fetch = Mock(side_effect=fetch_group)
    monkeypatch.setattr(knmi_edr, "fetch_ticks", fetch)
    command = [
        "--database",
        str(archive.path),
        "process-knmi",
        "--execute",
        "--max-requests",
        "1",
    ]
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    assert "Provider requests 1" in output
    assert "result stored  ticks complete 1" in output
    assert fetch.call_args.args == ("0-20000-0-06249", TICK, TICK)
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    if another_group:
        assert "Provider requests 1" in output
        assert fetch.call_args.args == ("B", TICK, TICK)
        assert fetch.call_count == 2 and clock.slept == [
            GATE.request_spacing.total_seconds()
        ]
    else:
        assert "Provider requests 0" in output and "No eligible work" in output
        assert fetch.call_count == 1 and not clock.slept
    assert (
        observation_archive_cli.main(["--database", str(archive.path), "event-status"])
        == 0
    )
    assert f"completed {2 if another_group else 1}" in capsys.readouterr().out
    rows = archive.query_observations(station)
    assert [(row.observation.valid_at, row.observation.value) for row in rows] == [
        (TICK, 10.9),
        (TICK, 27.54),
    ]
    assert all(
        row.last_import is not None
        and row.last_import.chunk.source == knmi_edr.COLLECTION
        and row.last_import.acquired_at == NOW + POLICY.coalesce
        for row in rows
    )


def test_cli_execute_requires_the_edr_key_and_valid_budget(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(knmi_edr.API_KEY_ENV, raising=False)
    database = ["--database", str(archive.path), "process-knmi"]
    assert observation_archive_cli.main([*database, "--execute"]) == 2
    assert observation_archive_cli.main([*database, "--max-requests", "11"]) == 2
    assert "request budget" in capsys.readouterr().err
