"""A committed reservation is not authority to dispatch: the clock is judged again.

Every provider dispatch (event-driven and recovery acquisition, station refresh,
historical import, MQTT connections, catalogue and observation requests) decides
again immediately before transport work starts, and the report separates a
reservation, a dispatched request and a stored response.
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from _time_support import EVENTS, SELECTION, T0, TICK, Clocks, snapshot
from test_time_integrity_commands import (
    DAYS_30,
    REFUSED,
    SYNC,
    edr_response,
    main,
    seeded,
    stamp,
)

from habiwise import (
    _time_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    time_integrity,
    wow,
)
from habiwise.event_collection import (
    Claim,
    ClaimResult,
    TickAcquisition,
    plan_groups,
    run_cycle,
    select_group,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.time_integrity import DispatchRefused, Operation


def step_after_reservation(
    monkeypatch: pytest.MonkeyPatch, clocks: Clocks, method: str
) -> None:
    """Step the wall clock immediately after the named reservation committed."""
    original = getattr(ObservationArchive, method)

    def reserve(self: ObservationArchive, *args: Any, **kwargs: Any) -> Any:
        result = original(self, *args, **kwargs)
        clocks.step(DAYS_30)
        return result

    monkeypatch.setattr(ObservationArchive, method, reserve)


def counts(database: Path) -> dict[str, Any]:
    with closing(sqlite3.connect(database)) as db:
        (held,) = db.execute(
            "SELECT COUNT(*) FROM refresh_sources WHERE reserved_until IS NOT NULL"
        ).fetchone()
        (claimed,) = db.execute(
            "SELECT COUNT(*) FROM notification_work WHERE claimed_at IS NOT NULL"
            " AND state = 'pending'"
        ).fetchone()
        (attempts,) = db.execute(
            "SELECT COALESCE(SUM(attempts), 0) FROM notification_work"
        ).fetchone()
        (stored,) = db.execute("SELECT COUNT(*) FROM observation_retrievals").fetchone()
    return {"held": held, "claimed": claimed, "attempts": attempts, "stored": stored}


def confirmed_group(database: Path) -> str:
    archive = ObservationArchive(database)
    streak = archive.priority_streak(knmi_refresh.SOURCE)
    groups = plan_groups(archive.pending_work(EVENTS.max_pending_work), T0, EVENTS)
    return select_group(groups, streak, EVENTS, oldest=False)[0].fingerprint


def acquisition_arguments(database: Path, confirmed: bool) -> list[str]:
    arguments = ["process-knmi", "--execute", "--max-requests", "1"]
    if confirmed:
        arguments += ["--expect-group", confirmed_group(database)]
    return arguments


# --- Event-driven acquisition: reservation, then a step, then no request ---------------------


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_step_right_after_the_reservation_prevents_the_request_and_keeps_the_hold(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    confirmed: bool,
) -> None:
    seeded(database)
    clocks.sync = SYNC
    arguments = acquisition_arguments(database, confirmed)
    step_after_reservation(monkeypatch, clocks, "claim_work")
    capsys.readouterr()
    assert main(database, *arguments) == REFUSED
    captured = capsys.readouterr()
    assert providers["edr"].call_count == 0, "the provider callback must not run"
    assert "Provider requests 0" in captured.out
    assert "Reserved but not dispatched 1" in captured.out
    assert "no provider request was made" in captured.out
    state = counts(database)
    assert state["held"] == 1, "the provider gate is not released early"
    assert state["claimed"] >= 1, "the work lease is not released early"
    assert state["attempts"] == 0, "no failure was invented for a request never made"
    assert state["stored"] == 0


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_step_during_the_request_counts_it_even_though_settlement_is_refused(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
    confirmed: bool,
) -> None:
    """The independent review's reproduction: it printed `Provider requests 0`."""
    seeded(database)
    clocks.sync = SYNC
    arguments = acquisition_arguments(database, confirmed)

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        clocks.step(DAYS_30)
        return edr_response(station_id)

    providers["edr"].side_effect = respond
    capsys.readouterr()
    assert main(database, *arguments) == REFUSED
    captured = capsys.readouterr()
    assert providers["edr"].call_count == 1
    assert "Provider requests 1" in captured.out
    assert "Provider requests 0" not in captured.out
    assert "Unrecorded responses 1" in captured.out
    assert "counted above" in captured.out
    assert counts(database)["stored"] == 0


@pytest.mark.parametrize(
    "failure", ["timeout", "http-error", "network-error", "rate-limited"]
)
def test_a_dispatched_request_stays_counted_whatever_the_provider_did(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    seeded(database)
    clocks.sync = SYNC
    providers["edr"].side_effect = knmi_edr.KnmiProviderError("failed", reason=failure)
    capsys.readouterr()
    status = main(database, "process-knmi", "--execute", "--max-requests", "1")
    captured = capsys.readouterr()
    assert providers["edr"].call_count == 1
    assert "Provider requests 1" in captured.out
    assert status == 1, "a provider failure is not a clock refusal"


def test_a_failure_whose_accounting_survives_a_step_is_counted_and_recorded(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Settlement of the invocation's own reservation completes after a step."""
    seeded(database)
    clocks.sync = SYNC

    def fail(*args: object, **kwargs: object) -> object:
        clocks.step(DAYS_30)
        raise knmi_edr.KnmiProviderError("timed out", reason="timeout")

    providers["edr"].side_effect = fail
    capsys.readouterr()
    main(database, "process-knmi", "--execute", "--max-requests", "1")
    captured = capsys.readouterr()
    assert "Provider requests 1" in captured.out
    state = counts(database)
    assert state["held"] == 0, "the owned reservation was settled"
    with closing(sqlite3.connect(database)) as db:
        (failures,) = db.execute("SELECT failures FROM refresh_sources").fetchone()
    assert failures == 1, "the provider failure still advanced the shared backoff"


# --- Loop-level accounting, independent of any CLI ---------------------------------------------


class FakeStore:
    """Just enough of a work store to drive `run_cycle`'s dispatch decisions."""

    def __init__(self, claim: Claim, refuse_finish: bool = False) -> None:
        self.claim = claim
        self.refuse_finish = refuse_finish
        self.calls: list[str] = []

    def claim_work(self, *args: object, **kwargs: object) -> ClaimResult:
        self.calls.append("claim")
        return ClaimResult("reserved", self.claim, None)

    def finish_work(self, *args: object, **kwargs: object) -> object:
        self.calls.append("finish")
        assert time_integrity.current() is not None
        raise time_integrity.ClockRefused(
            time_integrity.current().assess(),  # type: ignore[union-attr]
            Operation.ACQUIRE,
            "finish_work",
        )

    def fail_work(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("no failure may be recorded for a request never made")

    def prune_notifications(self, *args: object) -> int:
        raise AssertionError("pruning must not run on this path")


@pytest.fixture
def claim(clocks: Clocks, database: Path) -> Claim:
    seeded(database)
    clocks.sync = SYNC
    archive = ObservationArchive(database)
    with time_integrity.active(clocks.guard()):
        result = archive.claim_work(T0, EVENTS, knmi_refresh.POLICY, oldest=False)
    assert result.claim is not None
    return result.claim


def cycle(
    store: FakeStore,
    clocks: Clocks,
    acquire: Callable[[Claim], TickAcquisition],
    expected: str | None = None,
) -> Any:
    with time_integrity.active(clocks.guard()):
        return run_cycle(
            store,  # type: ignore[arg-type]
            EVENTS,
            knmi_refresh.POLICY,
            knmi_refresh.variables,
            acquire,
            clock=time_integrity.now,
            sleep=lambda seconds: None,
            budget=1,
            expected_group=expected,
            may_prune=lambda: False,
        )


def acquisition(claim: Claim) -> TickAcquisition:
    group = claim.group
    station = knmi_refresh.scopes([group.station_id], ["ta"])[0].station
    return TickAcquisition(
        station, knmi_edr.COLLECTION, knmi_edr.DATASET_VERSION, T0, (), frozenset()
    )


@pytest.mark.parametrize("expected", [False, True])
def test_run_cycle_counts_a_dispatch_whose_settlement_was_refused(
    clocks: Clocks, claim: Claim, expected: bool
) -> None:
    store = FakeStore(claim)
    result = cycle(
        store, clocks, acquisition, claim.group.fingerprint if expected else None
    )
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 1, 0)
    assert result.outcomes == ()


def test_run_cycle_never_calls_the_provider_when_the_clock_steps_after_the_claim(
    clocks: Clocks, claim: Claim
) -> None:
    store = FakeStore(claim)
    called: list[Claim] = []

    def acquire(item: Claim) -> TickAcquisition:
        called.append(item)
        return acquisition(item)

    original = store.claim_work

    def claim_then_step(*args: object, **kwargs: object) -> ClaimResult:
        result = original(*args, **kwargs)
        clocks.step(DAYS_30)
        return result

    store.claim_work = claim_then_step  # type: ignore[method-assign]
    result = cycle(store, clocks, acquire)
    assert called == []
    assert (result.requests, result.unrecorded, result.undispatched) == (0, 0, 1)
    assert result.stopped is not None and result.stopped.decision == "clock-untrusted"
    assert store.calls == ["claim"], "no fail, finish or release was attempted"


def test_a_refusal_raised_by_the_transport_before_any_network_work_is_not_a_request(
    clocks: Clocks, claim: Claim
) -> None:
    def refuse(item: Claim) -> TickAcquisition:
        assessment = time_integrity.current().assess()  # type: ignore[union-attr]
        raise DispatchRefused(assessment, Operation.ACQUIRE, "knmi-edr")

    result = cycle(FakeStore(claim), clocks, refuse)
    assert (result.requests, result.unrecorded, result.undispatched) == (0, 0, 1)


def test_a_refusal_after_the_transport_started_is_counted_not_forgotten(
    clocks: Clocks, claim: Claim
) -> None:
    def second_request_refused(item: Claim) -> TickAcquisition:
        time_integrity.check_dispatch(Operation.ACQUIRE, "first", transport=True)
        clocks.step(DAYS_30)
        time_integrity.check_dispatch(Operation.ACQUIRE, "second", transport=True)
        raise AssertionError("unreachable")

    result = cycle(FakeStore(claim), clocks, second_request_refused)
    # The first attempt is a request made and counted. No response arrived, so
    # there is nothing to leave unrecorded (see test_time_integrity_accounting).
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 0, 0)


def test_a_provider_failure_without_an_outcome_object_is_still_a_request(
    clocks: Clocks, claim: Claim
) -> None:
    store = FakeStore(claim)
    store.fail_work = Mock(  # type: ignore[method-assign]
        side_effect=time_integrity.ClockRefused(
            clocks.guard().assess(), Operation.SETTLE, "fail_work"
        )
    )

    def timeout(item: Claim) -> TickAcquisition:
        raise AcquisitionFailure("timeout", source_wide=True)

    result = cycle(store, clocks, timeout)
    # Still a request. A timeout delivers no response, so none is unrecorded.
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 0, 0)


# --- The other dispatching commands -------------------------------------------------------------


def test_station_refresh_is_not_requested_after_a_step_following_its_reservation(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clocks.sync = SYNC
    assert main(database, "init") == 0
    fetch = Mock(side_effect=AssertionError("unexpected EDR request"))
    monkeypatch.setattr(knmi_edr, "fetch_observations", fetch)
    step_after_reservation(monkeypatch, clocks, "reserve_refresh")
    capsys.readouterr()
    assert main(database, "refresh-knmi", *SELECTION, "--execute") == REFUSED
    captured = capsys.readouterr()
    assert fetch.call_count == 0
    assert "Provider requests  0" in captured.out
    assert "Reserved but not dispatched" in captured.err
    assert counts(database)["held"] == 1


def test_historical_import_is_not_requested_after_a_step_following_its_reservation(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clocks.sync = SYNC
    assert main(database, "init") == 0
    fetch = Mock(side_effect=AssertionError("unexpected EDR request"))
    monkeypatch.setattr(knmi_edr, "fetch_history", fetch)
    step_after_reservation(monkeypatch, clocks, "reserve_source")
    start = TICK - timedelta(hours=2)
    capsys.readouterr()
    status = main(
        database,
        "import-knmi",
        *SELECTION,
        *("--start", stamp(start), "--end", stamp(start + timedelta(hours=1))),
        "--execute",
    )
    captured = capsys.readouterr()
    assert status == REFUSED
    assert fetch.call_count == 0
    assert "Attempts 0" in captured.out
    assert "no provider request or connection" in captured.err.replace("\n", " ") or (
        "opened no connection" in captured.err.replace("\n", " ")
    )
    assert counts(database)["held"] == 1


def test_a_connection_is_not_started_after_a_step_following_the_session_record(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clocks.sync = SYNC
    assert main(database, "init") == 0
    step_after_reservation(monkeypatch, clocks, "notification_session")
    capsys.readouterr()
    status = main(database, "receive-knmi", *SELECTION, "--live", "--seconds", "5")
    captured = capsys.readouterr()
    assert status == REFUSED
    assert providers["mqtt"].call_count == 0
    assert "No connection was attempted" in captured.err


# --- Transport layer: each request of a multi-request operation decides for itself --------------


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """A transport that fails the test if a request reaches the network layer."""
    fake = Mock(side_effect=AssertionError("a request reached the network"))
    monkeypatch.setattr(knmi_edr._OPENER, "open", fake)
    monkeypatch.setattr(wow._OPENER, "open", fake)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "dummy-edr-key-for-time-tests")
    return fake


def test_the_edr_transport_refuses_after_a_step_before_opening_anything(
    clocks: Clocks, opener: Mock
) -> None:
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(DAYS_30)
    with time_integrity.active(guard), pytest.raises(DispatchRefused):
        knmi_edr.fetch_station_catalogue()
    assert opener.call_count == 0
    assert guard.transports == 0


def test_a_catalogue_then_observations_sequence_decides_again_for_the_second_request(
    clocks: Clocks, opener: Mock
) -> None:
    clocks.sync = SYNC
    guard = clocks.guard()
    opener.side_effect = OSError("offline")  # the network layer is reached, then fails
    with time_integrity.active(guard), pytest.raises(knmi_edr.KnmiProviderError):
        knmi_edr.fetch_station_catalogue()
    assert opener.call_count == 1 and guard.transports == 1
    clocks.step(DAYS_30)
    with time_integrity.active(guard), pytest.raises(DispatchRefused):
        knmi_edr.fetch_observations("A", hours=1)
    assert opener.call_count == 1, "the observation request never reached the network"
    assert guard.transports == 1, "only the first request was initiated"


def test_the_wow_transport_refuses_after_a_step_before_opening_anything(
    clocks: Clocks, opener: Mock
) -> None:
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(DAYS_30)
    with time_integrity.active(guard), pytest.raises(DispatchRefused):
        wow.fetch_snapshot()
    assert opener.call_count == 0


def test_the_mqtt_connection_decides_immediately_before_connecting(
    clocks: Clocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    clocks.sync = SYNC
    guard = clocks.guard()
    client = Mock()
    limits = knmi_notifications.SessionLimits(5, 1)
    with time_integrity.active(guard):
        clocks.step(DAYS_30)
        with pytest.raises(DispatchRefused):
            knmi_notifications._start(
                client, "dummy-key", limits, clean_start=True, expiry=0
            )
    client.connect.assert_not_called()
    assert guard.transports == 0


def test_a_passing_transport_check_counts_the_request_before_it_can_fail(
    clocks: Clocks,
) -> None:
    clocks.sync = SYNC
    guard = clocks.guard()
    with time_integrity.active(guard):
        time_integrity.check_dispatch(Operation.ACQUIRE, "x", transport=True)
        time_integrity.check_dispatch(Operation.ACQUIRE, "loop")  # not transport
        assert time_integrity.transports() == 1


def test_without_a_guard_the_dispatch_checks_do_nothing_for_library_use() -> None:
    time_integrity.check_dispatch(Operation.ACQUIRE, "library", transport=True)
    assert time_integrity.transports() == 0


def test_every_dispatching_command_is_covered_by_a_declared_operation() -> None:
    """The checks above belong to the commands that need ACQUIRE or RECEIVE."""
    import argparse

    def args(command: str, **values: object) -> argparse.Namespace:
        defaults = {
            "execute": True,
            "live": True,
            "admit": True,
            "repair_future_cursor": False,
        }
        return argparse.Namespace(command=command, **{**defaults, **values})

    for command in ("process-knmi", "refresh-knmi", "import-knmi", "ingest-knmi"):
        assert Operation.ACQUIRE in _time_cli.operations(args(command))
    assert Operation.RECEIVE in _time_cli.operations(args("receive-knmi"))
    assert Operation.ACQUIRE in _time_cli.operations(args("collect-knmi"))


def test_the_stored_archive_is_unchanged_when_the_dispatch_is_refused(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the reservation (claim, gate hold, streak) changed; no other table."""
    seeded(database)
    clocks.sync = SYNC
    before = snapshot(database)
    step_after_reservation(monkeypatch, clocks, "claim_work")
    assert main(database, "process-knmi", "--execute", "--max-requests", "1") == REFUSED
    after = snapshot(database)
    changed = {table for table in after if after[table] != before[table]}
    assert changed <= {"notification_work", "refresh_sources", "collection_state"}
    assert after["observations"] == before["observations"]
    assert after["observation_retrievals"] == before["observation_retrievals"]
