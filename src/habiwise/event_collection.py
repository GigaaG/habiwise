"""Turn durable provider file events into bounded, coalesced observation work.

A provider event says that a file was published or updated. It does not contain
measurements. Habiwise records each event once, derives one work item per
selected station, parameter set and reporting tick, and later acquires due work
in coalesced requests through the shared provider gate.
"""

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from habiwise import time_integrity
from habiwise.provider_refresh import (
    AcquisitionFailure,
    GateStatus,
    RefreshPolicy,
    RefreshScope,
)
from habiwise.time_integrity import Operation
from habiwise.weather_observations import (
    ObservedVariable,
    StationIdentity,
    WeatherObservation,
)

PUBLICATION = "publication"
CORRECTION = "correction"
# Locally generated reasons to acquire a tick. They are not provider events.
RECOVERY = "recovery"
RECONCILIATION = "reconciliation"
PROVIDER_MOTIVATIONS = (PUBLICATION, CORRECTION)
PRIORITIES = ("current", "recent", "older")


class ReceiptDeferred(ValueError):
    """A known local backpressure condition with a fixed, safe diagnostic."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(self.diagnostic)

    @property
    def diagnostic(self) -> str:
        return {
            "busy": "The archive is busy. Close other writers or wait, then retry.",
            "pending-work": "The pending work limit is reached. Process pending work before receiving more notifications.",
            "events": "The event admission limit is reached. Process pending work before receiving more notifications.",
        }[self.reason]


@dataclass(frozen=True, slots=True)
class CollectionPolicy:
    """Engineering defaults for event-driven work. None are measured provider latencies."""

    coalesce: timedelta
    reporting_step: timedelta
    max_ticks: int
    request_budget: int
    initial_retry: timedelta
    maximum_retry: timedelta
    max_attempts: int
    persistence_retry: timedelta
    current_horizon: timedelta
    recent_horizon: timedelta
    retention: timedelta
    max_retained_events: int
    event_admission_limit: int
    max_pending_work: int
    prune_batch: int
    # After this many consecutive priority claims, the next claim serves the
    # longest-waiting eligible group. Persisted, so it survives short cycles.
    priority_streak: int = 4

    def retry_delay(self, attempts: int) -> timedelta:
        """Delay after the given number of unsuccessful attempts (at least one)."""
        return min(
            self.maximum_retry,
            self.initial_retry * (1 << min(max(attempts - 1, 0), 16)),
        )


@dataclass(frozen=True, slots=True)
class ProviderEvent:
    """A normalized file event without payload, URL or raw provider identifiers."""

    source: str
    fingerprint: str
    event_type: str
    filename: str
    interval_start: datetime
    valid_at: datetime
    event_time: datetime | None

    @property
    def motivation(self) -> str:
        return PUBLICATION if self.event_type == "created" else CORRECTION


@dataclass(frozen=True, slots=True)
class Receipt:
    outcome: str
    new_work: int = 0
    reactivated_work: int = 0
    merged_work: int = 0
    invalid_work: int = 0


@dataclass(frozen=True, slots=True)
class WorkItem:
    id: int
    source: str
    station_id: str
    parameters: tuple[str, ...]
    valid_at: datetime
    state: str
    motivation: str
    generation: int
    settled_generation: int
    pending_since: datetime
    due_at: datetime
    attempts: int
    result: str | None
    claim_expires: datetime | None = None
    finished_at: datetime | None = None
    recovery_count: int = 0

    @property
    def origin(self) -> str:
        """Provider events and local recovery acquire under different provenance."""
        return "event" if self.motivation in PROVIDER_MOTIVATIONS else "recovery"

    def priority(self, now: datetime, policy: CollectionPolicy) -> int:
        """Rank 0 for current publications, 1 for recent and 2 for older work."""
        if self.motivation == PUBLICATION and (
            self.valid_at >= now - policy.current_horizon
        ):
            return 0
        return 1 if self.valid_at >= now - policy.recent_horizon else 2

    def condition(self, now: datetime) -> str:
        """Explain a pending item's current local eligibility."""
        if self.state != "pending":
            return self.state
        if self.claim_expires is not None and now < self.claim_expires:
            return "in-progress"
        if self.valid_at > now:
            return "future"
        if now < self.due_at:
            return "coalescing" if self.result is None else "retry-wait"
        return "interrupted" if self.claim_expires is not None else "eligible"


@dataclass(frozen=True, slots=True)
class WorkGroup:
    """Adjacent eligible ticks for one station and parameter set: one request."""

    items: tuple[WorkItem, ...]
    priority: int
    waiting_since: datetime

    @property
    def first(self) -> datetime:
        return self.items[0].valid_at

    @property
    def last(self) -> datetime:
        return self.items[-1].valid_at

    @property
    def station_id(self) -> str:
        return self.items[0].station_id

    @property
    def origin(self) -> str:
        return self.items[0].origin

    @property
    def parameters(self) -> tuple[str, ...]:
        return self.items[0].parameters

    @property
    def fingerprint(self) -> str:
        """A deterministic, credential-free identity of exactly this request.

        It covers the source, acquisition origin, station, parameters and the
        exact ticks with the generation each currently has, so a changed
        membership, a new correction or another origin yields another value.
        Priority and waiting time are not part of it: they decide when a group is
        served, not what is requested. Sixteen hexadecimal digits of SHA-256
        identify a group among the few that can be eligible at once. This is
        a confirmation aid, not a security boundary.
        """
        ticks = ",".join(
            f"{item.valid_at.astimezone(UTC):%Y%m%dT%H%M%SZ}.{item.generation}"
            for item in self.items
        )
        text = "|".join(
            (
                "group1",
                self.items[0].source,
                self.origin,
                self.station_id,
                ",".join(self.parameters),
                ticks,
            )
        )
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def plan_groups(
    items: Sequence[WorkItem], now: datetime, policy: CollectionPolicy
) -> list[WorkGroup]:
    """Combine adjacent eligible ticks and order groups by priority, then waiting time."""
    eligible = sorted(
        (item for item in items if item.condition(now) in ("eligible", "interrupted")),
        key=lambda item: (
            item.source,
            item.station_id,
            item.parameters,
            item.origin,
            item.valid_at,
        ),
    )
    runs: list[list[WorkItem]] = []
    for item in eligible:
        previous = runs[-1][-1] if runs else None
        if (
            previous is not None
            and (
                previous.source,
                previous.station_id,
                previous.parameters,
                previous.origin,
            )
            == (item.source, item.station_id, item.parameters, item.origin)
            and item.valid_at - previous.valid_at == policy.reporting_step
            and len(runs[-1]) < policy.max_ticks
        ):
            runs[-1].append(item)
        else:
            runs.append([item])
    groups = [
        WorkGroup(
            tuple(run),
            min(item.priority(now, policy) for item in run),
            min(item.pending_since for item in run),
        )
        for run in runs
    ]
    return sorted(
        groups,
        key=lambda group: (
            group.priority,
            group.waiting_since,
            group.station_id,
            group.first,
        ),
    )


def choose(groups: Sequence[WorkGroup], *, oldest: bool) -> WorkGroup | None:
    """Pick by priority, or for the fairness slot the longest-waiting group."""
    if not groups:
        return None
    if oldest:
        return min(groups, key=lambda group: (group.waiting_since, group.first))
    return groups[0]


def select_group(
    groups: Sequence[WorkGroup], streak: int, policy: CollectionPolicy, *, oldest: bool
) -> tuple[WorkGroup, bool]:
    """Apply the priority and fairness rules once for claims and previews.

    Return the chosen group and whether it is the longest-waiting one, which
    resets the persisted priority streak.
    """
    longest = choose(groups, oldest=True)
    assert longest is not None
    if oldest or streak >= policy.priority_streak:
        return longest, True
    group = choose(groups, oldest=False)
    assert group is not None
    return group, group == longest


@dataclass(frozen=True, slots=True)
class Claim:
    source: str
    attempted_at: datetime
    group: WorkGroup
    gate: GateStatus


@dataclass(frozen=True, slots=True)
class ClaimResult:
    """A reserved group, or why no request may start now.

    A confirmed claim can also end as `group-mismatch` (another group would be
    served now) or `group-unavailable` (nothing is eligible). Both reserve
    nothing and leave the work and fairness accounting untouched.
    """

    decision: str
    claim: Claim | None = None
    gate: GateStatus | None = None
    next_due: datetime | None = None


@dataclass(frozen=True, slots=True)
class TickAcquisition:
    """A successful response for a claimed group and its provenance."""

    station: StationIdentity
    dataset: str
    dataset_version: str
    retrieved_at: datetime
    observations: tuple[WeatherObservation, ...]
    reported: frozenset[datetime]


@dataclass(frozen=True, slots=True)
class WorkOutcome:
    """The recorded result of one claimed request, with tick counts by outcome."""

    station_id: str
    first: datetime
    last: datetime
    priority: int
    result: str
    ticks: dict[str, int]


@dataclass(frozen=True, slots=True)
class SessionInfo:
    created_at: datetime
    connected_at: datetime | None
    session_present: bool | None
    subscribed_at: datetime | None
    rejected: int
    gap_since: datetime | None = None  # a lost broker session may have missed events
    failures: int = 0  # consecutive failed connection sessions
    failure_kind: str | None = None
    failed_at: datetime | None = None
    hold_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class CollectionSummary:
    """Offline counts of durable events and work, with condition at a given time."""

    events: int
    pending_events: int
    deliveries: int
    conflicts: int
    work: dict[str, int]
    next_due: datetime | None
    prunable_events: int
    session: SessionInfo | None

    @property
    def duplicate_deliveries(self) -> int:
        return self.deliveries - self.events


def next_due(items: Sequence[WorkItem], now: datetime) -> datetime | None:
    """Earliest time a pending item that is not yet eligible could become eligible."""
    times = [
        max(
            item.due_at,
            item.valid_at,
            item.claim_expires or item.due_at,
        )
        for item in items
        if item.condition(now) in ("coalescing", "retry-wait", "in-progress", "future")
    ]
    return min(times, default=None)


def assess(
    group: WorkGroup,
    variables: Sequence[ObservedVariable],
    acquisition: TickAcquisition,
) -> dict[datetime, str]:
    """Classify each claimed tick: complete, partial or not-yet-available.

    A tick on the response time axis is processed: an explicit null or a
    parameter the station omits counts as partial and is not retried. A tick
    absent from a successful response may still be awaiting publication.
    """
    result = {}
    for item in group.items:
        if item.valid_at not in acquisition.reported:
            result[item.valid_at] = "not-yet-available"
            continue
        values = {
            observation.variable: observation.value
            for observation in acquisition.observations
            if observation.valid_at == item.valid_at
        }
        complete = all(values.get(variable) is not None for variable in variables)
        result[item.valid_at] = "complete" if complete else "partial"
    return result


class WorkStore(Protocol):
    def claim_work(
        self,
        now: datetime | Callable[[], datetime],
        policy: CollectionPolicy,
        gate_policy: RefreshPolicy,
        *,
        oldest: bool,
        expected_group: str | None = None,
    ) -> ClaimResult: ...

    def finish_work(
        self,
        claim: Claim,
        now: datetime | Callable[[], datetime],
        policy: CollectionPolicy,
        acquisition: TickAcquisition,
        assessment: dict[datetime, str],
    ) -> WorkOutcome: ...

    def fail_work(
        self,
        claim: Claim,
        now: datetime,
        policy: CollectionPolicy,
        gate_policy: RefreshPolicy,
        failure: AcquisitionFailure,
    ) -> WorkOutcome: ...

    def prune_notifications(self, now: datetime, policy: CollectionPolicy) -> int: ...


@dataclass(frozen=True, slots=True)
class CycleResult:
    """What one cycle did, counting each stage of a request separately.

    A reservation is a durable claim on the shared provider gate. A dispatch is
    the provider callback being invoked. Only a dispatch is a provider request:
    `requests` counts dispatches, whether the response was stored, failed,
    timed out, was refused at settlement or never produced an outcome object.
    When it is unclear whether transport work started, the request is counted.
    """

    requests: int
    outcomes: tuple[WorkOutcome, ...]
    stopped: ClaimResult | None
    pruned: int
    # Provider responses that arrived (of any HTTP status) but whose result or
    # failure could not be recorded because the clock stopped being trustworthy
    # first. A transport attempt that ended without a response, such as a timeout,
    # is a dispatched request but never an unrecorded response. Their
    # reservations stay until they expire.
    unrecorded: int = 0
    # Reservations committed whose dispatch was refused because the clock lost
    # trust in between. No provider request was made. The reservation and the
    # provider gate hold stay until they expire; nothing is released early.
    undispatched: int = 0
    # The refusal that stopped retention after the acquisition work committed.
    # Set only when retention was permitted and the clock then lost trust before
    # the retention transaction committed (it rolled back). A retention skipped
    # by policy, such as under an attested clock, is not a refusal.
    retention_refusal: time_integrity.ClockRefused | None = None


def run_cycle(
    store: WorkStore,
    policy: CollectionPolicy,
    gate_policy: RefreshPolicy,
    variables: Callable[[tuple[str, ...]], Sequence[ObservedVariable]],
    acquire: Callable[[Claim], TickAcquisition],
    *,
    clock: Callable[[], datetime] = time_integrity.now,
    sleep: Callable[[float], None],
    budget: int | None = None,
    expected_group: str | None = None,
    proceed: Callable[[], bool] = lambda: True,
    may_prune: Callable[[], bool] = lambda: True,
) -> CycleResult:
    """Run at most a budget of requests. Wait only for one source spacing.

    With `expected_group`, the single permitted request is made only if that
    group is the one the normal rules select inside the reservation transaction.
    `proceed` is asked before each new request and `may_prune` before retention,
    so a clock that stops being trustworthy mid-run starts nothing new while any
    request already in flight still settles.

    A multi-request cycle serves the longest-waiting eligible group in its final
    slot. Independently, the store counts consecutive priority claims across
    cycles and restarts and serves that group once the streak reaches its
    bound, so a budget of one cannot starve older work indefinitely.
    """
    limit = policy.request_budget if budget is None else budget
    if expected_group is not None and limit != 1:
        raise ValueError("A confirmed group needs a budget of exactly one request.")
    outcomes: list[WorkOutcome] = []
    stopped: ClaimResult | None = None
    unrecorded = dispatched = undispatched = 0
    for slot in range(limit):
        if not proceed():
            stopped = ClaimResult("clock-untrusted")
            break
        oldest = limit > 1 and slot == limit - 1
        try:
            result = store.claim_work(
                clock, policy, gate_policy, oldest=oldest, expected_group=expected_group
            )
            gate = result.gate
            if result.decision == "spacing" and gate is not None and gate.opens_at:
                delay = gate.opens_at - clock()
                if delay <= gate_policy.request_spacing:
                    sleep(max(delay.total_seconds(), 0.0))
                    if not proceed():  # the wait may have outlived the clock's trust
                        stopped = ClaimResult("clock-untrusted")
                        break
                    result = store.claim_work(
                        clock,
                        policy,
                        gate_policy,
                        oldest=oldest,
                        expected_group=expected_group,
                    )
        except time_integrity.ClockRefused:
            # The reservation transaction itself refused: nothing was reserved.
            stopped = ClaimResult("clock-untrusted")
            break
        if result.claim is None:
            stopped = result
            break
        claim = result.claim
        try:
            # The reservation committed earlier is no authority to dispatch now:
            # time has passed, and the clock may have stepped or lost its
            # synchronization. Decide again, immediately before the callback.
            time_integrity.check_dispatch(Operation.ACQUIRE, "dispatch")
        except time_integrity.DispatchRefused:
            undispatched += 1
            stopped = ClaimResult("clock-untrusted")
            break
        dispatched += 1  # counted before the call: an interrupted call was made
        started = time_integrity.transports()
        answered = time_integrity.responses()
        try:
            acquisition = acquire(claim)
        except time_integrity.DispatchRefused:
            # The transport layer refused a later attempt of this acquisition.
            if time_integrity.transports() == started:
                # It refused before starting any network work: no request.
                dispatched -= 1
                undispatched += 1
            elif time_integrity.responses() > answered:
                unrecorded += 1  # an earlier attempt was answered, then dropped
            # else: earlier attempts ended without a response (a timeout, say).
            # That is a request made and counted, and nothing to leave unrecorded.
            stopped = ClaimResult("clock-untrusted")
            break
        except AcquisitionFailure as failure:
            try:
                outcomes.append(
                    store.fail_work(claim, clock(), policy, gate_policy, failure)
                )
            except time_integrity.ClockRefused:
                if time_integrity.responses() > answered:
                    unrecorded += 1  # an error response whose hold was not stored
                stopped = ClaimResult("clock-untrusted")
                break
            continue
        assessment = assess(claim.group, variables(claim.group.parameters), acquisition)
        try:
            outcomes.append(
                store.finish_work(claim, clock, policy, acquisition, assessment)
            )
        except time_integrity.ClockRefused:
            # The response is not stored and no availability stamp is invented.
            unrecorded += 1
            stopped = ClaimResult("clock-untrusted")
            break
    if expected_group is not None and not outcomes:
        # A confirmation that was refused, is stale or could not be checked is not
        # an occasion for housekeeping: nothing in the archive changes. What was
        # dispatched is still reported: a response that was refused settlement
        # leaves no outcome, but the request was made.
        return CycleResult(dispatched, (), stopped, 0, unrecorded, undispatched)
    pruned = 0
    retention_refusal: time_integrity.ClockRefused | None = None
    if may_prune():
        try:
            pruned = store.prune_notifications(clock(), policy)
        except time_integrity.ClockRefused as refusal:
            # The clock lost the trust that permitted retention while the
            # transaction ran, so it rolled back and nothing was deleted. The
            # acquisition above stays committed and counted; the caller reports
            # the refusal instead of ending quietly with success.
            retention_refusal = refusal
    return CycleResult(
        dispatched,
        tuple(outcomes),
        stopped,
        pruned,
        unrecorded,
        undispatched,
        retention_refusal,
    )


class ReceiptStore(Protocol):
    def notification_session(
        self,
        source: str,
        now: datetime,
        *,
        connected: bool | None = None,
        retain_backoff: bool = False,
    ) -> tuple[str, bool]: ...

    def record_subscription(self, source: str, now: datetime) -> None: ...

    def record_event(
        self,
        event: ProviderEvent,
        received_at: datetime,
        scopes: Sequence[RefreshScope],
        policy: CollectionPolicy,
    ) -> Receipt: ...

    def record_rejection(self, source: str, now: datetime) -> None: ...


class ArchiveReceiver:
    """Persist events for a fixed selection before the transport acknowledges them."""

    def __init__(
        self,
        store: ReceiptStore,
        source: str,
        scopes: Sequence[RefreshScope],
        policy: CollectionPolicy,
        clock: Callable[[], datetime] = time_integrity.now,
        *,
        retain_backoff: bool = False,
    ) -> None:
        self.store, self.source, self.scopes = store, source, tuple(scopes)
        self.policy, self.clock = policy, clock
        self.retain_backoff = retain_backoff

    def connected(self, session_present: bool) -> bool:
        """Record the broker session and return whether to (re)subscribe."""
        _, subscribed = self.store.notification_session(
            self.source,
            self.clock(),
            connected=session_present,
            retain_backoff=self.retain_backoff,
        )
        return not (session_present and subscribed)

    def subscribed(self) -> None:
        self.store.record_subscription(self.source, self.clock())

    def persist(self, event: ProviderEvent, received_at: datetime) -> Receipt:
        return self.store.record_event(event, received_at, self.scopes, self.policy)

    def reject(self, received_at: datetime) -> None:
        self.store.record_rejection(self.source, received_at)
