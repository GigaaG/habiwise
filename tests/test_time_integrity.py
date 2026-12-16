"""Clock classification, the immutable anchor, the execution-local context and the matrix."""

import contextvars
import ctypes
import sys
import threading
from datetime import UTC, datetime, timedelta

import pytest
from _time_support import T0, Clocks

from habiwise import time_integrity
from habiwise.time_integrity import (
    EARLIEST_PLAUSIBLE,
    FORWARD_LIMIT,
    SYNC_MAXERROR,
    TOLERANCE,
    ClockRefused,
    Evidence,
    FutureScope,
    KernelClock,
    Operation,
    SyncEvidence,
    TimeGuard,
    TimeState,
    behavior_matrix,
    classify,
)

SYNC = SyncEvidence.SYNCHRONIZED
UNSYNC = SyncEvidence.UNSYNCHRONIZED
UNKNOWN = SyncEvidence.UNKNOWN
DAY = timedelta(days=1)


def state(
    sync: SyncEvidence,
    *,
    now: datetime = T0,
    evidence: Evidence = Evidence(),
    attested: bool = False,
    stepped: bool = False,
) -> TimeState:
    return classify(now, sync, evidence, stepped=stepped, attested=attested).state


# --- Classification ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("sync", "attested", "expected"),
    [
        (SYNC, False, TimeState.TRUSTED),
        (SYNC, True, TimeState.TRUSTED),
        (UNKNOWN, False, TimeState.UNVERIFIED),
        (UNKNOWN, True, TimeState.ATTESTED),
        (UNSYNC, False, TimeState.UNVERIFIED),
        (UNSYNC, True, TimeState.UNVERIFIED),  # attestation never beats the OS
    ],
)
def test_evidence_and_attestation_decide_the_state(
    sync: SyncEvidence, attested: bool, expected: TimeState
) -> None:
    assert state(sync, attested=attested) is expected


def test_a_fresh_archive_with_a_clock_far_ahead_is_not_trusted_without_evidence() -> (
    None
):
    far = T0 + 30 * DAY
    assert state(UNKNOWN, now=far) is TimeState.UNVERIFIED
    assert state(UNSYNC, now=far) is TimeState.UNVERIFIED
    assert state(SYNC, now=far) is TimeState.TRUSTED
    assert state(UNKNOWN, now=far, attested=True) is TimeState.ATTESTED


@pytest.mark.parametrize("days", [1, 6, 7, 8, 30])
def test_a_forward_jump_over_recorded_history_needs_positive_evidence(
    days: int,
) -> None:
    recorded = Evidence(high_water=T0)
    now = T0 + days * DAY
    assert state(UNKNOWN, now=now, evidence=recorded) is TimeState.UNVERIFIED
    assert state(UNSYNC, now=now, evidence=recorded) is TimeState.UNVERIFIED
    assert state(SYNC, now=now, evidence=recorded) is TimeState.TRUSTED
    assessment = classify(now, UNKNOWN, recorded)
    assert ("unverified-forward-step" in assessment.reasons) == (
        timedelta(days=days) > FORWARD_LIMIT
    )


@pytest.mark.parametrize("days", [1, 7, 30])
def test_a_large_backward_correction_below_history_is_anomalous_even_when_synchronized(
    days: int,
) -> None:
    history = Evidence(high_water=T0 + days * DAY)
    for sync in (SYNC, UNKNOWN, UNSYNC):
        assessment = classify(T0, sync, history)
        assert assessment.state is TimeState.ANOMALOUS
        assert assessment.reasons == ("behind-recorded-history",)
    assert classify(T0, UNKNOWN, history, attested=True).state is TimeState.ANOMALOUS


def test_small_differences_inside_the_tolerance_are_not_contradictions() -> None:
    assert (
        state(SYNC, evidence=Evidence(high_water=T0 + TOLERANCE)) is TimeState.TRUSTED
    )
    assert (
        state(SYNC, evidence=Evidence(provider_time=T0 + TOLERANCE))
        is TimeState.TRUSTED
    )
    assert (
        state(SYNC, evidence=Evidence(high_water=T0 + TOLERANCE + timedelta(seconds=1)))
        is TimeState.ANOMALOUS
    )


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"now": EARLIEST_PLAUSIBLE - timedelta(seconds=1)}, "implausibly-old"),
        ({"evidence": Evidence(provider_time=T0 + DAY)}, "behind-provider-data"),
        ({"stepped": True}, "clock-stepped"),
    ],
)
def test_contradictions_are_anomalous_and_no_attestation_or_sync_overrides_them(
    kwargs: dict[str, object], reason: str
) -> None:
    for sync in (SYNC, UNKNOWN, UNSYNC):
        for attested in (False, True):
            assessment = classify(
                kwargs.get("now", T0),  # type: ignore[arg-type]
                sync,
                kwargs.get("evidence", Evidence()),  # type: ignore[arg-type]
                stepped=bool(kwargs.get("stepped", False)),
                attested=attested,
            )
            assert assessment.state is TimeState.ANOMALOUS
            assert reason in assessment.reasons


def test_the_floor_is_exclusive_of_the_first_plausible_instant() -> None:
    assert state(SYNC, now=EARLIEST_PLAUSIBLE) is TimeState.TRUSTED


def test_scan_progress_ahead_of_the_clock_is_a_warning_not_an_anomaly() -> None:
    held = FutureScope("s", "A", "ta", T0 + 9 * DAY, False)
    assessment = classify(T0, SYNC, Evidence(future_scopes=(held,)))
    assert assessment.state is TimeState.TRUSTED
    assert "future-progress-warning" in assessment.reasons


# --- The matrix ---------------------------------------------------------------------


def test_the_matrix_is_the_fail_closed_policy() -> None:
    rows = {row.operation: row for row in behavior_matrix()}
    for operation in (Operation.READ, Operation.PREVIEW):
        row = rows[operation]
        assert (row.trusted, row.attested, row.unverified, row.anomalous) == (True,) * 4
    for operation in (Operation.RECEIVE, Operation.ADMIT, Operation.ACQUIRE):
        row = rows[operation]
        assert (row.trusted, row.attested, row.unverified, row.anomalous) == (
            True,
            True,
            False,
            False,
        )
    prune = rows[Operation.PRUNE]
    assert (prune.trusted, prune.attested, prune.unverified, prune.anomalous) == (
        True,
        False,
        False,
        False,
    )


def test_assessments_agree_with_the_matrix() -> None:
    rows = {row.operation: row for row in behavior_matrix()}
    for assessment_state, column in (
        (TimeState.TRUSTED, "trusted"),
        (TimeState.ATTESTED, "attested"),
        (TimeState.UNVERIFIED, "unverified"),
        (TimeState.ANOMALOUS, "anomalous"),
    ):
        assessment = time_integrity.Assessment(assessment_state, UNKNOWN, (), T0)
        for operation, row in rows.items():
            if operation in (Operation.SETTLE,):
                continue
            assert assessment.permits(operation) is getattr(row, column), (
                assessment_state,
                operation,
            )


def test_repair_needs_positive_evidence_and_only_forgives_history_contradictions() -> (
    None
):
    history = Evidence(high_water=T0 + 9 * DAY)
    assert classify(T0, SYNC, history).permits(Operation.REPAIR)
    assert not classify(T0, UNKNOWN, history).permits(Operation.REPAIR)
    assert not classify(T0, UNKNOWN, history, attested=True).permits(Operation.REPAIR)
    assert not classify(T0, SYNC, Evidence(provider_time=T0 + DAY)).permits(
        Operation.REPAIR
    )
    assert not classify(T0, SYNC, Evidence(), stepped=True).permits(Operation.REPAIR)
    assert not classify(T0, UNSYNC, Evidence()).permits(Operation.REPAIR)
    assert not classify(T0, UNKNOWN, Evidence(), attested=True).permits(
        Operation.REPAIR
    )


# --- Messages and the exception -----------------------------------------------------


def test_a_mid_run_refusal_never_claims_that_nothing_changed() -> None:
    assessment = classify(T0, UNKNOWN, Evidence())
    error = ClockRefused(assessment, Operation.ACQUIRE, "claim_work")
    assert "Nothing was changed" not in str(error)
    assert "Nothing was changed" in assessment.startup_refusal(Operation.ACQUIRE)
    assert error.boundary == "claim_work"


def test_a_refusal_is_not_a_value_error_or_an_os_error() -> None:
    """Receipt and I/O handlers catch those and would turn the refusal into another."""
    assert not issubclass(ClockRefused, (ValueError, OSError, AssertionError))


# --- The immutable anchor ------------------------------------------------------------


def test_anchored_time_follows_elapsed_monotonic_time_not_the_wall_clock() -> None:
    clocks = Clocks()
    guard = clocks.guard()
    clocks.run(90)
    assert guard.now() == T0 + timedelta(seconds=90)
    clocks.step(40 * DAY)
    assert guard.now() == T0 + timedelta(seconds=90)


@pytest.mark.parametrize("seconds", [-119, -30, 30, 119])
def test_ordinary_corrections_are_not_steps(seconds: int) -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(timedelta(seconds=seconds))
    assert not guard.stepped
    assert guard.assess().state is TimeState.TRUSTED


@pytest.mark.parametrize(
    "delta", [timedelta(minutes=3), timedelta(days=30), -timedelta(days=2)]
)
def test_a_step_latches_for_the_invocation_whatever_happens_next(
    delta: timedelta,
) -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    assert guard.assess().state is TimeState.TRUSTED
    clocks.step(delta)
    first = guard.assess()
    assert first.state is TimeState.ANOMALOUS and "clock-stepped" in first.reasons
    # The step is undone, the system is synchronized, and an hour passes: still latched.
    clocks.step(-delta)
    clocks.run(3600)
    assert guard.assess() is first
    assert not guard.permits(Operation.ACQUIRE)


def test_the_anchor_is_never_replaced_after_a_step_even_when_the_clock_is_stable_for_hours() -> (
    None
):
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(30 * DAY)
    guard.assess()
    anchored = guard.now()
    for _ in range(6):  # six simulated hours of stable, synchronized time
        clocks.run(3600)
        guard.assess()
    assert guard.now() == anchored + timedelta(hours=6)
    assert guard.now() < T0 + DAY, "stored time never followed the stepped wall clock"
    assert guard.assess().state is TimeState.ANOMALOUS


def test_a_new_invocation_reassesses_from_scratch() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(30 * DAY)
    assert guard.assess().state is TimeState.ANOMALOUS
    fresh = clocks.guard()
    assert fresh.assess().state is TimeState.TRUSTED
    assert fresh.now() == clocks.wall


def test_losing_positive_evidence_during_a_run_is_noticed_at_the_next_decision() -> (
    None
):
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    assert guard.permits(Operation.PRUNE)
    clocks.sync = UNKNOWN
    assert not guard.permits(Operation.PRUNE)
    assert not guard.permits(Operation.ACQUIRE)
    clocks.sync = SYNC  # not an anomaly, so a restored daemon restores trust
    assert guard.permits(Operation.ACQUIRE)


def test_a_clock_trusted_at_startup_is_reassessed_at_every_decision() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    before = len(clocks.probes)
    guard.permits(Operation.ACQUIRE)
    guard.permits(Operation.RECEIVE)
    assert len(clocks.probes) == before + 2


def test_attestation_is_per_guard_and_never_persisted_or_converted_to_evidence() -> (
    None
):
    clocks = Clocks()
    attested = clocks.guard(attested=True)
    assert attested.assess().state is TimeState.ATTESTED
    assert attested.assess().sync is UNKNOWN
    assert clocks.guard().assess().state is TimeState.UNVERIFIED


# --- Authorization and in-flight accounting -------------------------------------------


def test_authorize_raises_for_a_refused_operation_and_names_the_boundary() -> None:
    clocks = Clocks()
    guard = clocks.guard()
    with pytest.raises(ClockRefused) as refused:
        guard.authorize(Operation.RECEIVE, Evidence(), "record_event")
    assert refused.value.boundary == "record_event"
    assert guard.authorize(Operation.PREVIEW, Evidence()).state is TimeState.UNVERIFIED


@pytest.mark.parametrize("attested", [False, True])
def test_in_flight_accounting_after_a_step_needs_a_record_the_invocation_owns(
    attested: bool,
) -> None:
    clocks = Clocks()
    clocks.sync = SYNC if not attested else UNKNOWN
    guard = clocks.guard(attested=attested)
    mine = ("gate", "source", "2026-12-15T15:03:00Z")
    guard.own(mine)
    clocks.step(30 * DAY)
    assert guard.assess().state is TimeState.ANOMALOUS
    # Accounting for the invocation's own reservation still completes.
    assert (
        guard.authorize(Operation.SETTLE, Evidence(), owns=mine).state
        is TimeState.ANOMALOUS
    )
    # Anything else is refused: no ownership, or somebody else's reservation.
    with pytest.raises(ClockRefused):
        guard.authorize(Operation.SETTLE, Evidence())
    with pytest.raises(ClockRefused):
        guard.authorize(
            Operation.SETTLE,
            Evidence(),
            owns=("gate", "source", "2026-12-15T14:00:00Z"),
        )
    with pytest.raises(ClockRefused):
        guard.authorize(Operation.ACQUIRE, Evidence(), owns=mine)


def test_accounting_is_refused_when_the_invocation_never_had_authority_to_start() -> (
    None
):
    clocks = Clocks()
    guard = clocks.guard()  # unverified at start: it can own nothing
    with pytest.raises(ClockRefused):
        guard.authorize(Operation.SETTLE, Evidence())


def test_fresh_evidence_extends_but_never_shrinks_what_the_start_knew() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    calm = clocks.guard(Evidence(high_water=T0 - timedelta(hours=1)))
    # Another process recorded a far-future stamp after startup: noticed.
    assert calm.assess(Evidence(high_water=T0 + 9 * DAY)).state is TimeState.ANOMALOUS
    poisoned = clocks.guard(Evidence(high_water=T0 + 9 * DAY, high_water_from="a.b"))
    # A current read that finds nothing newer cannot erase the startup knowledge.
    assert poisoned.assess(Evidence()).state is TimeState.ANOMALOUS
    merged = Evidence(high_water=T0, high_water_from="x.y").merge(
        Evidence(high_water=T0 + DAY, high_water_from="c.d")
    )
    assert (merged.high_water, merged.high_water_from) == (T0 + DAY, "c.d")
    kept = Evidence(high_water=T0 + DAY, high_water_from="x.y").merge(
        Evidence(high_water=T0, high_water_from="c.d")
    )
    assert (kept.high_water, kept.high_water_from) == (T0 + DAY, "x.y")


# --- The execution-local context --------------------------------------------------------


def test_the_active_guard_supplies_stored_time_and_is_restored() -> None:
    clocks = Clocks()
    outer, inner = clocks.guard(), clocks.guard()
    assert time_integrity.current() is None
    with time_integrity.active(outer):
        clocks.run(5)
        assert time_integrity.now() == T0 + timedelta(seconds=5)
        with time_integrity.active(inner):
            assert time_integrity.current() is inner
        assert time_integrity.current() is outer
    assert time_integrity.current() is None


def test_the_guard_is_restored_when_the_command_raises() -> None:
    guard = Clocks().guard()
    with pytest.raises(RuntimeError), time_integrity.active(guard):
        raise RuntimeError
    assert time_integrity.current() is None


def test_a_thread_does_not_inherit_the_guard_of_the_thread_that_started_it() -> None:
    seen: list[object] = []
    with time_integrity.active(Clocks().guard()):
        worker = threading.Thread(target=lambda: seen.append(time_integrity.current()))
        worker.start()
        worker.join()
    assert seen == [None]


def test_concurrent_commands_in_threads_each_keep_their_own_guard() -> None:
    barrier = threading.Barrier(4)
    results: dict[int, tuple[bool, datetime]] = {}

    def command(index: int) -> None:
        clocks = Clocks(wall=T0 + index * DAY)
        clocks.sync = SYNC if index % 2 == 0 else UNKNOWN
        guard = clocks.guard()
        with time_integrity.active(guard):
            barrier.wait(timeout=5)  # every thread is inside its own command now
            assert time_integrity.current() is guard
            results[index] = (
                time_integrity.permits(Operation.ACQUIRE),
                time_integrity.now(),
            )
            barrier.wait(timeout=5)
        assert time_integrity.current() is None

    threads = [threading.Thread(target=command, args=(index,)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert results == {index: (index % 2 == 0, T0 + index * DAY) for index in range(4)}


def test_propagation_to_a_worker_is_explicit() -> None:
    clocks = Clocks()
    clocks.sync = UNKNOWN
    guard = clocks.guard()
    captured: list[tuple[bool, datetime]] = []
    with time_integrity.active(guard):
        context = contextvars.copy_context()
        stamp = time_integrity.bound_now()
    explicit = threading.Thread(
        target=context.run,
        args=(
            lambda: captured.append(
                (time_integrity.permits(Operation.ACQUIRE), stamp())
            ),
        ),
    )
    explicit.start()
    explicit.join()
    assert captured == [(False, T0)]


# --- Operating-system evidence ------------------------------------------------------------


def clock(state: int = 0, status: int = 0, maxerror_us: int = 1000) -> KernelClock:
    return KernelClock(state, status, maxerror_us)


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        (clock(), SYNC),
        (clock(maxerror_us=int(SYNC_MAXERROR.total_seconds() * 1e6)), SYNC),
        (clock(maxerror_us=int(SYNC_MAXERROR.total_seconds() * 1e6) + 1), UNKNOWN),
        (clock(maxerror_us=-1), UNKNOWN),
        (clock(status=0x0040), UNSYNC),
        (clock(state=5), UNSYNC),
        (clock(state=-1), UNKNOWN),
        (clock(state=9), UNKNOWN),
        (None, UNKNOWN),
    ],
)
def test_kernel_clock_state_maps_to_evidence(
    reading: KernelClock | None, expected: SyncEvidence
) -> None:
    assert time_integrity.kernel_synchronization(lambda: reading) is expected


@pytest.mark.parametrize(
    "error", [OSError("denied"), AttributeError("no adjtimex"), ValueError("bad")]
)
def test_an_unreadable_kernel_clock_is_unknown_never_synchronized(
    error: Exception,
) -> None:
    def broken() -> KernelClock:
        raise error

    assert time_integrity.kernel_synchronization(broken) is UNKNOWN


def test_a_marker_file_is_not_evidence(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the kernel's own current state counts; no file is consulted."""
    opened: list[object] = []
    real_open = open

    def watch(*args: object, **kwargs: object) -> object:
        opened.append(args[0])
        return real_open(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("builtins.open", watch)
    time_integrity.kernel_synchronization(lambda: None)
    assert opened == []


def test_the_real_probe_reports_unknown_off_linux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert time_integrity.kernel_synchronization() is UNKNOWN


def test_the_real_probe_reports_unknown_on_a_32_bit_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("ctypes.sizeof", lambda kind: 4)
    assert time_integrity.kernel_synchronization() is UNKNOWN


def test_without_a_guard_stored_time_is_the_wall_clock_in_utc() -> None:
    assert time_integrity.current() is None
    assert time_integrity.permits(Operation.PRUNE)  # library use is not protected
    assert abs(time_integrity.now() - datetime.now(UTC)) < timedelta(seconds=5)


def test_the_guard_constructor_takes_the_anchor_once() -> None:
    clocks = Clocks()
    calls: list[int] = []

    def wall() -> datetime:
        calls.append(1)
        return clocks.wall

    guard = TimeGuard(wall=wall, monotonic=lambda: clocks.mono)
    after_start = len(calls)
    guard.now()
    guard.now()
    assert len(calls) == after_start, "reading anchored time never reads the wall again"


def test_the_timex_layout_matches_the_64_bit_linux_abi() -> None:
    """`struct timex` on x86-64 and AArch64 Linux: 208 bytes, 8-byte alignment.

    Platform independent: it checks the declared layout only. The offsets are those
    of the kernel's `struct timex` for LP64 targets and of a read-only x86-64 Linux
    check (size 208, alignment 8, maxerror 24, status 40, time 72, tai 160). This is
    not evidence from an ARM64 or Raspberry Pi host; that stays under issue #50.
    """
    timex = time_integrity._Timex
    assert ctypes.sizeof(timex) == 208
    assert ctypes.alignment(timex) == 8
    offsets = {name: getattr(timex, name).offset for name, *_ in timex._fields_}
    assert offsets["modes"] == 0
    assert offsets["offset"] == 8
    assert offsets["maxerror"] == 24
    assert offsets["status"] == 40
    assert offsets["time_sec"] == 72
    assert offsets["tick"] == 88
    assert offsets["shift"] == 112
    assert offsets["tai"] == 160
    assert offsets["padding"] == 164


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="adjtimex exists on Linux only"
)
def test_the_kernel_clock_can_be_read_without_changing_it() -> None:
    """A real read-only (modes = 0) adjtimex call: no privilege, no adjustment."""
    first = time_integrity._read_kernel_clock()
    if first is None:
        pytest.skip("this kernel or sandbox does not answer a read-only adjtimex")
    second = time_integrity._read_kernel_clock()
    assert second is not None
    assert 0 <= first.state <= 5 and first.status >= 0 and first.maxerror_us >= 0
    # Reading changes nothing: the status flags are identical across two reads.
    assert first.status == second.status
    assert time_integrity.kernel_synchronization() in set(SyncEvidence)
