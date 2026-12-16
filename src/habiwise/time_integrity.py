"""Clock trust for operations that stamp durable state with the current time.

Habiwise records when it received an event, when a response became available and
how far it has scanned. Those stamps drive coalescing, claim leases, provider
holds, retention and as-of queries, so a wrong wall clock can corrupt more than
one request. This module keeps the decision small, pure and fail closed:

* One `TimeGuard` per command anchors the wall clock once and advances it with
  the monotonic clock. The anchor is immutable. A step of the wall clock during
  the run is latched for the rest of the invocation; the command starts nothing
  new and a fresh invocation must obtain a fresh assessment.
* Evidence classifies the clock as trusted, unverified, operator-attested or
  anomalous. Trust needs positive, current synchronization evidence. Missing or
  inconclusive evidence is `unknown`, never a guess.
* A fixed matrix says which operations each class permits. Only a trusted clock
  may prune. An operator who has checked the clock independently may attest to
  it for one invocation, which permits reception, admission and acquisition.
* The archive asks the active guard to authorize each durable transaction with
  evidence read inside that transaction, so a startup assessment never
  authorizes a later mutation by itself. A transaction that needs a trusted or
  attested clock is checked again immediately before it commits and rolls back
  when trust was lost in between.
* A committed reservation does not authorize a later request. Every provider
  dispatch asks the guard again, as late as practical before transport work
  starts (`check_dispatch`), and a refusal there (`DispatchRefused`) happens
  strictly before any transport work. The check and the network are not atomic:
  the clock can still step between the last check and the packet leaving.
* Accounting for work this invocation itself reserved (`Operation.SETTLE`) stays
  possible after trust is lost, but only for the reservations, claims and holds
  this invocation recorded (`own`), never for another invocation's.

Nothing here sets the system clock, contacts a time service or runs a program.
The guard is held in a `ContextVar`, so each thread and nested command has its
own. Code that runs without a guard (library use) is not protected; see
docs/time-integrity.md for the entry points that enforce trust.
"""

import ctypes
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from time import monotonic as _monotonic

# No genuine reading can precede the first development of this software. A host
# that boots without a real-time clock reports a date far before this one.
EARLIEST_PLAUSIBLE = datetime(2026, 12, 1, tzinfo=UTC)
# Ordinary corrections and the latency between two reads stay within this.
TOLERANCE = timedelta(minutes=2)
# A silent period longer than the automatic recovery horizon cannot be told
# apart from a forward step without synchronization evidence.
FORWARD_LIMIT = timedelta(days=7)
# The kernel's own bound on its clock error. Larger means the daemon that
# maintained it has stopped refreshing it, which is inconclusive, not positive.
SYNC_MAXERROR = timedelta(seconds=5)


class TimeState(StrEnum):
    TRUSTED = "trusted"
    UNVERIFIED = "unverified"
    ATTESTED = "attested"
    ANOMALOUS = "anomalous"


class SyncEvidence(StrEnum):
    SYNCHRONIZED = "synchronized"
    UNSYNCHRONIZED = "unsynchronized"
    UNKNOWN = "unknown"


class Operation(StrEnum):
    READ = "read"  # status, historical inspection and queries
    PREVIEW = "preview"  # planning that is rolled back
    RECEIVE = "receive"  # durable provider event reception
    ADMIT = "admit"  # recovery admission and durable coverage advancement
    ACQUIRE = "acquire"  # provider requests and new availability stamps
    PRUNE = "prune"  # retention that deletes history
    # Accounting for a provider request or reception that this invocation was
    # authorized to make: failure streaks, holds, gate release. It stores no
    # observation and creates no availability stamp. With a trusted or attested
    # clock it is ordinary; after trust is lost it covers only the reservation,
    # claim or hold this invocation itself recorded. Never another invocation's.
    SETTLE = "settle"
    # Moving a scan pointer that lies ahead of the clock back to its coverage
    # start. It changes no observation, and it needs positive evidence.
    REPAIR = "repair"


_ALWAYS = frozenset({Operation.READ, Operation.PREVIEW})
_PERMITTED = {
    TimeState.TRUSTED: frozenset(Operation),
    # Informed, per-invocation operator attestation. Never retention.
    TimeState.ATTESTED: _ALWAYS
    | {Operation.RECEIVE, Operation.ADMIT, Operation.ACQUIRE, Operation.SETTLE},
    TimeState.UNVERIFIED: _ALWAYS,
    TimeState.ANOMALOUS: _ALWAYS,
}

REASONS = {
    "implausibly-old": "the clock is earlier than this software can have existed",
    "behind-provider-data": "the clock is earlier than data the provider published",
    "behind-recorded-history": "the clock is earlier than times already in the archive",
    "clock-stepped": "the system clock moved during this run",
    "no-synchronization-evidence": "no current synchronization evidence is available",
    "os-reports-unsynchronized": "the operating system reports an unsynchronized clock",
    "unverified-forward-step": "the clock is more than the recovery horizon ahead of the "
    "last time the archive recorded, with no synchronization evidence",
    "operator-attestation": "an operator attested to the clock for this invocation",
    "future-progress-warning": "a recovery scope holds scan progress ahead of the clock",
}


@dataclass(frozen=True, slots=True)
class FutureScope:
    """A recovery scope whose scan cursor lies ahead of the clock."""

    source: str
    station_id: str
    parameters: str
    cursor: datetime
    unresolved: bool


@dataclass(frozen=True, slots=True)
class Evidence:
    """Facts read from the archive, independent of any clock reading."""

    high_water: datetime | None = None  # latest time the application recorded
    provider_time: datetime | None = None  # latest observation time a provider named
    future_scopes: tuple[FutureScope, ...] = ()  # cursors ahead of the clock
    high_water_from: str = ""  # table.column that supplied high_water

    def merge(self, fresh: "Evidence") -> "Evidence":
        """Startup facts and facts read now. Recorded times only ever accumulate."""

        def latest(*values: datetime | None) -> datetime | None:
            return max((value for value in values if value is not None), default=None)

        newer = fresh.high_water is not None and (
            self.high_water is None or fresh.high_water > self.high_water
        )
        return Evidence(
            latest(self.high_water, fresh.high_water),
            latest(self.provider_time, fresh.provider_time),
            fresh.future_scopes,  # progress ahead of the clock is judged on current rows
            fresh.high_water_from if newer else self.high_water_from,
        )

    @property
    def future_progress(self) -> bool:
        return bool(self.future_scopes)


@dataclass(frozen=True, slots=True)
class Assessment:
    state: TimeState
    sync: SyncEvidence
    reasons: tuple[str, ...]
    now: datetime

    def permits(self, operation: Operation) -> bool:
        if operation is Operation.REPAIR:
            return self.repairable
        return operation in _PERMITTED[self.state]

    @property
    def repairable(self) -> bool:
        """Whether a poisoned scan pointer may be repaired now.

        Positive, current synchronization evidence resolves a contradiction with
        recorded history in favour of the clock: the archive was stamped by a
        clock that was wrong. Contradictions with provider data, an implausible
        date or a step during this run stay unresolved, and attestation is not
        evidence.
        """
        if self.state is TimeState.TRUSTED:
            return True
        return (
            self.state is TimeState.ANOMALOUS
            and self.sync is SyncEvidence.SYNCHRONIZED
            and set(self.reasons)
            <= {"behind-recorded-history", "future-progress-warning"}
        )

    def summary(self) -> str:
        reasons = "; ".join(REASONS[reason] for reason in self.reasons)
        return f"{self.state.value}" + (f" ({reasons})" if reasons else "")

    def refusal(self, operation: Operation) -> str:
        """Neutral wording: what it was and why, never what else did or did not change."""
        return f"Time integrity: {operation.value} refused. Clock {self.summary()}."

    def startup_refusal(self, operation: Operation) -> str:
        """The refusal at command start, before any write has been made."""
        return f"{self.refusal(operation)} Nothing was changed. See docs/time-integrity.md."


class ClockRefused(Exception):
    """A durable operation was refused because the clock could not be trusted.

    Deliberately not a `ValueError`: handlers for archive and receipt errors must
    not turn it into a different diagnostic or an exit status of success.
    """

    def __init__(
        self, assessment: Assessment, operation: Operation, boundary: str = ""
    ) -> None:
        super().__init__(assessment.refusal(operation))
        self.assessment = assessment
        self.operation = operation
        self.boundary = boundary


class DispatchRefused(ClockRefused):
    """A provider dispatch was refused because the clock could not be trusted.

    Raised strictly before any transport work: no socket was opened, no request
    was written and no broker connection was attempted. A reservation that was
    committed earlier stays in place until it expires.
    """


def classify(
    now: datetime,
    sync: SyncEvidence,
    evidence: Evidence,
    *,
    stepped: bool = False,
    attested: bool = False,
) -> Assessment:
    """Classify a clock reading. Pure: every input is explicit."""
    reasons: list[str] = []
    if stepped:
        reasons.append("clock-stepped")
    if now < EARLIEST_PLAUSIBLE:
        reasons.append("implausibly-old")
    if evidence.provider_time is not None and now < evidence.provider_time - TOLERANCE:
        reasons.append("behind-provider-data")
    if evidence.high_water is not None and now < evidence.high_water - TOLERANCE:
        reasons.append("behind-recorded-history")
    if reasons:  # contradictions that no evidence of synchronization can explain
        return Assessment(TimeState.ANOMALOUS, sync, tuple(reasons), now)
    if evidence.future_progress:
        reasons.append("future-progress-warning")
    if sync is SyncEvidence.SYNCHRONIZED:
        return Assessment(TimeState.TRUSTED, sync, tuple(reasons), now)
    if sync is SyncEvidence.UNSYNCHRONIZED:
        reasons.append("os-reports-unsynchronized")
        return Assessment(TimeState.UNVERIFIED, sync, tuple(reasons), now)
    reasons.append("no-synchronization-evidence")
    if evidence.high_water is not None and now - evidence.high_water > FORWARD_LIMIT:
        reasons.append("unverified-forward-step")
    if attested:
        return Assessment(
            TimeState.ATTESTED, sync, (*reasons, "operator-attestation"), now
        )
    return Assessment(TimeState.UNVERIFIED, sync, tuple(reasons), now)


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
        attested: bool = False,
    ) -> None:
        self._wall, self._monotonic, self._probe = wall, monotonic, probe
        self._evidence, self._attested = evidence, attested
        self._stepped = False
        self._latched: Assessment | None = None
        self._owned: set[tuple[object, ...]] = set()
        self._transports = 0
        self._responses = 0
        # The anchor is taken once and never replaced during this invocation.
        self._anchor_wall = wall()
        self._anchor_mono = monotonic()
        self.startup = self.assess()

    @property
    def attested(self) -> bool:
        return self._attested

    def now(self) -> datetime:
        """Anchored time: wall at the first reading plus monotonic elapsed time."""
        elapsed = self._monotonic() - self._anchor_mono
        return self._anchor_wall + timedelta(seconds=elapsed)

    @property
    def stepped(self) -> bool:
        """Whether the wall clock moved apart from monotonic time during this run."""
        if not self._stepped and abs(self._wall() - self.now()) > TOLERANCE:
            self._stepped = True
        return self._stepped

    def assess(self, evidence: Evidence | None = None) -> Assessment:
        """Classify the clock now, with fresh probes and the given evidence.

        An anomaly latches for the invocation: later calls keep reporting it,
        whatever the evidence and the wall clock then say.
        """
        if self._latched is not None:
            return self._latched
        assessment = classify(
            self.now(),
            self._probe(),
            self._evidence if evidence is None else self._evidence.merge(evidence),
            stepped=self.stepped,
            attested=self._attested,
        )
        if assessment.state is TimeState.ANOMALOUS:
            self._latched = assessment
        return assessment

    def permits(self, operation: Operation) -> bool:
        """Whether a new time-dependent phase may start now (flow control)."""
        return operation in _ALWAYS or self.assess().permits(operation)

    def authorize(
        self,
        operation: Operation,
        evidence: Evidence,
        boundary: str = "",
        *,
        owns: tuple[object, ...] | None = None,
    ) -> Assessment:
        """Authorize one durable transaction with evidence read inside it.

        Settlement is ordinary while the clock is trusted or attested. After
        trust is lost it needs `owns`: the identity of a reservation, claim or
        hold that this invocation recorded earlier (see `own`).
        """
        assessment = self.assess(evidence)
        allowed = operation in _ALWAYS or assessment.permits(operation)
        if operation is Operation.SETTLE and not allowed:
            allowed = owns is not None and owns in self._owned
        if not allowed:
            raise ClockRefused(assessment, operation, boundary)
        return assessment

    def verify(
        self, operation: Operation, evidence: Evidence, boundary: str = ""
    ) -> None:
        """Check again just before a transaction commits; raise to roll it back.

        Reads no archive evidence: the transaction holds the write lock, so no
        other process can add evidence, and the rows read now would include this
        transaction's own uncommitted stamps. A fresh probe and step check is the
        only new information. Settlement is never withheld here: accounting for
        a request that was already made must complete.
        """
        if operation in _ALWAYS or operation is Operation.SETTLE:
            return
        assessment = self.assess(evidence)
        if not assessment.permits(operation):
            raise ClockRefused(assessment, operation, boundary)

    def check_dispatch(
        self, operation: Operation, boundary: str, *, transport: bool = False
    ) -> None:
        """Refuse a provider dispatch unless the clock is trustworthy right now.

        With `transport` the caller is the code that starts network work, and a
        pass is counted as a request initiated: counted conservatively, before
        the transport can fail, so an ambiguous attempt is never reported as none.
        """
        assessment = self.assess()
        if not assessment.permits(operation):
            raise DispatchRefused(assessment, operation, boundary)
        if transport:
            self._transports += 1

    @property
    def transports(self) -> int:
        """Provider requests and connections initiated through the transport layer."""
        return self._transports

    @property
    def responses(self) -> int:
        """Provider responses received through the transport layer."""
        return self._responses

    def note_response(self) -> None:
        """Record that a provider response arrived, of any HTTP status.

        A transport attempt alone proves nothing arrived: a timeout, a refused
        connection or a reset ends an attempt with no response. Only a response
        can be left unrecorded, so only this counter feeds that report.
        """
        self._responses += 1

    def own(self, token: tuple[object, ...]) -> None:
        """Record that this invocation committed the reservation, claim or hold `token`."""
        self._owned.add(token)


_active: ContextVar[TimeGuard | None] = ContextVar("habiwise_time_guard", default=None)


def current() -> TimeGuard | None:
    """The guard of the running command in this thread or task, if any."""
    return _active.get()


def now() -> datetime:
    """The current UTC time for durable stamps: anchored while a guard is active."""
    guard = _active.get()
    return guard.now() if guard is not None else _utc_wall()


def bound_now() -> Callable[[], datetime]:
    """A clock bound to the current guard, for code that runs elsewhere.

    Context variables do not follow work into another thread. Capture the clock
    here, in the thread that owns the command, and hand it to the worker.
    """
    guard = _active.get()
    return guard.now if guard is not None else _utc_wall


def permits(operation: Operation) -> bool:
    """Whether a new phase may start. Always true when no guard is active."""
    guard = _active.get()
    return guard is None or guard.permits(operation)


def check_dispatch(
    operation: Operation, boundary: str, *, transport: bool = False
) -> None:
    """Refuse the provider dispatch about to happen, as late as practical.

    Call it immediately before the request or connection is started, in the
    thread that owns the command: a worker thread has no guard and would be
    allowed silently, so capture and pass the check explicitly if one is added.
    A reservation's earlier authorization is never enough, because time passes
    between the reservation and the dispatch.
    """
    guard = _active.get()
    if guard is not None:
        guard.check_dispatch(operation, boundary, transport=transport)


def transports() -> int:
    """Requests and connections initiated so far through the transport layer."""
    guard = _active.get()
    return guard.transports if guard is not None else 0


def responses() -> int:
    """Provider responses received by the active guard so far (0 without one)."""
    guard = _active.get()
    return guard.responses if guard is not None else 0


def note_response() -> None:
    """Record that a provider response arrived (no effect without a guard)."""
    guard = _active.get()
    if guard is not None:
        guard.note_response()


def own(token: tuple[object, ...]) -> None:
    """Record a committed reservation, claim or hold as this invocation's own."""
    guard = _active.get()
    if guard is not None:
        guard.own(token)


@contextmanager
def active(guard: TimeGuard | None) -> Iterator[TimeGuard | None]:
    """Make `guard` the running command's guard; restore the enclosing one after."""
    token = _active.set(guard)
    try:
        yield guard
    finally:
        _active.reset(token)


# --- Operating-system synchronization evidence ----------------------------------

_TIME_ERROR = 5  # adjtimex state: the clock is not synchronized
_STA_UNSYNC = 0x0040


class _Timex(ctypes.Structure):
    """struct timex of the 64-bit Linux ABI, 208 bytes. Read-only use."""

    _fields_ = [
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_int64),
        ("freq", ctypes.c_int64),
        ("maxerror", ctypes.c_int64),
        ("esterror", ctypes.c_int64),
        ("status", ctypes.c_int),
        ("constant", ctypes.c_int64),
        ("precision", ctypes.c_int64),
        ("tolerance", ctypes.c_int64),
        ("time_sec", ctypes.c_int64),
        ("time_usec", ctypes.c_int64),
        ("tick", ctypes.c_int64),
        ("ppsfreq", ctypes.c_int64),
        ("jitter", ctypes.c_int64),
        ("shift", ctypes.c_int),
        ("stabil", ctypes.c_int64),
        ("jitcnt", ctypes.c_int64),
        ("calcnt", ctypes.c_int64),
        ("errcnt", ctypes.c_int64),
        ("stbcnt", ctypes.c_int64),
        ("tai", ctypes.c_int),
        ("padding", ctypes.c_int * 11),
    ]


@dataclass(frozen=True, slots=True)
class KernelClock:
    """What the kernel reports about its own clock, with no wall-clock input."""

    state: int  # adjtimex return value
    status: int  # STA_* bits
    maxerror_us: int  # microseconds, refreshed by the synchronizing daemon


def _read_kernel_clock() -> KernelClock | None:
    """Read the kernel clock state without changing it (adjtimex, modes = 0)."""
    if not sys.platform.startswith("linux") or ctypes.sizeof(ctypes.c_long) != 8:
        return None
    if ctypes.sizeof(_Timex) != 208:
        return None
    libc = ctypes.CDLL(None, use_errno=True)
    libc.adjtimex.argtypes = [ctypes.POINTER(_Timex)]
    libc.adjtimex.restype = ctypes.c_int
    reading = _Timex()
    reading.modes = 0  # read only: no privilege, no adjustment
    state = libc.adjtimex(ctypes.byref(reading))
    if state < 0:
        return None
    return KernelClock(state, reading.status, reading.maxerror)


def kernel_synchronization(
    read: Callable[[], KernelClock | None] | None = None,
) -> SyncEvidence:
    """Current synchronization evidence from the kernel's own clock state.

    The kernel marks its clock unsynchronized whenever the clock is set, and a
    synchronizing daemon (systemd-timesyncd, chrony or ntpd) clears the mark and
    keeps a bound on the error fresh. Both facts are independent of the wall clock
    that is being judged, which a file's modification time is not.

    * `synchronized`: not marked unsynchronized and the error bound is small.
    * `unsynchronized`: the kernel marks the clock unsynchronized.
    * `unknown`: an unsupported platform, an unreadable state or a bound the
      daemon no longer refreshes. A marker file proves only that synchronization
      once happened, so it is not consulted.
    """
    try:
        clock = (read or _read_kernel_clock)()
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return SyncEvidence.UNKNOWN
    if clock is None or not 0 <= clock.state <= _TIME_ERROR:
        return SyncEvidence.UNKNOWN
    if clock.state == _TIME_ERROR or clock.status & _STA_UNSYNC:
        return SyncEvidence.UNSYNCHRONIZED
    if not 0 <= clock.maxerror_us <= SYNC_MAXERROR / timedelta(microseconds=1):
        return SyncEvidence.UNKNOWN
    return SyncEvidence.SYNCHRONIZED


@dataclass(frozen=True, slots=True)
class MatrixRow:
    operation: Operation
    trusted: bool
    attested: bool
    unverified: bool
    anomalous: bool


def behavior_matrix() -> tuple[MatrixRow, ...]:
    """The documented matrix, generated from the policy that enforces it."""
    return tuple(
        MatrixRow(
            operation,
            operation in _PERMITTED[TimeState.TRUSTED],
            operation in _PERMITTED[TimeState.ATTESTED],
            operation in _PERMITTED[TimeState.UNVERIFIED],
            operation in _PERMITTED[TimeState.ANOMALOUS],
        )
        for operation in Operation
        if operation is not Operation.REPAIR
    )


__all__ = [
    "EARLIEST_PLAUSIBLE",
    "FORWARD_LIMIT",
    "REASONS",
    "SYNC_MAXERROR",
    "TOLERANCE",
    "Assessment",
    "ClockRefused",
    "DispatchRefused",
    "Evidence",
    "FutureScope",
    "KernelClock",
    "MatrixRow",
    "Operation",
    "SyncEvidence",
    "TimeGuard",
    "TimeState",
    "active",
    "behavior_matrix",
    "bound_now",
    "check_dispatch",
    "classify",
    "current",
    "kernel_synchronization",
    "now",
    "own",
    "permits",
    "transports",
    "responses",
    "note_response",
]
