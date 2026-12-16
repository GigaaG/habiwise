"""Transport attempts, received responses and stored results are counted apart.

A dispatched request is counted whatever became of it. An unrecorded response is
narrower: a provider response (of any HTTP status) arrived, and the clock stopped
being trustworthy before its result or failure could be stored. A timeout, a reset
or a refused retry delivers no response, so it is never an unrecorded response.
Retention that the clock refuses at commit ends the command with status 3.
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any
from unittest.mock import Mock

import pytest
from _time_support import EVENTS, T0, Clocks
from test_time_integrity_commands import (
    DAYS_30,
    REFUSED,
    SYNC,
    edr_response,
    main,
    seeded,
)
from test_time_integrity_dispatch import (
    FakeStore,
    acquisition,
    acquisition_arguments,
    counts,
    cycle,
)

from habiwise import knmi_edr, knmi_refresh, time_integrity, wow
from habiwise.event_collection import Claim, TickAcquisition
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.time_integrity import DispatchRefused, Operation


@pytest.fixture
def claim(clocks: Clocks, database: Any) -> Claim:
    seeded(database)
    clocks.sync = SYNC
    archive = ObservationArchive(database)
    with time_integrity.active(clocks.guard()):
        result = archive.claim_work(T0, EVENTS, knmi_refresh.POLICY, oldest=False)
    assert result.claim is not None
    return result.claim


def attempt(wire: str = "knmi-edr") -> None:
    """What every transport does first: decide, then count the attempt."""
    time_integrity.check_dispatch(Operation.ACQUIRE, wire, transport=True)


# --- The documented table, at the loop level ------------------------------------------------


def timeout_then_refused_retry(clocks: Clocks) -> Callable[[Claim], TickAcquisition]:
    def acquire(item: Claim) -> TickAcquisition:
        attempt()  # the first attempt times out: no response ever arrives
        clocks.step(DAYS_30)
        attempt()  # the retry decides again and is refused
        raise AssertionError("unreachable")

    return acquire


def answered_then_refused_retry(clocks: Clocks) -> Callable[[Claim], TickAcquisition]:
    def acquire(item: Claim) -> TickAcquisition:
        attempt()
        time_integrity.note_response()  # an error status is still a response
        clocks.step(DAYS_30)
        attempt()
        raise AssertionError("unreachable")

    return acquire


@pytest.mark.parametrize("expected", [False, True])
def test_a_timeout_followed_by_a_refused_retry_is_one_request_and_no_unrecorded_response(
    clocks: Clocks, claim: Claim, expected: bool
) -> None:
    result = cycle(
        FakeStore(claim),
        clocks,
        timeout_then_refused_retry(clocks),
        claim.group.fingerprint if expected else None,
    )
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 0, 0)
    assert result.stopped is not None and result.stopped.decision == "clock-untrusted"


def test_an_answered_attempt_followed_by_a_refused_retry_leaves_one_unrecorded_response(
    clocks: Clocks, claim: Claim
) -> None:
    result = cycle(FakeStore(claim), clocks, answered_then_refused_retry(clocks))
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 1, 0)


@pytest.mark.parametrize("reason", ["timeout", "network-error"])
def test_a_failure_without_a_response_is_never_an_unrecorded_response(
    clocks: Clocks, claim: Claim, reason: str
) -> None:
    store = FakeStore(claim)

    def failing(item: Claim) -> TickAcquisition:
        attempt()
        raise AcquisitionFailure(reason)

    def refuse(*args: object, **kwargs: object) -> object:
        raise time_integrity.ClockRefused(
            time_integrity.current().assess(),  # type: ignore[union-attr]
            Operation.SETTLE,
            "fail_work",
        )

    store.fail_work = refuse  # type: ignore[method-assign]
    result = cycle(store, clocks, failing)
    assert (result.requests, result.unrecorded) == (1, 0)


def test_an_error_response_whose_failure_could_not_be_stored_is_unrecorded(
    clocks: Clocks, claim: Claim
) -> None:
    store = FakeStore(claim)

    def http_error(item: Claim) -> TickAcquisition:
        attempt()
        time_integrity.note_response()
        raise AcquisitionFailure("http-error")

    def refuse(*args: object, **kwargs: object) -> object:
        raise time_integrity.ClockRefused(
            time_integrity.current().assess(),  # type: ignore[union-attr]
            Operation.SETTLE,
            "fail_work",
        )

    store.fail_work = refuse  # type: ignore[method-assign]
    result = cycle(store, clocks, http_error)
    assert (result.requests, result.unrecorded) == (1, 1)


def test_a_response_whose_storage_was_refused_stays_one_unrecorded_response(
    clocks: Clocks, claim: Claim
) -> None:
    result = cycle(FakeStore(claim), clocks, acquisition)
    assert (result.requests, result.unrecorded, result.undispatched) == (1, 1, 0)


# --- The same scenarios through the command, ordinary and confirmed --------------------------


@pytest.mark.parametrize("confirmed", [False, True])
def test_the_review_reproduction_timeout_then_refused_retry_through_the_command(
    clocks: Clocks,
    database: Any,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
    confirmed: bool,
) -> None:
    seeded(database)
    clocks.sync = SYNC
    arguments = acquisition_arguments(database, confirmed)

    def timed_out_then_retried(*args: object, **kwargs: object) -> object:
        attempt()
        clocks.step(DAYS_30)
        attempt()
        raise AssertionError("unreachable")

    providers["edr"].side_effect = timed_out_then_retried
    capsys.readouterr()
    assert main(database, *arguments) == REFUSED
    out = capsys.readouterr().out
    assert "Provider requests 1" in out
    assert "Unrecorded responses" not in out, "no response ever arrived"
    assert "Reserved but not dispatched" not in out
    state = counts(database)
    assert state["held"] == 1 and state["stored"] == 0


@pytest.mark.parametrize("confirmed", [False, True])
def test_an_answered_attempt_then_a_refused_retry_reports_the_unrecorded_response(
    clocks: Clocks,
    database: Any,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
    confirmed: bool,
) -> None:
    seeded(database)
    clocks.sync = SYNC
    arguments = acquisition_arguments(database, confirmed)

    def answered_then_retried(*args: object, **kwargs: object) -> object:
        attempt()
        time_integrity.note_response()
        clocks.step(DAYS_30)
        attempt()
        raise AssertionError("unreachable")

    providers["edr"].side_effect = answered_then_retried
    capsys.readouterr()
    assert main(database, *arguments) == REFUSED
    out = capsys.readouterr().out
    assert "Provider requests 1" in out and "Unrecorded responses 1" in out


# --- What the real transports count as a response ----------------------------------------------


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> Mock:
    fake = Mock()
    monkeypatch.setattr(knmi_edr._OPENER, "open", fake)
    monkeypatch.setattr(wow._OPENER, "open", fake)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "dummy-edr-key-for-time-tests")
    return fake


def http_error(code: int) -> Exception:
    from urllib.error import HTTPError

    return HTTPError("https://provider.invalid/", code, "status", None, None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("failure", "answered"),
    [
        (TimeoutError("timed out"), 0),
        (OSError("connection reset"), 0),
        (http_error(503), 1),
        (http_error(429), 1),
        (http_error(404), 1),
    ],
    ids=["timeout", "reset", "http-503", "http-429", "http-404"],
)
@pytest.mark.parametrize("transport", ["edr", "wow"])
def test_only_an_arrived_response_is_counted_by_the_transports(
    clocks: Clocks, opener: Mock, failure: Exception, answered: int, transport: str
) -> None:
    opener.side_effect = failure
    clocks.sync = SYNC
    guard = clocks.guard()
    with time_integrity.active(guard), pytest.raises(Exception) as raised:
        if transport == "edr":
            knmi_edr._request("/locations", "application/json")
        else:
            wow._request()
    assert not isinstance(raised.value, DispatchRefused)
    assert guard.transports == 1, "every attempt that passed the check is counted"
    assert guard.responses == answered


# --- Retention that the clock refuses at commit -------------------------------------------------


def step_before_retention(monkeypatch: pytest.MonkeyPatch, clocks: Clocks) -> None:
    """Step the wall clock after retention was permitted, before it commits."""
    original = ObservationArchive.prune_notifications

    def prune(self: ObservationArchive, *args: Any, **kwargs: Any) -> int:
        clocks.step(DAYS_30)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ObservationArchive, "prune_notifications", prune)


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_retention_refused_at_commit_after_a_stored_acquisition_exits_with_status_three(
    clocks: Clocks,
    database: Any,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    confirmed: bool,
) -> None:
    """The independent review's reproduction: the rollback was right, the status 0 was not."""
    seeded(database)
    clocks.sync = SYNC
    arguments = acquisition_arguments(database, confirmed)

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        return edr_response(station_id)

    providers["edr"].side_effect = respond
    step_before_retention(monkeypatch, clocks)
    capsys.readouterr()
    status = main(database, *arguments)
    captured = capsys.readouterr()
    assert status == REFUSED
    assert "Provider requests 1" in captured.out
    assert "Unrecorded responses" not in captured.out, "the response was stored"
    assert "prune refused during the run" in captured.err
    assert "Work committed earlier in this run remains durable" in captured.err
    assert "Nothing was changed" not in captured.err + captured.out
    state = counts(database)
    assert state["stored"] >= 1, "the acquisition that committed is preserved"
    with closing(sqlite3.connect(database)) as db:
        (events,) = db.execute("SELECT COUNT(*) FROM notification_events").fetchone()
    assert events == 1, "retention rolled back and deleted nothing"


def test_the_refused_retention_starts_no_further_cycle_or_request(
    clocks: Clocks,
    database: Any,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seeded(database)
    clocks.sync = SYNC
    providers["edr"].side_effect = lambda station_id, *a, **k: edr_response(station_id)
    step_before_retention(monkeypatch, clocks)
    status = main(database, "process-knmi", "--execute", "--max-requests", "1")
    assert status == REFUSED
    assert providers["edr"].call_count == 1


def test_a_retention_skipped_by_policy_under_an_attested_clock_is_not_an_error(
    clocks: Clocks,
    database: Any,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    seeded(database)  # no synchronization evidence: attested by the operator
    providers["edr"].side_effect = lambda station_id, *a, **k: edr_response(station_id)
    capsys.readouterr()
    status = main(
        database, "process-knmi", "--execute", "--max-requests", "1", trust=True
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "Retention skipped" in out and "Provider requests 1" in out
