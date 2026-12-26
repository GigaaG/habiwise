"""Planned appliance advice in the household block: fallbacks, windows and settings."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from _energy_support import AMS, MORNING, TODAY, quarters, state
from _solar_support import household

from habiwise.energy_briefing import household_block
from habiwise.morning_studio import build_snapshot
from habiwise.planning_settings import PlanningSettings, parse_settings
from habiwise.zonneplan_cache import State

type Record = dict[str, object]


def local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), AMS)


def production(
    watts: Callable[[int], float | None],
    *,
    day: date = TODAY,
    provenance: str = "real",
    hours: int = 48,
) -> Record:
    """A fictional production block; `watts(local_hour)` is None for an unknown hour."""
    hourly: list[Record] = []
    base = local(day, 0).astimezone(UTC)
    for index in range(hours):
        start = base + timedelta(hours=index)
        value = watts(start.astimezone(AMS).hour)
        record: Record = {
            "start": start.astimezone(AMS).isoformat(),
            "end": (start + timedelta(hours=1)).astimezone(AMS).isoformat(),
        }
        if value is None:
            record["state"] = "unknown"
        elif value == 0:
            record["state"] = "night"
        else:
            record["state"] = "estimated"
            record["slicesWh"] = [value / 6] * 6
        hourly.append(record)
    return {"provenance": provenance, "hourly": hourly}


def sun(first: int, last: int, power: float = 3000.0) -> Callable[[int], float | None]:
    return lambda hour: power if first <= hour < last else 0.0


def flat(price: float = 0.25) -> Callable[[datetime], float]:
    return lambda _: price


def market_known(cache: State, margin: str = "0.08") -> State:
    """The same prices with a price before tax, so the feed-in value is known."""
    section = cache.sections["electricity_tariffs"]
    tariffs = tuple(
        replace(
            t,
            price_excluding_tax=(t.price_including_tax or Decimal(0)) - Decimal(margin),
        )
        for t in section.tariffs
    )
    return State(
        cache.selection,
        {"electricity_tariffs": replace(section, tariffs=tariffs)},
    )


def advice(block: Record) -> dict[str, Record]:
    items = block["advice"]
    assert isinstance(items, list)
    return {str(item["id"]): item for item in items}


def build(
    prices: Callable[[datetime], float] = flat(),
    pv: Record | None = None,
    settings: PlanningSettings | None = None,
    now: datetime = MORNING,
    known: bool = True,
) -> Record:
    cache = state(*quarters(TODAY, prices))
    if known:
        cache = market_known(cache)
    return household_block(cache, now, AMS, production=pv, settings=settings)


def window(item: Record) -> tuple[datetime, datetime]:
    params = item["params"]
    assert isinstance(params, dict)
    return (
        datetime.fromisoformat(params["startAt"]),
        datetime.fromisoformat(params["finishAt"]),
    )


def dryer_and_robot() -> PlanningSettings:
    return parse_settings({"appliances": {"dryer": {}, "robot-vacuum": {}}})


@pytest.mark.parametrize(
    "pv",
    [
        None,
        production(sun(10, 15), provenance="stale"),
        {"provenance": "unavailable", "reason": "not-configured"},
        production(lambda hour: None if 8 <= hour < 18 else 0.0),
    ],
    ids=["none", "stale", "not-configured", "unknown-daylight"],
)
def test_without_a_usable_forecast_the_advice_is_exactly_price_only(
    pv: Record | None,
) -> None:
    baseline = build()
    block = build(pv=pv, settings=dryer_and_robot())

    if pv is not None and pv.get("provenance") == "real" and "reason" not in pv:
        # Known night hours still allow new advice, but a price-only window whose sun
        # is unknown is kept as it is.
        assert [
            item
            for item in advice(block).values()
            if item["id"] in ("dishwasher", "washer")
        ] == list(advice(baseline).values())
        return
    assert block["advice"] == baseline["advice"]
    assert "planning" not in block


def test_the_plan_moves_the_dishwasher_into_the_sun_when_prices_are_equal() -> None:
    items = advice(build(pv=production(sun(11, 15))))
    dish = items["dishwasher"]
    start, end = window(dish)

    assert dish["kind"] == "dishwasher-solar"
    assert start >= local(TODAY, 11) and end <= local(TODAY, 15)
    params = dish["params"]
    assert isinstance(params, dict)
    assert params["solar"] == {
        "basis": "modelled-gross-minus-fixed-use",
        "baseLoadW": 300.0,
        "covers": True,
    }
    assert dish["reason"] == {"kind": "planned-cost", "params": {"feedInKnown": True}}


def test_a_high_feed_in_value_keeps_the_run_out_of_the_sun() -> None:
    # Delivering to the grid pays 0.52 at noon, so running on the sun costs that much.
    def priced(at: datetime) -> float:
        return 0.50 if 11 <= at.hour < 15 else 0.25

    items = advice(build(priced, pv=production(sun(11, 15)), settings=None))
    start, end = window(items["dishwasher"])

    assert not (start < local(TODAY, 15) and end > local(TODAY, 11))
    assert items["dishwasher"]["params"]["solar"]["covers"] is False  # type: ignore[index]


def test_the_planning_block_lists_settings_with_their_origin() -> None:
    settings = parse_settings({"household": {"main_fuse_amps": 35}})
    block = build(pv=production(sun(11, 15)), settings=settings)
    planning = block["planning"]
    assert isinstance(planning, dict)
    rows = {str(row["key"]): row for row in planning["settings"]}

    assert planning["engine"] == "joint-cost"
    assert planning["feedInKnown"] is True
    assert rows["main_fuse_amps"]["origin"] == "filled"
    assert rows["base_load_w"]["origin"] == "standard"
    assert rows["cooking.average_w"]["value"] == 2500.0


def test_an_unknown_market_price_is_reported_not_guessed() -> None:
    block = build(pv=production(sun(11, 15)), known=False)

    assert block["planning"]["feedInKnown"] is False  # type: ignore[index]
    assert advice(block)["dishwasher"]["reason"] == {
        "kind": "planned-cost",
        "params": {"feedInKnown": False},
    }


def test_dryer_and_robot_vacuum_come_only_from_the_settings() -> None:
    pv = production(sun(10, 16))

    assert set(advice(build(pv=pv))) == {"dishwasher", "washer"}
    items = advice(build(pv=pv, settings=dryer_and_robot()))
    assert set(items) == {"dishwasher", "washer", "dryer", "robot-vacuum"}
    assert items["dryer"]["kind"] == "dryer-today"
    assert items["robot-vacuum"]["kind"] == "robot-vacuum-today"


def test_heavy_appliances_take_turns_on_a_small_connection() -> None:
    settings = parse_settings(
        {
            "household": {"main_fuse_amps": 16},
            "appliances": {"dryer": {"power_w": 2500}},
        }
    )
    items = advice(build(pv=production(sun(10, 16, 1500.0)), settings=settings))
    windows = {name: window(items[name]) for name in ("washer", "dryer")}

    assert "dryer" in items
    first, second = sorted(windows.values())
    assert first[1] <= second[0]


def test_the_robot_vacuum_is_not_advised_after_its_deadline() -> None:
    evening = local(TODAY, 17, 30).astimezone(UTC)
    items = advice(
        build(pv=production(sun(10, 19)), settings=dryer_and_robot(), now=evening)
    )

    assert "robot-vacuum" not in items


def test_a_postponed_wash_is_left_to_the_price_decision() -> None:
    tomorrow = TODAY + timedelta(days=1)

    def priced(at: datetime) -> float:
        return 0.10 if at.date() == tomorrow else 0.40

    cache = market_known(state(*quarters(TODAY, priced), *quarters(tomorrow, priced)))
    block = household_block(cache, MORNING, AMS, production=production(sun(10, 14)))

    assert advice(block)["washer"]["kind"] == "washer-postpone"


def test_a_run_across_the_spring_dst_change_keeps_its_real_duration() -> None:
    day = date(2026, 3, 29)
    now = local(day, 0, 30).astimezone(UTC)
    cache = market_known(
        state(*quarters(day, flat()), fetched_at=now - timedelta(minutes=5))
    )
    block = household_block(
        cache, now, AMS, production=production(sun(11, 15), day=day)
    )
    start, end = window(advice(block)["dishwasher"])

    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(minutes=165)


def test_the_snapshot_hands_production_and_settings_to_the_household(
    tmp_path: Path,
) -> None:
    pv = production(sun(11, 15))
    snapshot = build_snapshot(
        household(tmp_path),
        MORNING,
        energy=market_known(state(*quarters(TODAY, flat()))),
        solar_production=pv,
        planning=dryer_and_robot(),
    )
    block = snapshot["household"]
    assert isinstance(block, dict)

    assert "dryer" in advice(block)
    assert snapshot["solarProduction"] == pv


def test_start_after_keeps_a_run_out_of_earlier_quarters() -> None:
    settings = parse_settings({"appliances": {"dishwasher": {"start_after": "13:00"}}})
    items = advice(build(pv=production(sun(10, 15)), settings=settings))
    start, _ = window(items["dishwasher"])

    assert start >= local(TODAY, 13)


def night_household(
    day: date,
    tomorrow: bool,
    cheap: Callable[[datetime], float],
    tomorrow_quarters: int = 96,
) -> Record:
    now = local(day, 20).astimezone(UTC)
    tariffs = quarters(day, flat(0.30))
    if tomorrow:
        tariffs += quarters(day + timedelta(days=1), cheap, tomorrow_quarters)
    cache = market_known(state(*tariffs, fetched_at=now - timedelta(minutes=5)))
    night = parse_settings(
        {
            "appliances": {
                "dishwasher": {
                    "start_after": "21:00",
                    "finish_by": "07:00",
                    "finish_next_day": True,
                }
            }
        }
    )
    return household_block(
        cache, now, AMS, production=production(sun(0, 0), day=day), settings=night
    )


def test_a_night_run_may_start_after_midnight_when_tomorrows_prices_are_known() -> None:
    day = date(2026, 12, 16)
    block = night_household(
        day, True, lambda t: 0.10 if 2 <= t.hour < 5 and t.day == 17 else 0.30
    )
    item = advice(block)["dishwasher"]
    start, end = window(item)

    assert start >= local(day + timedelta(days=1), 2)
    assert end <= local(day + timedelta(days=1), 5)
    params = item["params"]
    assert isinstance(params, dict)
    assert (params["startDay"], params["finishDay"]) == ("tomorrow", "tomorrow")


def test_without_tomorrows_prices_nothing_is_claimed_about_the_best_night_moment() -> (
    None
):
    block = night_household(date(2026, 12, 16), False, flat())
    planning = block["planning"]
    assert isinstance(planning, dict)

    assert planning["awaitingTomorrow"] == ["dishwasher"]
    assert advice(block).get("dishwasher", {}).get("kind") != "dishwasher-solar"


def test_a_night_run_across_the_spring_dst_change_keeps_its_real_duration() -> None:
    day = date(2026, 3, 28)  # the clocks go forward in the night to the 29th
    block = night_household(
        day, True, lambda t: 0.10 if 3 <= t.hour < 6 and t.day == 29 else 0.30
    )
    start, end = window(advice(block)["dishwasher"])

    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(minutes=165)
    assert start >= local(day + timedelta(days=1), 3)
    assert end <= local(day + timedelta(days=1), 7)


def test_a_night_run_may_use_the_repeated_hour_when_the_clocks_go_back() -> None:
    day = date(2026, 10, 24)  # the night to the 25th has 25 real hours
    block = night_household(
        day,
        True,
        lambda t: 0.05 if t.hour == 2 else 0.30,  # both passes of 02:00-03:00
        tomorrow_quarters=100,
    )
    start, end = window(advice(block)["dishwasher"])

    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(minutes=165)
    # The window crosses the change: it starts on summer time and ends on winter time.
    assert start.utcoffset() == timedelta(hours=2)
    assert end.utcoffset() == timedelta(hours=1)
    assert end <= local(day + timedelta(days=1), 7)


def _evening_block(settings: PlanningSettings | None) -> Record:
    """21:30 with today's and tomorrow's prices, tomorrow's night cheaper."""
    tomorrow = TODAY + timedelta(days=1)
    evening = local(TODAY, 21, 30)

    def prices(start: datetime) -> float:
        return 0.12 if start.hour < 6 else 0.30

    cache = market_known(
        state(
            *quarters(TODAY, prices),
            *quarters(tomorrow, prices),
            fetched_at=evening - timedelta(minutes=5),
        )
    )
    return household_block(
        cache,
        evening,
        AMS,
        production=production(sun(11, 15), day=TODAY),
        settings=settings,
    )


def test_the_night_habit_keeps_the_dishwasher_on_offer_in_the_evening() -> None:
    # "At night, ready for breakfast": from 21:00, finished by 07:00 tomorrow.
    night = parse_settings(
        {
            "appliances": {
                "dishwasher": {
                    "start_after": "21:00",
                    "finish_by": "07:00",
                    "finish_next_day": True,
                }
            }
        }
    )
    items = advice(_evening_block(night))

    assert "dishwasher" in items
    assert items["dishwasher"]["kind"] == "dishwasher-planned"
    start, end = window(items["dishwasher"])
    assert start >= local(TODAY, 21, 30)
    assert end <= local(TODAY + timedelta(days=1), 7)
    # the cheap early-morning prices are used: the run sits after midnight
    assert start >= local(TODAY + timedelta(days=1), 0)


def test_without_the_night_habit_the_dishwasher_is_not_offered_in_the_evening() -> None:
    # The default dishwasher must be ready by 18:00 today, which at 21:30 is over.
    assert "dishwasher" not in advice(_evening_block(None))


def _night_cheap(start: datetime) -> float:
    return 0.10 if start.hour < 6 else 0.30


def _quiet_block(
    settings: PlanningSettings | None, now: datetime, pv: Record | None = None
) -> Record:
    tomorrow = TODAY + timedelta(days=1)
    cache = market_known(
        state(
            *quarters(TODAY, _night_cheap),
            *quarters(tomorrow, _night_cheap),
            fetched_at=now - timedelta(minutes=5),
        )
    )
    return household_block(cache, now, AMS, production=pv, settings=settings)


@pytest.mark.parametrize(
    "settings",
    [
        None,  # no planning file
        parse_settings({"appliances": {"washer": {"finish_by": "22:00"}}}),  # "any"
        parse_settings({"appliances": {"washer": {"start_after": "17:00"}}}),  # evening
    ],
    ids=["no-planning-file", "does-not-matter", "evening"],
)
def test_the_washing_machine_is_never_planned_for_the_night(
    settings: PlanningSettings | None,
) -> None:
    for now in (local(TODAY, 21, 20), local(TODAY, 4, 50)):
        for pv in (None, production(sun(11, 15), day=TODAY)):
            washer = advice(_quiet_block(settings, now, pv)).get("washer")
            assert washer is not None
            params = washer["params"]
            assert isinstance(params, dict)
            for key in ("startAt", "tomorrowStartAt"):
                if key in params:
                    assert datetime.fromisoformat(params[key]).hour >= 7, (now, key)


def test_a_household_that_chose_the_night_for_the_washer_gets_it() -> None:
    night = parse_settings(
        {
            "appliances": {
                "washer": {
                    "start_after": "21:00",
                    "finish_by": "07:00",
                    "finish_next_day": True,
                }
            }
        }
    )
    washer = advice(_quiet_block(night, local(TODAY, 21, 20), production(sun(11, 15))))[
        "washer"
    ]
    start, _ = window(washer)
    assert start >= local(TODAY + timedelta(days=1), 0)


def _flag(block: Record, appliance: str) -> object:
    params = advice(block)[appliance]["params"]
    assert isinstance(params, dict)
    return params.get("daytimeOnly")


def test_a_wash_kept_out_of_a_cheaper_night_does_not_claim_the_cheapest_power() -> None:
    # Tomorrow's night is cheaper, but the wash starts at 07:00: the card must say
    # "cheapest by day", not "cheapest".
    block = _quiet_block(None, local(TODAY, 21, 20))
    assert advice(block)["washer"]["kind"] == "washer-postpone"
    assert _flag(block, "washer") is True


def test_with_flat_prices_there_is_nothing_to_qualify() -> None:
    cache = market_known(
        state(*quarters(TODAY, flat()), *quarters(TODAY + timedelta(days=1), flat()))
    )
    block = household_block(cache, local(TODAY, 21, 20), AMS)
    assert _flag(block, "washer") is None


def test_a_start_the_household_named_is_not_qualified() -> None:
    chosen = parse_settings({"appliances": {"washer": {"start_after": "17:00"}}})
    assert _flag(_quiet_block(chosen, local(TODAY, 21, 20)), "washer") is None


def test_a_planned_run_kept_out_of_a_cheaper_night_is_qualified_too() -> None:
    # 04:50: the cheap quarters before 06:00 are still ahead but off limits.
    block = _quiet_block(
        dryer_and_robot(), local(TODAY, 4, 50), production(sun(11, 15))
    )
    items = advice(block)
    assert datetime.fromisoformat(items["dryer"]["params"]["startAt"]).hour >= 7  # type: ignore[index]
    assert _flag(block, "dryer") is True


def test_a_night_run_does_not_keep_the_price_only_deadline_of_the_baseline() -> None:
    """The baseline says "ready before 18:00"; the household's night habit overrides it."""
    day = date(2026, 12, 16)
    block = night_household(
        day, True, lambda t: 0.10 if 2 <= t.hour < 5 and t.day == 17 else 0.30
    )
    item = advice(block)["dishwasher"]
    params = item["params"]
    assert isinstance(params, dict)

    assert params["readyBefore"] == "07:00"
    assert params["readyBeforeDay"] == "tomorrow"
    assert params["beforeDinner"] is False


HABITS: dict[str, dict[str, object]] = {
    "default": {},
    "daytime": {"start_after": "09:00", "finish_by": "17:00"},
    "evening": {"start_after": "19:00", "finish_by": "23:30"},
    "night": {"start_after": "21:00", "finish_by": "07:00", "finish_next_day": True},
    "fixed": {"start_after": "13:00", "finish_by": "15:45"},
}


@pytest.mark.parametrize("habit", HABITS)
@pytest.mark.parametrize("hour", [8, 14, 20])
@pytest.mark.parametrize("tomorrow", [False, True])
def test_every_planned_state_describes_the_same_run(
    habit: str, hour: int, tomorrow: bool
) -> None:
    """Title kind, start, end, deadline and "now" all come from the one planned run."""
    now = local(TODAY, hour)
    settings = parse_settings(
        {"appliances": {"dishwasher": HABITS[habit], "washer": {}, "dryer": {}}}
    )

    def prices(t: datetime) -> float:
        return 0.12 if 11 <= t.hour < 15 or 2 <= t.hour < 5 else 0.33

    tariffs = quarters(TODAY, prices)
    if tomorrow:
        tariffs += quarters(TODAY + timedelta(days=1), prices)
    cache = market_known(state(*tariffs, fetched_at=now - timedelta(minutes=5)))
    block = household_block(
        cache,
        now.astimezone(UTC),
        AMS,
        production=production(sun(9, 15), day=TODAY),
        settings=settings,
    )
    durations = {spec.id: spec.duration for spec in settings.enabled()}

    for item in advice(block).values():
        params = item["params"]
        assert isinstance(params, dict)
        if "startAt" not in params or "finishAt" not in params:
            continue
        start, end = window(item)
        kind = str(item["kind"])
        appliance = str(item["id"])
        if appliance in durations and not kind.endswith("postpone"):
            assert end - start == durations[appliance], (appliance, kind)
        if kind.endswith("-anytime"):
            # "kan nu aan" is only true when the run starts now.
            assert start <= now + timedelta(minutes=15), (appliance, kind, start)
        if appliance == "dishwasher":
            ready = time.fromisoformat(str(params["readyBefore"]))
            day = TODAY + timedelta(
                days=1 if params.get("readyBeforeDay") == "tomorrow" else 0
            )
            if params.get("beforeDinner") is not False:
                assert end <= datetime.combine(day, ready, AMS), (habit, kind, end)


def _window_limited(prices: Callable[[datetime], float], habit: str) -> object:
    now = local(TODAY, 14)
    settings = parse_settings({"appliances": {"dishwasher": HABITS[habit]}})
    cache = market_known(
        state(
            *quarters(TODAY, prices),
            *quarters(TODAY + timedelta(days=1), prices),
            fetched_at=now - timedelta(minutes=5),
        )
    )
    block = household_block(
        cache,
        now.astimezone(UTC),
        AMS,
        production=production(sun(9, 15)),
        settings=settings,
    )
    params = advice(block)["dishwasher"]["params"]
    assert isinstance(params, dict)
    return params.get("windowLimited")


def test_a_run_inside_a_habit_window_is_not_called_the_cheapest_power_overall() -> None:
    cheap_midday = lambda t: 0.12 if 11 <= t.hour < 15 else 0.33  # noqa: E731

    assert _window_limited(cheap_midday, "evening") is True
    assert _window_limited(cheap_midday, "night") is True


def test_a_run_that_is_the_cheapest_of_the_shown_period_carries_no_limit() -> None:
    cheap_evening = lambda t: 0.12 if t.hour >= 19 else 0.33  # noqa: E731

    assert _window_limited(cheap_evening, "evening") is None
    assert _window_limited(flat(), "night") is None
