"""Bounded gap recovery, reconciliation and reconnect policy for ten-minute collection.

Everything here is pure: tick arithmetic, policy defaults and result types. The
archive adapter applies the policy inside one write transaction, and the
sessions module supervises MQTT reconnection. Recovery never talks to a provider.
"""

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

TRANSIENT = "transient"
PERMANENT = "permanent"
LOCAL = "local"


@dataclass(frozen=True, slots=True)
class RecoveryPolicy:
    """Habiwise engineering defaults. None of these are provider requirements."""

    step: timedelta
    allowance: timedelta  # a tick is due this long after its validity time
    horizon: timedelta  # automatic recovery reaches back at most this far
    scan_ticks: int  # ticks examined per scope in one planning call
    admit_limit: int  # work items admitted or reactivated in one planning call
    pending_headroom: int  # pending slots kept free for provider notifications
    incomplete_cooldown: timedelta  # before an incomplete tick is requested again
    partial_cooldown: timedelta  # before a partial tick is requested again
    max_revisits: int  # reactivations of one tick by recovery or reconciliation
    sweep_lookback: timedelta  # look back this far before the interruption


@dataclass(frozen=True, slots=True)
class ReconnectPolicy:
    """Bounded reconnection for transient MQTT failures."""

    initial: timedelta
    maximum: timedelta
    jitter: float  # fraction of the delay, applied symmetrically
    max_attempts: int  # connection attempts in one collection session
    permanent_hold: timedelta  # before another session retries a permanent failure
    local_hold: timedelta  # before another session retries after a local failure
    stable_after: timedelta = timedelta(minutes=1)

    def delay(self, failures: int, rng: random.Random) -> float:
        """Seconds to wait after the given number of consecutive failures (at least one)."""
        base = min(
            self.maximum.total_seconds(),
            self.initial.total_seconds() * (1 << min(max(failures - 1, 0), 16)),
        )
        spread = base * self.jitter
        return min(
            self.maximum.total_seconds(), max(0.0, base + rng.uniform(-spread, spread))
        )

    def hold(self, kind: str, failures: int, rng: random.Random) -> timedelta:
        """How long a later session waits before connecting again."""
        if kind == PERMANENT:
            return self.permanent_hold
        if kind == LOCAL:
            return self.local_hold
        return timedelta(seconds=self.delay(failures, rng))


def floor_tick(instant: datetime, step: timedelta) -> datetime:
    seconds = int(step.total_seconds())
    return datetime.fromtimestamp(
        int(instant.timestamp()) // seconds * seconds, UTC
    ).astimezone(instant.tzinfo or UTC)


def ceil_tick(instant: datetime, step: timedelta) -> datetime:
    floor = floor_tick(instant, step)
    return floor if floor == instant else floor + step


def due_end(now: datetime, policy: RecoveryPolicy) -> datetime:
    """Exclusive end of the ticks that are due: validity plus allowance has passed."""
    return floor_tick(now - policy.allowance, policy.step) + policy.step


def horizon_start(now: datetime, policy: RecoveryPolicy) -> datetime:
    return ceil_tick(now - policy.horizon, policy.step)


def ticks(first: datetime, end: datetime, step: timedelta) -> list[datetime]:
    """Reporting ticks from first up to, not including, end."""
    result = []
    while first < end:
        result.append(first)
        first += step
    return result


def ranges(
    instants: list[datetime], step: timedelta
) -> list[tuple[datetime, datetime]]:
    """Collapse sorted ticks into inclusive adjacent runs."""
    runs: list[tuple[datetime, datetime]] = []
    for instant in instants:
        if runs and instant - runs[-1][1] == step:
            runs[-1] = (runs[-1][0], instant)
        else:
            runs.append((instant, instant))
    return runs


@dataclass(frozen=True, slots=True)
class ScopeRecovery:
    """What one planning call found and did for one station and parameter set."""

    station_id: str
    parameters: tuple[str, ...]
    established: bool
    coverage_start: datetime
    cursor_before: datetime
    cursor_after: datetime
    examined: int = 0  # ticks on the grid that were examined
    missing: int = 0
    new: int = 0  # missing ticks admitted as new recovery work
    already_pending: int = 0
    settled: int = 0  # missing ticks with finished work and no archived response
    incomplete: int = 0  # missing ticks with exhausted availability attempts
    invalid: int = 0
    deferred: int = 0  # missing ticks not admitted because of a bound
    revisited: int = 0  # incomplete or partial ticks put back to pending
    reconciled: int = 0  # completed ticks put back to pending by a sweep
    sweep_remaining: int = 0  # ticks of an active sweep not yet examined
    limited: int = 0  # revisit-limit reached
    partial_ticks: int = 0  # completed work with partial coverage in the horizon
    incomplete_ticks: int = 0
    invalid_ticks: int = 0
    unresolved: tuple[datetime, datetime] | None = None
    missing_ranges: tuple[tuple[datetime, datetime], ...] = ()
    next_revisit: datetime | None = None
    future_cursor: datetime | None = None  # held: scan progress ahead of the clock
    restamped: int = 0  # pending recovery rows returned to honest planning times

    @property
    def admitted(self) -> int:
        return self.new + self.revisited + self.reconciled


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    now: datetime
    admitted: bool  # false for a preview that was rolled back
    pending_before: int
    admission_room: int
    scopes: tuple[ScopeRecovery, ...] = field(default=())
    sweep_since: datetime | None = None
    next_tick_due: datetime | None = None

    @property
    def total(self) -> int:
        return sum(scope.admitted for scope in self.scopes)

    @property
    def deferred(self) -> int:
        return sum(scope.deferred for scope in self.scopes)


@dataclass(frozen=True, slots=True)
class ScopeProgress:
    """Durable recovery progress for one scope, read offline."""

    station_id: str
    parameters: tuple[str, ...]
    coverage_start: datetime
    cursor: datetime
    unresolved: tuple[datetime, datetime] | None
    sweep: tuple[datetime, datetime] | None
    scanned_at: datetime | None
