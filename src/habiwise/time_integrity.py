"""Clock trust for operations that stamp durable state with the current time.

Habiwise records when it received an event, when a response became available and
how far it has scanned. Those stamps drive coalescing, claim leases, provider
holds, retention and as-of queries, so a wrong wall clock can corrupt more than
one request. This module keeps the decision small and pure:

* One `TimeGuard` per command anchors the wall clock once and advances it with
  the monotonic clock. A step of the wall clock during the run cannot reach a
  stored timestamp, and the step is reported so no new time-dependent phase
  starts.
* Evidence read from the archive and from the operating system classifies the
  clock as trusted, unverified or anomalous before the first durable write.
* A fixed matrix says which operations each class permits.

It cannot prove that a clock is right. A forward step between two runs on a host
without synchronization evidence looks like a long idle period, which is why a
step beyond the recovery horizon needs positive evidence or an explicit operator
override. Nothing here sets the system clock, contacts a time service or runs a
subprocess. See docs/time-integrity.md.
"""

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from time import monotonic as _monotonic

# No genuine reading can precede the first development of this software. A host
# that boots without a real-time clock reports a date far before this one.
EARLIEST_PLAUSIBLE = datetime(2026, 12, 1, tzinfo=UTC)
# Ordinary corrections and the latency between two reads stay within this.
TOLERANCE = timedelta(minutes=2)
# A silent period longer than the automatic recovery horizon cannot be told
# apart from a forward step without synchronization evidence.
FORWARD_LIMIT = timedelta(days=7)
# After a step, the clock must have stayed consistent this long before it is
# adopted again, and only with positive synchronization evidence.
STABLE_AFTER = timedelta(minutes=5)
PROBE_INTERVAL = 60.0  # seconds between synchronization probes while unverified


class TimeState(StrEnum):
    TRUSTED = "trusted"
    UNVERIFIED = "unverified"
    ANOMALOUS = "anomalous"


class SyncEvidence(StrEnum):
    SYNCHRONIZED = "synchronized"
    UNSYNCHRONIZED = "unsynchronized"
    UNKNOWN = "unknown"


class Operation(StrEnum):
    READ = "read"  # status, queries and archive inspection
    PREVIEW = "preview"  # planning that is rolled back
    RECEIVE = "receive"  # live reception and durable receipts
    ADMIT = "admit"  # recovery admission and scan cursors
    ACQUIRE = "acquire"  # provider requests and stored availability stamps
    PRUNE = "prune"  # retention that deletes history


_ALWAYS = frozenset({Operation.READ, Operation.PREVIEW})
_PERMITTED = {
    # Without positive evidence of an unsynchronized clock behavior is unchanged.
    (TimeState.TRUSTED, SyncEvidence.SYNCHRONIZED): frozenset(Operation),
    (TimeState.UNVERIFIED, SyncEvidence.UNKNOWN): frozenset(Operation),
    # Observations would carry availability stamps nobody can vouch for, and
    # retention would delete history by an unverified date.
    (TimeState.UNVERIFIED, SyncEvidence.UNSYNCHRONIZED): _ALWAYS
    | {Operation.RECEIVE, Operation.ADMIT},
}
# Reasons an operator who knows the clock is right may override for one run.
_OVERRIDABLE = frozenset(
    {
        "behind-recorded-history",
        "future-progress-recorded",
        "unverified-forward-step",
    }
)

REASONS = {
    "implausibly-old": "the clock is earlier than this software can have existed",
    "behind-provider-data": "the clock is earlier than data the provider published",
    "behind-recorded-history": "the clock is earlier than times already in the archive",
    "future-progress-recorded": "the archive scanned further than the clock allows",
    "unverified-forward-step": "the clock moved forward beyond the recovery horizon "
    "since the archive was last written, with no synchronization evidence",
    "clock-stepped": "the system clock moved during this run",
    "no-synchronization-evidence": "this platform offers no synchronization evidence",
    "os-reports-unsynchronized": "the operating system reports an unsynchronized clock",
    "operator-override": "an operator accepted the clock for this run",
    "future-progress-warning": "the archive holds scan progress ahead of the clock",
}


@dataclass(frozen=True, slots=True)
class Evidence:
    """Facts read from the archive, independent of any clock reading."""

    high_water: datetime | None = None  # latest time the application recorded
    provider_time: datetime | None = None  # latest observation time a provider named
    future_progress: bool = False  # scan cursors ahead of the clock

    def with_future(self, future: bool) -> "Evidence":
        return Evidence(self.high_water, self.provider_time, future)


@dataclass(frozen=True, slots=True)
class Assessment:
    state: TimeState
    sync: SyncEvidence
    reasons: tuple[str, ...]
    now: datetime

    def permits(self, operation: Operation) -> bool:
        if operation in _ALWAYS:
            return True
        return operation in _PERMITTED.get((self.state, self.sync), frozenset())

    def summary(self) -> str:
        reasons = "; ".join(REASONS[reason] for reason in self.reasons)
        return f"{self.state.value}" + (f" ({reasons})" if reasons else "")

    def refusal(self, operation: Operation) -> str:
        return (
            f"Time integrity: {operation.value} refused. Clock {self.summary()}. "
            "Nothing was changed. See docs/time-integrity.md."
        )


def _utc_wall() -> datetime:
    return datetime.now(UTC)


class TimeGuard:
    """Anchor wall time once, advance it monotonically and classify its trust."""

    def __init__(
        self,
        *,
        wall: Callable[[], datetime] = _utc_wall,
        monotonic: Callable[[], float] = _monotonic,
        probe: Callable[[], SyncEvidence] = lambda: SyncEvidence.UNKNOWN,
        evidence: Evidence = Evidence(),
        override: bool = False,
    ) -> None:
        self._wall, self._monotonic, self._probe = wall, monotonic, probe
        self._evidence, self._override = evidence, override
        self._stepped_at: float | None = None
        self._consistent_since: float | None = None
        self._last = (wall(), monotonic())
        self._probed_at = float("-inf")
        self._sync = SyncEvidence.UNKNOWN
        self._anchor(wall())
        self._assessment = self._classify()

    def _anchor(self, wall: datetime) -> None:
        self._anchor_wall, self._anchor_mono = wall, self._monotonic()

    def now(self) -> datetime:
        """Anchored time: wall at the first reading plus monotonic elapsed time."""
        elapsed = self._monotonic() - self._anchor_mono
        return self._anchor_wall + timedelta(seconds=elapsed)

    def _drift(self) -> timedelta:
        return self._wall() - self.now()

    @property
    def stepped(self) -> bool:
        """Whether the wall clock moved apart from monotonic time during this run."""
        self._observe()
        return self._stepped_at is not None

    def _observe(self) -> None:
        """Latch a step; adopt the wall again after stable, synchronized time.

        A step is a wall-clock change that monotonic time does not explain, judged
        against the anchor before a step and against the previous observation
        after one, so a clock that has settled again can be recognized.
        """
        now, wall = self._monotonic(), self._wall()
        previous_wall, previous_mono = self._last
        self._last = (wall, now)
        if self._stepped_at is None:
            if abs(wall - self.now()) > TOLERANCE:
                self._stepped_at = self._consistent_since = now
                self._assessment = self._classify()
            return
        moved = (wall - previous_wall) - timedelta(seconds=now - previous_mono)
        if abs(moved) > TOLERANCE:
            self._consistent_since = now  # another step restarts the window
            return
        since = self._consistent_since if self._consistent_since is not None else now
        stable = now - since >= STABLE_AFTER.total_seconds()
        if stable and self._probe_now(force=True) is SyncEvidence.SYNCHRONIZED:
            self._revalidate()

    def _probe_now(self, *, force: bool = False) -> SyncEvidence:
        now = self._monotonic()
        if force or now - self._probed_at >= PROBE_INTERVAL:
            self._sync, self._probed_at = self._probe(), now
        return self._sync

    def _revalidate(self) -> None:
        """Adopt the wall clock again once synchronization is positively evidenced."""
        self._stepped_at = self._consistent_since = None
        self._anchor(self._wall())
        self._last = (self._anchor_wall, self._anchor_mono)
        self._assessment = self._classify()

    @property
    def assessment(self) -> Assessment:
        self._observe()
        if (
            self._stepped_at is None
            and self._assessment.state is not TimeState.TRUSTED
            and self._probe_now() is SyncEvidence.SYNCHRONIZED
        ):
            # Delayed synchronization: the clock has been brought right since the
            # command started. Earlier stamps of this run stay as they were.
            self._revalidate()
        return self._assessment

    def _classify(self) -> Assessment:
        wall = self._anchor_wall
        sync = self._probe_now(force=True)
        evidence = self._evidence
        reasons: list[str] = []
        if self._stepped_at is not None:
            reasons.append("clock-stepped")
        if wall < EARLIEST_PLAUSIBLE:
            reasons.append("implausibly-old")
        provider = evidence.provider_time
        if provider is not None and wall < provider - TOLERANCE:
            reasons.append("behind-provider-data")
        if sync is SyncEvidence.SYNCHRONIZED:
            if evidence.future_progress:
                reasons.append("future-progress-warning")
        else:
            high_water = evidence.high_water
            if high_water is not None and wall < high_water - TOLERANCE:
                reasons.append("behind-recorded-history")
            if evidence.future_progress:
                reasons.append("future-progress-recorded")
            if high_water is not None and wall - high_water > FORWARD_LIMIT:
                reasons.append("unverified-forward-step")
        blocking = [reason for reason in reasons if reason != "future-progress-warning"]
        if blocking and self._override and set(blocking) <= _OVERRIDABLE:
            return Assessment(
                TimeState.UNVERIFIED, sync, (*reasons, "operator-override"), wall
            )
        if blocking:
            return Assessment(TimeState.ANOMALOUS, sync, tuple(reasons), wall)
        if sync is SyncEvidence.SYNCHRONIZED:
            return Assessment(TimeState.TRUSTED, sync, tuple(reasons), wall)
        reasons.append(
            "os-reports-unsynchronized"
            if sync is SyncEvidence.UNSYNCHRONIZED
            else "no-synchronization-evidence"
        )
        return Assessment(TimeState.UNVERIFIED, sync, tuple(reasons), wall)

    def permits(self, operation: Operation) -> bool:
        """Whether a new time-dependent phase may start now."""
        if operation in _ALWAYS:
            return True
        return not self.stepped and self.assessment.permits(operation)


@dataclass(slots=True)
class _Active:
    guard: TimeGuard | None = None


_active = _Active()


def now() -> datetime:
    """The current UTC time for durable stamps: anchored while a guard is active."""
    guard = _active.guard
    return guard.now() if guard is not None else _utc_wall()


def permits(operation: Operation) -> bool:
    """Whether a new phase may start. Always true when no guard is active."""
    guard = _active.guard
    return guard is None or guard.permits(operation)


@contextmanager
def active(guard: TimeGuard) -> Iterator[TimeGuard]:
    """Route `now()` through one guard for the duration of a command."""
    previous, _active.guard = _active.guard, guard
    try:
        yield guard
    finally:
        _active.guard = previous


SYSTEMD_TIMESYNC = Path("/run/systemd/timesync")


def os_synchronization(
    root: Path = SYSTEMD_TIMESYNC, *, platform: str | None = None
) -> SyncEvidence:
    """Read systemd-timesyncd's marker without running a program.

    The daemon creates `synchronized` in its runtime directory after a
    successful exchange. Other time services and other platforms leave no marker
    this module can read, so the answer is then `unknown`, never a guess.
    """
    if (platform or os.name) != "posix":
        return SyncEvidence.UNKNOWN
    try:
        if (root / "synchronized").exists():
            return SyncEvidence.SYNCHRONIZED
        if root.is_dir():
            return SyncEvidence.UNSYNCHRONIZED
    except OSError:
        pass
    return SyncEvidence.UNKNOWN


@dataclass(frozen=True, slots=True)
class MatrixRow:
    operation: Operation
    trusted: bool
    unverified: bool
    unsynchronized: bool
    anomalous: bool


def behavior_matrix() -> tuple[MatrixRow, ...]:
    """The documented matrix, generated from the policy that enforces it."""

    def allowed(state: TimeState, sync: SyncEvidence, operation: Operation) -> bool:
        return Assessment(state, sync, (), EARLIEST_PLAUSIBLE).permits(operation)

    return tuple(
        MatrixRow(
            operation,
            allowed(TimeState.TRUSTED, SyncEvidence.SYNCHRONIZED, operation),
            allowed(TimeState.UNVERIFIED, SyncEvidence.UNKNOWN, operation),
            allowed(TimeState.UNVERIFIED, SyncEvidence.UNSYNCHRONIZED, operation),
            allowed(TimeState.ANOMALOUS, SyncEvidence.UNKNOWN, operation),
        )
        for operation in Operation
    )


__all__ = [
    "EARLIEST_PLAUSIBLE",
    "FORWARD_LIMIT",
    "REASONS",
    "STABLE_AFTER",
    "TOLERANCE",
    "Assessment",
    "Evidence",
    "MatrixRow",
    "Operation",
    "SyncEvidence",
    "TimeGuard",
    "TimeState",
    "active",
    "behavior_matrix",
    "now",
    "os_synchronization",
    "permits",
]
