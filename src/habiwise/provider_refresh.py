"""Plan and run one bounded observation refresh against an archive."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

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
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.source_wide = source_wide
        self.retry_after = retry_after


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
        self, scope: RefreshScope, now: datetime, policy: RefreshPolicy
    ) -> RefreshStatus: ...

    def finish_refresh(
        self,
        scope: RefreshScope,
        attempted_at: datetime,
        completion: RefreshCompletion,
        acquisition: Acquisition | None = None,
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

    in_progress = state.reserved_until is not None and now < state.reserved_until
    last_result = state.result
    if last_result == "pending":
        last_result = (
            "in-progress"
            if in_progress and state.last_attempt == state.source_attempt
            else "interrupted"
        )
    health = state.source_health
    if state.reserved_until is not None and not in_progress:
        health = "interrupted"
    if health == "rate-limited" and state.source_next and now >= state.source_next:
        health = "retry-eligible"

    station_next = (
        state.last_station_attempt + policy.station_interval
        if state.last_station_attempt
        else None
    )
    deadlines = (
        station_next,
        state.scope_next,
        state.source_next,
        state.reserved_until,
    )
    next_request = max((deadline for deadline in deadlines if deadline), default=None)
    if not enabled:
        decision = health = "disabled"
    elif freshness == "fresh":
        decision = "fresh"
    elif in_progress:
        decision = "in-progress"
    elif state.source_next and now < state.source_next and health == "rate-limited":
        decision = "rate-limited"
    elif (state.scope_next and now < state.scope_next) or (
        state.source_next and now < state.source_next and state.source_failures
    ):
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


def _failure(
    failure: AcquisitionFailure,
    state: RefreshState,
    now: datetime,
    policy: RefreshPolicy,
) -> RefreshCompletion:
    if failure.source_wide:
        delay = failure.retry_after
        retry_at = now + delay if isinstance(delay, timedelta) else delay
        next_attempt = now + policy.backoff(state.source_failures)
        if retry_at is not None:
            next_attempt = max(next_attempt, retry_at)
        return RefreshCompletion(
            failure.reason,
            "rate-limited" if failure.reason == "rate-limited" else "failed",
            next_source_attempt=next_attempt,
        )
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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    enabled: bool = True,
) -> tuple[RefreshStatus, ...]:
    """Attempt each eligible station at most once without waiting or retrying."""
    initial = inspect(store, scopes, policy, now=clock(), enabled=enabled)
    if not enabled:
        return initial

    budget = policy.request_budget
    outcomes: dict[RefreshScope, str] = {}
    earliest = datetime.min.replace(tzinfo=UTC)
    for previous in sorted(
        initial, key=lambda row: row.state.last_station_attempt or earliest
    ):
        scope = previous.scope
        if budget == 0:
            break
        if previous.decision == "fresh":
            continue
        attempted_at = clock()
        reservation = store.reserve_refresh(scope, attempted_at, policy)
        if reservation.decision != "reserved":
            continue
        budget -= 1
        acquisition = None
        try:
            acquisition = acquire(scope)
        except AcquisitionFailure as failure:
            completion = _failure(failure, reservation.state, clock(), policy)
        else:
            completion = RefreshCompletion(
                "stored" if acquisition.observations else "empty",
                "ok",
                response_at=acquisition.retrieved_at,
            )
        try:
            store.finish_refresh(scope, attempted_at, completion, acquisition)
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
        else replace(row, decision="budget")
        if budget == 0 and row.decision == "eligible"
        else row
        for row in inspect(store, scopes, policy, now=clock())
    )
