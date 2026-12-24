"""Plan appliance runs together at the lowest cost, within the connection.

A pure function of its inputs: prices, modelled solar production, fixed
household use and the appliances' power profiles. It controls nothing.

For a start quarter, each quarter of a run draws its profile power. Possible solar
surplus (modelled gross production minus fixed use and what earlier planned runs
already use) covers part of it; that part is valued at the feed-in price it
replaces, the rest at the purchase price. The run with the lowest total cost over
the whole programme wins, not merely the cheapest start moment. Net import must
stay within the connection at every quarter. Appliances are planned in the order
that gives the lowest total cost (all orders are tried for up to five).

Where the feed-in price is unknown the surplus is valued at nothing, so only grid
energy is priced, and the plan says so. Quarters without a known price or
production forecast are never used.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import permutations

STEP = timedelta(minutes=15)
HOURS = STEP.total_seconds() / 3600
TIE_EUR = 0.005
"""Starts within this much of the cheapest count as equally cheap."""
ROBUST_FACTOR = 0.7
"""Between equally cheap starts, prefer the one whose sun survives a 30 % shortfall."""
MAX_PERMUTED = 5


@dataclass(frozen=True, slots=True)
class Job:
    id: str
    profile_w: tuple[float, ...]
    """Average watts per consecutive quarter hour."""
    finish_by: datetime
    earliest: datetime
    """First allowed start (a quarter-hour boundary)."""


@dataclass(frozen=True, slots=True)
class Environment:
    buy_eur_per_kwh: Mapping[datetime, float]
    production_w: Mapping[datetime, float]
    """Modelled gross production per quarter; only quarters that are known."""
    fixed_w: Callable[[datetime], float]
    limit_w: float
    feed_in_eur_per_kwh: Mapping[datetime, float] | None = None


@dataclass(frozen=True, slots=True)
class Placement:
    job: str
    start: datetime
    end: datetime
    cost_eur: float
    sun_wh: float
    """Energy of the run that modelled surplus could cover."""
    robust_sun_wh: float
    grid_wh: float
    headroom_w: float = 0.0
    """Least spare modelled power over the run's quarters; 0 when no sun is used."""


@dataclass(frozen=True, slots=True)
class Plan:
    placements: Mapping[str, Placement]
    unplaced: tuple[str, ...]
    total_cost_eur: float
    feed_in_known: bool
    order: tuple[str, ...] = field(default=())


def plan(jobs: Sequence[Job], env: Environment) -> Plan:
    """The cheapest joint plan found; jobs that fit nowhere are listed as unplaced."""
    orders: list[tuple[Job, ...]]
    if len(jobs) <= MAX_PERMUTED:
        orders = list(permutations(jobs))
    else:
        orders = [tuple(jobs)]
    best: Plan | None = None
    for order in orders:
        candidate = _greedy(order, env)
        if best is None or _better(candidate, best):
            best = candidate
    return best or Plan({}, (), 0.0, env.feed_in_eur_per_kwh is not None)


def _better(candidate: Plan, best: Plan) -> bool:
    # More jobs placed first; then the lower total cost; ties keep the earlier order.
    if len(candidate.placements) != len(best.placements):
        return len(candidate.placements) > len(best.placements)
    return candidate.total_cost_eur < best.total_cost_eur - 1e-9


def _greedy(order: Sequence[Job], env: Environment) -> Plan:
    placed_w: dict[datetime, float] = {}
    placements: dict[str, Placement] = {}
    unplaced: list[str] = []
    for job in order:
        found = _place(job, env, placed_w)
        if found is None:
            unplaced.append(job.id)
            continue
        placements[job.id] = found
        for index, watts in enumerate(job.profile_w):
            quarter = (found.start + index * STEP).astimezone(UTC)
            placed_w[quarter] = placed_w.get(quarter, 0.0) + watts
    total = sum(p.cost_eur for p in placements.values())
    return Plan(
        placements,
        tuple(unplaced),
        total,
        env.feed_in_eur_per_kwh is not None,
        tuple(job.id for job in order),
    )


def _place(
    job: Job, env: Environment, placed_w: Mapping[datetime, float]
) -> Placement | None:
    quarters = len(job.profile_w)
    duration = quarters * STEP
    options: list[Placement] = []
    start = job.earliest.astimezone(UTC)
    while start + duration <= job.finish_by:
        found = _run(job, env, placed_w, start)
        if found is not None:
            options.append(found)
        start += STEP
    if not options:
        return None
    cheapest = min(option.cost_eur for option in options)
    near = [o for o in options if o.cost_eur <= cheapest + TIE_EUR]
    # Equally cheap: most robust sun, then the most spare sun (so one cloud does not
    # undo it), then the cheaper, then the earlier start. Without sun only the last
    # two decide.
    return min(
        near,
        key=lambda o: (
            -round(o.robust_sun_wh, 3),
            -round(o.headroom_w),
            o.cost_eur,
            o.start,
        ),
    )


def _run(
    job: Job, env: Environment, placed_w: Mapping[datetime, float], start: datetime
) -> Placement | None:
    cost = sun = robust = grid = 0.0
    headroom = math.inf
    for index, load in enumerate(job.profile_w):
        quarter = (start + index * STEP).astimezone(UTC)
        buy = env.buy_eur_per_kwh.get(quarter)
        produced = env.production_w.get(quarter)
        if buy is None or produced is None:
            return None
        feed = None
        if env.feed_in_eur_per_kwh is not None:
            feed = env.feed_in_eur_per_kwh.get(quarter)
            if feed is None:
                return None
        fixed = env.fixed_w(quarter) + placed_w.get(quarter, 0.0)
        covered = min(load, max(produced - fixed, 0.0))
        if max(fixed + load - produced, 0.0) > env.limit_w:
            return None
        from_grid = load - covered
        cost += (from_grid * buy + (covered * feed if feed is not None else 0.0)) * (
            HOURS / 1000
        )
        headroom = min(headroom, produced - fixed - load)
        sun += covered * HOURS
        grid += from_grid * HOURS
        robust += min(load, max(produced * ROBUST_FACTOR - fixed, 0.0)) * HOURS
    return Placement(
        job.id,
        start,
        start + len(job.profile_w) * STEP,
        cost,
        sun,
        robust,
        grid,
        headroom if sun > 0 else 0.0,
    )
