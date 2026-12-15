"""Clock trust: anchoring, evidence rules, the behavior matrix and recovery."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import time_integrity
from habiwise.time_integrity import (
    EARLIEST_PLAUSIBLE,
    FORWARD_LIMIT,
    PROBE_INTERVAL,
    STABLE_AFTER,
    TOLERANCE,
    Evidence,
    Operation,
    SyncEvidence,
    TimeGuard,
    TimeState,
    behavior_matrix,
)

START = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
UNKNOWN = SyncEvidence.UNKNOWN
SYNC = SyncEvidence.SYNCHRONIZED
UNSYNC = SyncEvidence.UNSYNCHRONIZED
ALL = list(Operation)
WRITES = [Operation.RECEIVE, Operation.ADMIT, Operation.ACQUIRE, Operation.PRUNE]


class Clocks:
    """A wall clock and a monotonic clock that tests move independently."""

    def __init__(self, wall: datetime = START) -> None:
        self.wall, self.mono = wall, 1000.0
        self.sync = UNKNOWN
        self.probes = 0

    def read_wall(self) -> datetime:
        return self.wall

    def read_mono(self) -> float:
        return self.mono

    def probe(self) -> SyncEvidence:
        self.probes += 1
        return self.sync

    def run(self, seconds: float) -> None:
        """Real time passes on both clocks."""
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)

    def step(self, delta: timedelta) -> None:
        """Only the wall clock moves: a step, a jump or a correction."""
        self.wall += delta

    def guard(
        self, evidence: Evidence = Evidence(), *, override: bool = False
    ) -> TimeGuard:
        return TimeGuard(
            wall=self.read_wall,
            monotonic=self.read_mono,
            probe=self.probe,
            evidence=evidence,
            override=override,
        )


def test_anchored_time_follows_elapsed_monotonic_time() -> None:
    clocks = Clocks()
    guard = clocks.guard()
    clocks.run(90)
    assert guard.now() == START + timedelta(seconds=90)
    assert not guard.stepped


@pytest.mark.parametrize("seconds", [-90, 45, 90])
def test_ordinary_small_corrections_are_not_steps(seconds: int) -> None:
    clocks = Clocks()
    guard = clocks.guard()
    clocks.run(300)
    clocks.step(timedelta(seconds=seconds))
    assert not guard.stepped
    assert guard.permits(Operation.ACQUIRE)


@pytest.mark.parametrize(
    "jump",
    [
        timedelta(days=30),
        timedelta(hours=2),
        timedelta(minutes=-10),
        timedelta(days=-400),
    ],
    ids=["forward 30 days", "forward 2 hours", "back 10 minutes", "back 400 days"],
)
def test_a_step_during_the_run_never_reaches_stored_time_and_stops_new_phases(
    jump: timedelta,
) -> None:
    clocks = Clocks()
    guard = clocks.guard()
    clocks.run(60)
    clocks.step(jump)
    clocks.run(60)
    assert guard.now() == START + timedelta(seconds=120)
    assert guard.stepped
    assert guard.assessment.state is TimeState.ANOMALOUS
    assert "clock-stepped" in guard.assessment.reasons
    for operation in WRITES:
        assert not guard.permits(operation)
    assert guard.permits(Operation.READ) and guard.permits(Operation.PREVIEW)


def test_startup_with_an_implausibly_old_date_is_anomalous_even_when_overridden() -> (
    None
):
    clocks = Clocks(datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=40))
    assessment = clocks.guard(override=True).assessment
    assert assessment.state is TimeState.ANOMALOUS
    assert assessment.reasons == ("implausibly-old",)
    assert not assessment.permits(Operation.RECEIVE)


def test_the_floor_is_exclusive_of_the_first_plausible_instant() -> None:
    assert Clocks(EARLIEST_PLAUSIBLE).guard().assessment.state is TimeState.UNVERIFIED


def test_a_plausible_clock_without_evidence_behaves_as_before() -> None:
    assessment = Clocks().guard().assessment
    assert assessment.state is TimeState.UNVERIFIED
    assert assessment.reasons == ("no-synchronization-evidence",)
    assert all(assessment.permits(operation) for operation in ALL)


def test_an_unsynchronized_report_pauses_acquisition_and_retention_only() -> None:
    clocks = Clocks()
    clocks.sync = UNSYNC
    assessment = clocks.guard().assessment
    assert assessment.reasons == ("os-reports-unsynchronized",)
    allowed = {operation for operation in ALL if assessment.permits(operation)}
    assert allowed == {
        Operation.READ,
        Operation.PREVIEW,
        Operation.RECEIVE,
        Operation.ADMIT,
    }


def test_synchronization_evidence_makes_the_clock_trusted() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    assessment = clocks.guard().assessment
    assert assessment.state is TimeState.TRUSTED and assessment.reasons == ()
    assert all(assessment.permits(operation) for operation in ALL)


def test_delayed_synchronization_upgrades_the_clock_within_the_probe_interval() -> None:
    clocks = Clocks()
    clocks.sync = UNSYNC
    guard = clocks.guard()
    assert not guard.permits(Operation.ACQUIRE)
    clocks.sync = SYNC
    clocks.run(PROBE_INTERVAL / 2)
    assert not guard.permits(Operation.ACQUIRE), "probed again too soon"
    clocks.run(PROBE_INTERVAL)
    assert guard.permits(Operation.ACQUIRE)
    assert guard.assessment.state is TimeState.TRUSTED


def test_probing_is_rate_limited_while_unverified_and_stops_when_trusted() -> None:
    clocks = Clocks()
    guard = clocks.guard()
    for _ in range(200):
        guard.assessment
        clocks.run(PROBE_INTERVAL / 100)
    assert clocks.probes <= 1 + 200 * PROBE_INTERVAL / 100 / PROBE_INTERVAL + 1
    clocks.sync = SYNC
    clocks.run(PROBE_INTERVAL)
    guard.assessment
    seen = clocks.probes
    for _ in range(50):
        guard.assessment
        clocks.run(1)
    assert clocks.probes == seen


H = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("evidence", "reason", "wall"),
    [
        (
            Evidence(high_water=START + timedelta(hours=1)),
            "behind-recorded-history",
            START,
        ),
        (
            Evidence(provider_time=START + timedelta(hours=1)),
            "behind-provider-data",
            START,
        ),
        (Evidence(future_progress=True), "future-progress-recorded", START),
        (
            Evidence(high_water=START - FORWARD_LIMIT - timedelta(minutes=1)),
            "unverified-forward-step",
            START,
        ),
    ],
    ids=["behind history", "behind provider", "future progress", "forward step"],
)
def test_contradicting_evidence_without_synchronization_is_anomalous(
    evidence: Evidence, reason: str, wall: datetime
) -> None:
    assessment = Clocks(wall).guard(evidence).assessment
    assert assessment.state is TimeState.ANOMALOUS and reason in assessment.reasons
    assert not any(assessment.permits(operation) for operation in WRITES)
    assert assessment.permits(Operation.READ) and assessment.permits(Operation.PREVIEW)


def test_evidence_inside_the_tolerances_is_not_a_contradiction() -> None:
    evidence = Evidence(
        high_water=START + TOLERANCE,
        provider_time=START + TOLERANCE,
    )
    assert Clocks().guard(evidence).assessment.state is TimeState.UNVERIFIED
    quiet = Evidence(high_water=START - FORWARD_LIMIT)
    assert Clocks().guard(quiet).assessment.state is TimeState.UNVERIFIED


def test_an_extended_offline_period_is_trusted_only_with_positive_evidence() -> None:
    evidence = Evidence(high_water=START - timedelta(days=30))
    clocks = Clocks()
    assert clocks.guard(evidence).assessment.state is TimeState.ANOMALOUS
    clocks.sync = SYNC
    assert clocks.guard(evidence).assessment.state is TimeState.TRUSTED


def test_positive_evidence_keeps_a_warning_when_the_archive_is_ahead() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    evidence = Evidence(high_water=START + timedelta(days=30), future_progress=True)
    assessment = clocks.guard(evidence).assessment
    assert assessment.state is TimeState.TRUSTED
    assert assessment.reasons == ("future-progress-warning",)


def test_provider_data_ahead_of_the_clock_outweighs_synchronization_evidence() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    evidence = Evidence(provider_time=START + timedelta(hours=3))
    assert clocks.guard(evidence).assessment.state is TimeState.ANOMALOUS


@pytest.mark.parametrize(
    "evidence",
    [
        Evidence(high_water=START + timedelta(days=1)),
        Evidence(future_progress=True),
        Evidence(high_water=START - timedelta(days=9)),
    ],
)
def test_an_operator_override_accepts_history_based_anomalies_for_one_run(
    evidence: Evidence,
) -> None:
    assessment = Clocks().guard(evidence, override=True).assessment
    assert assessment.state is TimeState.UNVERIFIED
    assert "operator-override" in assessment.reasons
    assert assessment.permits(Operation.ADMIT)


def test_an_override_cannot_accept_a_clock_that_stepped_during_the_run() -> None:
    clocks = Clocks()
    guard = clocks.guard(override=True)
    clocks.step(timedelta(days=3))
    assert not guard.permits(Operation.ADMIT)


def test_a_stepped_clock_is_adopted_again_only_after_stable_synchronized_time() -> None:
    clocks = Clocks()
    guard = clocks.guard()
    clocks.step(timedelta(days=30))
    assert guard.stepped
    stepped_wall = clocks.wall
    # Stable time alone is no evidence: the anchor stays and the run stays stopped.
    clocks.run(STABLE_AFTER.total_seconds() * 2)
    assert guard.stepped and not guard.permits(Operation.ACQUIRE)
    clocks.sync = SYNC
    # Stable for longer than the window, and now positively synchronized.
    assert guard.permits(Operation.ACQUIRE) and not guard.stepped
    assert guard.assessment.state is TimeState.TRUSTED
    assert guard.now() >= stepped_wall


def test_a_second_step_restarts_the_stability_window() -> None:
    clocks = Clocks()
    clocks.sync = SYNC
    guard = clocks.guard()
    clocks.step(timedelta(hours=5))
    assert guard.stepped
    clocks.run(STABLE_AFTER.total_seconds() - 10)
    clocks.step(timedelta(hours=1))
    assert guard.stepped
    clocks.run(STABLE_AFTER.total_seconds() - 10)
    assert guard.stepped, "the second step restarted the window"
    clocks.run(60)
    assert not guard.stepped


def test_the_documented_matrix_is_the_enforced_policy() -> None:
    expected = {
        # operation: trusted, unverified, unsynchronized, anomalous
        Operation.READ: (True, True, True, True),
        Operation.PREVIEW: (True, True, True, True),
        Operation.RECEIVE: (True, True, True, False),
        Operation.ADMIT: (True, True, True, False),
        Operation.ACQUIRE: (True, True, False, False),
        Operation.PRUNE: (True, True, False, False),
    }
    rows = {
        row.operation: (row.trusted, row.unverified, row.unsynchronized, row.anomalous)
        for row in behavior_matrix()
    }
    assert rows == expected


def test_the_active_guard_supplies_stored_time_and_is_restored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert time_integrity.permits(Operation.ACQUIRE)
    clocks = Clocks()
    guard = clocks.guard()
    clocks.run(30)
    with time_integrity.active(guard):
        clocks.step(timedelta(days=9))
        assert time_integrity.now() == START + timedelta(seconds=30)
        assert not time_integrity.permits(Operation.ACQUIRE)
        with time_integrity.active(Clocks(START + timedelta(days=1)).guard()):
            assert time_integrity.now() == START + timedelta(days=1)
        assert time_integrity.now() == START + timedelta(seconds=30)
    monkeypatch.setattr(time_integrity, "_utc_wall", lambda: START)
    assert time_integrity.now() == START


@pytest.mark.parametrize(
    ("marker", "directory", "platform", "expected"),
    [
        (True, True, "posix", SYNC),
        (False, True, "posix", UNSYNC),
        (False, False, "posix", UNKNOWN),
        (True, True, "nt", UNKNOWN),
    ],
)
def test_systemd_timesyncd_marker_is_read_without_running_a_program(
    tmp_path: Path, marker: bool, directory: bool, platform: str, expected: SyncEvidence
) -> None:
    root = tmp_path / "timesync"
    if directory:
        root.mkdir()
    if marker:
        (root / "synchronized").touch()
    assert time_integrity.os_synchronization(root, platform=platform) is expected
