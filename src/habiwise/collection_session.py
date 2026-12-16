"""One explicitly bounded KNMI collection session.

A session receives notifications (reconnecting a bounded number of times),
plans local recovery, then acquires a bounded amount of due work. The phases
run one after another, never inside the MQTT loop: a slow provider request
must not stall the broker connection. Nothing here installs a service.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic as _monotonic

from habiwise import time_integrity
from habiwise.event_collection import (
    ClaimResult,
    CollectionPolicy,
    CycleResult,
    WorkStore,
    run_cycle,
)
from habiwise.knmi_notifications import (
    MAX_MESSAGES,
    NotificationError,
    SessionLimits,
)
from habiwise.provider_refresh import RefreshPolicy
from habiwise.recovery import TRANSIENT, ReconnectPolicy

_MAX_ATTEMPT_SECONDS = 1800
_MIN_ATTEMPT_SECONDS = 1

Emit = Callable[[dict[str, object]], None]
Attempt = Callable[[SessionLimits, Emit], None]


class SessionBudgetError(ValueError):
    """A fixed diagnostic for an unusable session limit."""


@dataclass(frozen=True, slots=True)
class SessionBudget:
    """Explicit limits for one collection session. Defaults are engineering choices."""

    seconds: int = 600  # reception runtime across all connection attempts
    messages: int = 100  # notification deliveries
    connections: int = 5  # connection attempts, including the first
    requests: int = 3  # provider requests
    idle_wait: int = 120  # longest wait for work that is about to become eligible

    def __post_init__(self) -> None:
        for value, low, high, name in (
            (self.seconds, 1, 3600, "reception seconds from 1 to 3600"),
            (
                self.messages,
                1,
                MAX_MESSAGES,
                f"message limit from 1 to {MAX_MESSAGES}",
            ),
            (self.connections, 1, 10, "connection attempts from 1 to 10"),
            (self.requests, 1, 10, "request budget from 1 to 10"),
            (self.idle_wait, 0, 600, "idle wait from 0 to 600 seconds"),
        ):
            if type(value) is not int or not low <= value <= high:
                raise SessionBudgetError(f"Choose {name}.")


@dataclass(slots=True)
class Reception:
    """What the reception phase did, for the report and the exit status."""

    attempts: int = 0
    delivered: int = 0
    resumed: list[bool] = field(default_factory=list)  # broker session present
    failures: list[str] = field(default_factory=list)  # failure kinds, in order
    waits: list[float] = field(default_factory=list)
    stop: str = "not-started"
    stabilized: bool = False

    @property
    def failed(self) -> bool:
        return self.stop in (
            "permanent",
            "local",
            "attempts-exhausted",
            "out-of-time",
            "clock-untrusted",
        )


DELIVERY_STATUSES = ("new", "duplicate", "conflict", "rejected")
USEFUL_DELIVERIES = ("new", "duplicate")


def receive_with_reconnect(
    attempt: Attempt,
    budget: SessionBudget,
    policy: ReconnectPolicy,
    *,
    record_failure: Callable[[str, int], None],
    emit: Emit,
    rng: random.Random,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float] = _monotonic,
    initial_failures: int = 0,
    proceed: Callable[[], bool] = lambda: True,
) -> Reception:
    """Run connection attempts within the runtime, delivery and attempt budgets.

    Only transient failures reconnect, after a bounded exponential delay with
    jitter. Permanent, configuration and local failures stop immediately, so
    they cannot produce an uncontrolled loop. Reset the streak only after
    useful durable reception or a stable connection.
    """
    result = Reception()
    deadline = monotonic() + budget.seconds
    failures = initial_failures
    while True:
        remaining = deadline - monotonic()
        if result.delivered >= budget.messages:
            result.stop = "message_limit"
            return result
        if remaining < _MIN_ATTEMPT_SECONDS:
            result.stop = "out-of-time"
            return result
        if result.attempts >= budget.connections:
            result.stop = "attempts-exhausted"
            return result
        if not proceed():
            result.stop = "clock-untrusted"
            return result
        result.attempts += 1
        ended: list[str] = []
        connected_at: float | None = None
        useful_delivery = False

        def observe(record: dict[str, object]) -> None:
            nonlocal connected_at, useful_delivery
            status = str(record["status"])
            if status == "connected":
                connected_at = monotonic()
                result.resumed.append(bool(record["session_present"]))
            elif status in DELIVERY_STATUSES:
                result.delivered += 1
                useful_delivery |= status in USEFUL_DELIVERIES
            elif status in ("message_limit", "timed_out", "interrupted"):
                ended.append(status)
            emit(record)

        limits = SessionLimits(
            min(_MAX_ATTEMPT_SECONDS, int(remaining)),
            budget.messages - result.delivered,
        )

        def made_progress() -> bool:
            return useful_delivery or (
                connected_at is not None
                and monotonic() - connected_at >= policy.stable_after.total_seconds()
            )

        try:
            attempt(limits, observe)
        except time_integrity.DispatchRefused:
            # Refused before the connection was started: not an attempt.
            result.attempts -= 1
            result.stop = "clock-untrusted"
            return result
        except NotificationError as error:
            failures = 1 if made_progress() else failures + 1
            result.failures.append(error.kind)
            record_failure(error.kind, failures)
            emit({"status": "failed", "kind": error.kind, "reason": str(error)})
            if error.kind != TRANSIENT:
                result.stop = error.kind
                return result
            if result.attempts >= budget.connections:
                result.stop = "attempts-exhausted"
                return result
            delay = policy.delay(failures, rng)
            if monotonic() + delay >= deadline:
                result.stop = "out-of-time"
                return result
            result.waits.append(delay)
            try:
                sleep(delay)
            except KeyboardInterrupt:
                result.stop = "interrupted"
                return result
            continue
        result.stabilized = made_progress()
        result.stop = ended[-1] if ended else "timed_out"
        return result


@dataclass(frozen=True, slots=True)
class Acquisition:
    requests: int  # dispatched provider requests, whatever became of them
    cycles: tuple[CycleResult, ...]
    stopped: ClaimResult | None
    waited: float

    @property
    def retention_refusal(self) -> time_integrity.ClockRefused | None:
        """The clock refusal that stopped retention after committed acquisition."""
        return self.cycles[-1].retention_refusal if self.cycles else None


def acquire_within_budget(
    store: WorkStore,
    policy: CollectionPolicy,
    gate: RefreshPolicy,
    variables: Callable[..., object],
    acquire: Callable[..., object],
    budget: SessionBudget,
    *,
    clock: Callable[[], datetime],
    sleep: Callable[[float], None],
    monotonic: Callable[[], float] = _monotonic,
    proceed: Callable[[], bool] = lambda: True,
    may_prune: Callable[[], bool] = lambda: True,
) -> Acquisition:
    """Serve due work within the request budget, waiting only briefly for coalescing.

    The wait for work that becomes eligible soon is capped by idle_wait and
    happens only when nothing is eligible, so an idle archive ends the session.
    """
    cycles: list[CycleResult] = []
    requests = 0
    waited = 0.0
    stopped: ClaimResult | None = None
    while requests < budget.requests:
        cycle = run_cycle(
            store,
            policy,
            gate,
            variables,  # type: ignore[arg-type]
            acquire,  # type: ignore[arg-type]
            clock=clock,
            sleep=sleep,
            budget=budget.requests - requests,
            proceed=proceed,
            may_prune=may_prune,
        )
        cycles.append(cycle)
        requests += cycle.requests
        stopped = cycle.stopped
        if cycle.retention_refusal is not None:
            break  # the clock lost trust: no further cycle starts
        if stopped is None or stopped.decision != "idle" or stopped.next_due is None:
            break
        wait = (stopped.next_due - clock()).total_seconds()
        if not 0 < wait <= budget.idle_wait - waited:
            break
        started = monotonic()
        sleep(wait)
        waited += max(wait, monotonic() - started)
    return Acquisition(requests, tuple(cycles), stopped, waited)


def hold_remaining(hold_until: datetime | None, now: datetime) -> timedelta | None:
    return hold_until - now if hold_until is not None and hold_until > now else None


__all__ = [
    "Acquisition",
    "Reception",
    "SessionBudget",
    "SessionBudgetError",
    "acquire_within_budget",
    "hold_remaining",
    "receive_with_reconnect",
]
