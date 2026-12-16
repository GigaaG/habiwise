"""Plan and run one bounded observation refresh against an archive."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from habiwise import time_integrity
from habiwise.time_integrity import Operation
from habiwise.weather_observations import (
    ObservedVariable,
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)


@dataclass(frozen=True, slots=True)
class RefreshScope:
    source: str
    station: StationIdentity
    parameters: tuple[str, ...]
    variables: tuple[ObservedVariable, ...]


@dataclass(frozen=True, slots=True)
class RefreshPolicy:
    station_interval: timedelta
    request_spacing: timedelta
    fresh_for: timedelta
    stale_after: timedelta
    request_budget: int
    initial_backoff: timedelta
    maximum_backoff: timedelta
    reservation_time: timedelta

    def backoff(self, previous_failures: int) -> timedelta:
        return min(
            self.maximum_backoff,
            self.initial_backoff * (1 << min(previous_failures, 16)),
        )


@dataclass(frozen=True, slots=True)
class LocalReading:
    valid_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class RefreshState:
    readings: tuple[LocalReading | None, ...]
    last_station_attempt: datetime | None = None
    last_attempt: datetime | None = None
    last_response: datetime | None = None
    result: str = "never"
    scope_next: datetime | None = None
    scope_failures: int = 0
    source_attempt: datetime | None = None
    source_next: datetime | None = None
    source_health: str = "unknown"
    source_failures: int = 0
    reserved_until: datetime | None = None

    @property
    def gate(self) -> "SourceGate":
        return SourceGate(
            self.source_attempt,
            self.source_next,
            self.reserved_until,
            self.source_health,
            self.source_failures,
        )


@dataclass(frozen=True, slots=True)
class SourceGate:
    """Persistent request coordination shared by every managed source caller."""

    attempted_at: datetime | None = None
    next_attempt: datetime | None = None
    reserved_until: datetime | None = None
    health: str = "unknown"
    failures: int = 0


@dataclass(frozen=True, slots=True)
class GateStatus:
    decision: str
    opens_at: datetime | None
    health: str
    gate: SourceGate
    attempted_at: datetime | None = None

    @property
    def reserved(self) -> bool:
        return self.decision == "reserved"


def gate_status(gate: SourceGate, now: datetime) -> GateStatus:
    """Decide whether the source gate permits a request now, for any motivation.

    The decision is one of in-progress, rate-limited, backoff, spacing or eligible.
    """
    in_progress = gate.reserved_until is not None and now < gate.reserved_until
    health = gate.health
    if gate.reserved_until is not None and not in_progress:
        health = "interrupted"
    if health == "rate-limited" and gate.next_attempt and now >= gate.next_attempt:
        health = "retry-eligible"
    opens_at = max(
        (time for time in (gate.next_attempt, gate.reserved_until) if time),
        default=None,
    )
    waiting = gate.next_attempt is not None and now < gate.next_attempt
    if in_progress:
        decision = "in-progress"
    elif waiting and health == "rate-limited":
        decision = "rate-limited"
    elif waiting and gate.failures:
        decision = "backoff"
    elif opens_at and now < opens_at:
        decision = "spacing"
    else:
        decision = "eligible"
    return GateStatus(decision, opens_at, health, gate)


class SourceStore(Protocol):
    def reserve_source(
        self, source: str, now: datetime | Callable[[], datetime], policy: RefreshPolicy
    ) -> GateStatus: ...


def reserve_source(
    store: SourceStore,
    source: str,
    policy: RefreshPolicy,
    *,
    clock: Callable[[], datetime],
    sleep: Callable[[float], None],
) -> GateStatus:
    """Claim the shared gate, waiting at most one request spacing for it to open.

    Backoff, Retry-After and another caller's active reservation are never waited for.
    """
    status = store.reserve_source(source, clock, policy)
    if status.decision == "spacing" and status.opens_at is not None:
        delay = status.opens_at - clock()
        if delay <= policy.request_spacing:
            sleep(max(delay.total_seconds(), 0.0))
            status = store.reserve_source(source, clock, policy)
    return status


@dataclass(frozen=True, slots=True)
class RefreshStatus:
    scope: RefreshScope
    state: RefreshState
    freshness: str
    decision: str
    next_request: datetime | None
    source_health: str
    last_result: str
    attempted: bool = False
    reserved_at: datetime | None = None

    @property
    def last_response(self) -> datetime | None:
        return self.state.last_response


@dataclass(frozen=True, slots=True)
class Acquisition:
    retrieved_at: datetime
    station: WeatherStation | None
    observations: tuple[WeatherObservation, ...]


class AcquisitionFailure(Exception):
    """A fixed diagnostic code with optional provider-wide retry information."""

    def __init__(
        self,
        reason: str,
        *,
        source_wide: bool = False,
        retry_after: timedelta | datetime | None = None,
        permanent_scope: bool = False,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.source_wide = source_wide
        self.retry_after = retry_after
        self.permanent_scope = permanent_scope


class RefreshWriteError(ValueError):
    """The observation archive could not persist a refresh."""


@dataclass(frozen=True, slots=True)
class RefreshCompletion:
    result: str
    source_health: str
    next_scope_attempt: datetime | None = None
    next_source_attempt: datetime | None = None
    response_at: datetime | None = None


class RefreshStore(Protocol):
    def refresh_state(self, scope: RefreshScope, now: datetime) -> RefreshState: ...

    def reserve_refresh(
        self,
        scope: RefreshScope,
        now: datetime | Callable[[], datetime],
        policy: RefreshPolicy,
    ) -> RefreshStatus: ...

    def finish_refresh(
        self,
        scope: RefreshScope,
        attempted_at: datetime,
        completion: RefreshCompletion,
        acquisition: Acquisition | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None: ...


def plan(
    scope: RefreshScope,
    state: RefreshState,
    now: datetime,
    policy: RefreshPolicy,
    *,
    enabled: bool = True,
) -> RefreshStatus:
    ages = [now - reading.valid_at for reading in state.readings if reading]
    if not ages:
        freshness = "unavailable"
    elif max(ages) > policy.stale_after:
        freshness = "stale"
    elif len(ages) == len(scope.parameters) and max(ages) <= policy.fresh_for:
        freshness = "fresh"
    else:
        freshness = "delayed"

    gate = gate_status(state.gate, now)
    last_result = state.result
    if last_result == "pending":
        last_result = (
            "in-progress"
            if gate.decision == "in-progress"
            and state.last_attempt == state.source_attempt
            else "interrupted"
        )
    health = gate.health
    station_next = (
        state.last_station_attempt + policy.station_interval
        if state.last_station_attempt
        else None
    )
    deadlines = (station_next, state.scope_next, gate.opens_at)
    next_request = max((deadline for deadline in deadlines if deadline), default=None)
    if not enabled:
        decision = health = "disabled"
    elif freshness == "fresh":
        decision = "fresh"
    elif gate.decision in ("in-progress", "rate-limited"):
        decision = gate.decision
    elif (state.scope_next and now < state.scope_next) or gate.decision == "backoff":
        decision = "backoff"
    elif next_request and now < next_request:
        decision = "spacing"
    else:
        decision = "eligible"
    return RefreshStatus(
        scope, state, freshness, decision, next_request, health, last_result
    )


def inspect(
    store: RefreshStore,
    scopes: Sequence[RefreshScope],
    policy: RefreshPolicy,
    *,
    now: datetime,
    enabled: bool = True,
) -> tuple[RefreshStatus, ...]:
    return tuple(
        plan(scope, store.refresh_state(scope, now), now, policy, enabled=enabled)
        for scope in scopes
    )


def source_failure(
    failure: AcquisitionFailure,
    source_failures: int,
    now: datetime,
    policy: RefreshPolicy,
) -> RefreshCompletion:
    """Translate a source-wide failure into shared gate backoff and Retry-After."""
    delay = failure.retry_after
    retry_at = now + delay if isinstance(delay, timedelta) else delay
    next_attempt = now + policy.backoff(source_failures)
    if retry_at is not None:
        next_attempt = max(next_attempt, retry_at)
    return RefreshCompletion(
        failure.reason,
        failure.reason
        if failure.reason
        in (
            "rate-limited",
            "credentials-rejected",
            "access-denied",
            "configuration-required",
        )
        else "failed",
        next_source_attempt=next_attempt,
    )


def _failure(
    failure: AcquisitionFailure,
    state: RefreshState,
    now: datetime,
    policy: RefreshPolicy,
) -> RefreshCompletion:
    if failure.source_wide:
        return source_failure(failure, state.source_failures, now, policy)
    return RefreshCompletion(
        failure.reason,
        "failed",
        next_scope_attempt=now + policy.backoff(state.scope_failures),
    )


def run_cycle(
    store: RefreshStore,
    scopes: Sequence[RefreshScope],
    policy: RefreshPolicy,
    acquire: Callable[[RefreshScope], Acquisition],
    *,
    clock: Callable[[], datetime] = time_integrity.now,
    enabled: bool = True,
) -> tuple[RefreshStatus, ...]:
    """Attempt each eligible station at most once without waiting or retrying."""
    initial = inspect(store, scopes, policy, now=clock(), enabled=enabled)
    if not enabled:
        return initial

    budget = policy.request_budget
    outcomes: dict[RefreshScope, str] = {}
    refused: RefreshScope | None = None
    earliest = datetime.min.replace(tzinfo=UTC)
    for previous in sorted(
        initial, key=lambda row: row.state.last_station_attempt or earliest
    ):
        scope = previous.scope
        if budget == 0:
            break
        if previous.decision == "fresh":
            continue
        reservation = store.reserve_refresh(scope, clock, policy)
        attempted_at = reservation.reserved_at
        if attempted_at is None:
            continue
        budget -= 1
        acquisition = None
        try:
            # A committed reservation is no authority to dispatch later: decide
            # again immediately before the request. A refusal makes no request
            # and leaves the reservation to expire; nothing is released early.
            time_integrity.check_dispatch(Operation.ACQUIRE, "refresh_dispatch")
            acquisition = acquire(scope)
        except time_integrity.DispatchRefused:
            refused = scope
            break
        except AcquisitionFailure as failure:
            completion = _failure(failure, reservation.state, clock(), policy)
        else:
            completion = RefreshCompletion(
                "stored" if acquisition.observations else "empty",
                "ok",
                response_at=acquisition.retrieved_at,
            )
        try:
            store.finish_refresh(
                scope, attempted_at, completion, acquisition, clock=clock
            )
        except RefreshWriteError:
            if acquisition is None:
                raise
            completion = RefreshCompletion(
                "archive-error", "ok", response_at=acquisition.retrieved_at
            )
            store.finish_refresh(scope, attempted_at, completion)
        outcomes[scope] = completion.result

    return tuple(
        replace(row, decision=outcomes[row.scope], attempted=True)
        if row.scope in outcomes
        else replace(row, decision="dispatch-refused")
        if row.scope == refused
        else replace(row, decision="budget")
        if budget == 0 and row.decision == "eligible"
        else row
        for row in inspect(store, scopes, policy, now=clock())
    )
