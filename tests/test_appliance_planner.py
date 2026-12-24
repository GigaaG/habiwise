"""The joint appliance planner: whole-programme cost, sun, fuse and order."""

import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

import pytest

from habiwise.appliance_planner import STEP, Environment, Job, plan

START = datetime(2026, 6, 21, 6, 0, tzinfo=UTC)
QUARTERS = 96


def quarters_from(
    first: datetime, count: int, value: Callable[[int], float]
) -> dict[datetime, float]:
    return {first + index * STEP: value(index) for index in range(count)}


def env(
    buy: Callable[[int], float] = lambda _: 0.30,
    sun: Callable[[int], float] = lambda _: 0.0,
    feed: Callable[[int], float] | None = None,
    fixed: Callable[[datetime], float] = lambda _: 0.0,
    limit: float = 20000.0,
) -> Environment:
    return Environment(
        quarters_from(START, QUARTERS, buy),
        quarters_from(START, QUARTERS, sun),
        fixed,
        limit,
        None if feed is None else quarters_from(START, QUARTERS, feed),
    )


def job(name: str, profile: tuple[float, ...], hours_after: float = 20) -> Job:
    return Job(name, profile, START + timedelta(hours=hours_after), START)


def test_the_cheapest_whole_run_beats_the_cheapest_start_quarter() -> None:
    # Heating (2 kW) first, then a long gentle phase: a cheap first quarter followed
    # by an expensive stretch loses to a start whose heating is cheap and the rest fair.
    profile = (2000.0, 2000.0, 200.0, 200.0, 200.0, 200.0)

    def buy(index: int) -> float:
        if index == 10:
            return 0.05  # one very cheap quarter
        return 0.10 if 20 <= index < 22 else 0.30 if 10 <= index < 16 else 0.20

    result = plan([job("washer", profile)], env(buy))
    start = result.placements["washer"].start

    assert start == START + 20 * STEP  # heating at 0.10, not 1 cheap quarter
    assert result.unplaced == ()


def test_sun_is_valued_at_the_feed_in_price_it_replaces() -> None:
    sun = lambda index: 3000.0 if 16 <= index < 32 else 0.0  # noqa: E731
    profile = (700.0,) * 8
    low = plan([job("washer", profile)], env(sun=sun, feed=lambda _: 0.05))
    assert 16 * STEP <= low.placements["washer"].start - START <= 24 * STEP
    assert low.placements["washer"].sun_wh == pytest.approx(700 * 2)

    # When delivering to the grid pays more than buying costs, running in the sun
    # is the dearer choice, so the run moves to a cheap grid hour.
    def buy(index: int) -> float:
        return 0.10 if index < 8 else 0.30

    high = plan([job("washer", profile)], env(buy=buy, sun=sun, feed=lambda _: 0.60))
    assert high.placements["washer"].start == START
    assert high.placements["washer"].sun_wh == 0


def test_an_unknown_feed_in_price_values_the_sun_at_nothing_and_says_so() -> None:
    sun = lambda index: 3000.0 if 16 <= index < 32 else 0.0  # noqa: E731
    result = plan([job("washer", (700.0,) * 8)], env(sun=sun))

    assert result.feed_in_known is False
    assert result.placements["washer"].cost_eur == pytest.approx(0.0)


def test_ties_prefer_the_sun_that_survives_a_shortfall() -> None:
    # Both windows cost the same (feed-in equals the purchase price). One has sun just
    # above the load, the other far above: only the second survives a 30 % shortfall.
    def sun(index: int) -> float:
        if 8 <= index < 16:
            return 720.0
        return 3000.0 if 40 <= index < 48 else 0.0

    result = plan(
        [job("washer", (700.0,) * 8)],
        env(sun=sun, feed=lambda _: 0.30),
    )

    assert result.placements["washer"].start == START + 40 * STEP


def test_the_connection_limit_keeps_heavy_runs_apart_and_off_the_cooking_peak() -> None:
    def cooking(at: datetime) -> float:
        return 2500.0 if START + 8 * STEP <= at < START + 16 * STEP else 0.0

    dryer = job("dryer", (2500.0,) * 5)
    washer = job("washer", (2000.0,) * 8)
    result = plan(
        [dryer, washer],
        env(fixed=lambda at: 300.0 + cooking(at), limit=4000.0),
    )
    first, second = result.placements["dryer"], result.placements["washer"]

    assert result.unplaced == ()
    # Never together (4.5 kW), and never over the cooking peak (5.3 kW and 4.8 kW).
    assert first.end <= second.start or second.end <= first.start
    for placement in (first, second):
        assert not (
            placement.start < START + 16 * STEP and placement.end > START + 8 * STEP
        )


def test_a_job_that_fits_nowhere_is_unplaced_instead_of_forced() -> None:
    result = plan(
        [job("dryer", (5000.0,) * 4), job("robot", (50.0,) * 4)],
        env(fixed=lambda _: 500.0, limit=3000.0),
    )

    assert result.unplaced == ("dryer",)
    assert "robot" in result.placements


def test_quarters_without_price_or_production_are_never_used() -> None:
    gappy: Mapping[datetime, float] = {
        q: 0.3
        for q in quarters_from(START, QUARTERS, lambda _: 0.3)
        if q >= START + 40 * STEP
    }
    environment = Environment(
        gappy, quarters_from(START, QUARTERS, lambda _: 0.0), lambda _: 0.0, 9000.0
    )
    result = plan([job("washer", (700.0,) * 8)], environment)
    assert result.placements["washer"].start >= START + 40 * STEP

    nothing = plan(
        [job("washer", (700.0,) * 8)], Environment({}, {}, lambda _: 0.0, 9000.0)
    )
    assert nothing.unplaced == ("washer",)


def test_runs_across_a_daylight_saving_change_keep_their_real_duration() -> None:
    first = datetime(
        2026, 3, 28, 22, 0, tzinfo=UTC
    )  # 23:00 CET, the night of the change
    environment = Environment(
        quarters_from(first, QUARTERS, lambda _: 0.2),
        quarters_from(first, QUARTERS, lambda _: 0.0),
        lambda _: 0.0,
        9000.0,
    )
    result = plan(
        [Job("washer", (700.0,) * 8, first + timedelta(hours=10), first)], environment
    )
    placement = result.placements["washer"]

    assert placement.end - placement.start == timedelta(hours=2)


def test_equally_cheap_sunny_starts_choose_the_most_spare_sun() -> None:
    # Sun well above the load all morning (a bell); every start is fully covered and
    # equally cheap, so the run sits where one cloud is least likely to undo it.
    def sun(index: int) -> float:
        peak = 40  # quarter index of the highest sun
        distance = float(abs(index - peak))
        return max(0.0, 3000.0 - 90.0 * math.sqrt(distance**3))

    result = plan([job("washer", (700.0,) * 8)], env(sun=sun, feed=lambda _: 0.0))
    start = (result.placements["washer"].start - START) / STEP

    assert result.placements["washer"].grid_wh == 0.0  # fully covered by the sun
    assert 34 <= start <= 38  # around the peak, not the first covered quarter


def test_without_sun_equally_cheap_starts_keep_the_earliest() -> None:
    result = plan([job("washer", (700.0,) * 8)], env())

    assert result.placements["washer"].start == START
