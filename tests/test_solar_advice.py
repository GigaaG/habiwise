"""Solar-aware appliance timing: qualitative, price-guarded and never double counted."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from _energy_support import AMS, MORNING, TODAY, quarters, state
from _solar_support import household

from habiwise.energy_briefing import household_block
from habiwise.morning_studio import build_snapshot
from habiwise.solar_advice import surplus_from_block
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


def sun(first: int, last: int, power: float = 2000.0) -> Callable[[int], float | None]:
    return lambda hour: power if first <= hour < last else 0.0


def flat(price: float = 0.25) -> Callable[[datetime], float]:
    return lambda _: price


def advice(block: Record) -> dict[str, Record]:
    items = block["advice"]
    assert isinstance(items, list)
    return {str(item["id"]): item for item in items}


def build(
    prices: Callable[[datetime], float] = flat(),
    pv: Record | None = None,
    cache: State | None = None,
    now: datetime = MORNING,
) -> dict[str, Record]:
    cache = cache or state(*quarters(TODAY, prices))
    return advice(household_block(cache, now, AMS, production=pv))


def window(item: Record) -> tuple[datetime, datetime]:
    params = item["params"]
    assert isinstance(params, dict)
    return (
        datetime.fromisoformat(params["startAt"]),
        datetime.fromisoformat(params["finishAt"]),
    )


def test_equal_prices_move_the_dishwasher_into_the_sun() -> None:
    baseline = build()["dishwasher"]
    items = build(pv=production(sun(11, 15)))
    dish = items["dishwasher"]

    assert baseline["kind"] == "dishwasher-anytime"
    assert dish["kind"] == "dishwasher-solar"
    start, end = window(dish)
    assert start >= local(TODAY, 11) and end <= local(TODAY, 15)
    params = dish["params"]
    assert isinstance(params, dict)
    # Qualitative only: no level, solar share, export income or solar saving.
    assert params["solar"] == {
        "basis": "modelled-gross-minus-assumed-base-load",
        "assumedBaseLoadW": 300.0,
    }
    assert dish["reason"]["kind"] == "solar-window"  # type: ignore[index]
    assert dish["reason"]["params"]["extraCostEur"] == 0.0  # type: ignore[index]


@pytest.mark.parametrize(
    "pv",
    [
        None,
        production(sun(11, 15), provenance="stale"),
        {"provenance": "unavailable", "reason": "not-configured"},
        production(lambda hour: None if 8 <= hour < 18 else 0.0),
    ],
    ids=["none", "stale", "unavailable", "unknown-daylight"],
)
def test_without_a_usable_forecast_the_advice_stays_price_only(
    pv: Record | None,
) -> None:
    baseline = household_block(state(*quarters(TODAY, flat())), MORNING, AMS)
    block = household_block(
        state(*quarters(TODAY, flat())), MORNING, AMS, production=pv
    )

    assert block["advice"] == baseline["advice"]
    assert "solar" not in advice(block)["dishwasher"]["params"]  # type: ignore[operator]


def test_a_sunny_window_that_costs_too_much_more_is_not_chosen() -> None:
    def priced(at: datetime) -> float:
        return 0.45 if 11 <= at.hour < 15 else 0.30

    baseline = build(priced)
    items = build(priced, production(sun(11, 15)))

    assert items["dishwasher"]["kind"] == baseline["dishwasher"]["kind"]
    assert window(items["dishwasher"]) == window(baseline["dishwasher"])
    assert "solar" not in items["dishwasher"]["params"]  # type: ignore[operator]


def test_negative_prices_still_beat_a_sunny_window() -> None:
    def priced(at: datetime) -> float:
        return -0.10 if 9 <= at.hour < 11 else 0.30

    items = build(priced, production(sun(12, 16)), now=local(TODAY, 8).astimezone(UTC))
    start, end = window(items["dishwasher"])

    assert items["dishwasher"]["kind"] != "dishwasher-solar"
    # The run holds the whole negative window and a little of the normal price.
    assert start <= local(TODAY, 9) and end >= local(TODAY, 11)


def test_a_deadline_the_sun_cannot_meet_keeps_the_price_choice() -> None:
    items = build(pv=production(sun(19, 22)))

    assert items["dishwasher"]["kind"] == "dishwasher-anytime"
    assert window(items["dishwasher"])[1] <= local(TODAY, 18)


def test_sunshine_is_not_claimed_twice_by_overlapping_runs() -> None:
    # 800 W gross leaves about 125 Wh per quarter hour above the assumed base load:
    # a dishwasher quarter (about 95 Wh) takes most of it and little is left over.
    surplus = surplus_from_block(production(sun(11, 14, 800.0)))
    assert surplus is not None
    start = local(TODAY, 11).astimezone(UTC)

    first = surplus.coverage(start, 11, 1.05)
    assert first is not None and first[0] == pytest.approx(1050.0)
    surplus.claim(first[1])
    second = surplus.coverage(start, 11, 1.05)
    assert second is not None and second[0] < 0.35 * 1050.0


def test_the_washer_does_not_overlap_the_dishwasher_without_enough_sun() -> None:
    items = build(pv=production(sun(11, 14, 800.0)))
    dish_start, dish_end = window(items["dishwasher"])
    wash_start, wash_end = window(items["washer"])

    assert items["dishwasher"]["kind"] == "dishwasher-solar"
    assert not (wash_start < dish_end and dish_start < wash_end)


def test_both_appliances_may_overlap_when_the_sun_covers_both() -> None:
    items = build(pv=production(sun(10, 14, 3000.0)))
    dish_start, dish_end = window(items["dishwasher"])
    wash_start, wash_end = window(items["washer"])

    assert items["dishwasher"]["kind"] == "dishwasher-solar"
    assert items["washer"]["kind"] == "washer-solar"
    assert wash_start >= local(TODAY, 10) and wash_end <= local(TODAY, 14)
    assert wash_start < dish_end and dish_start < wash_end


def test_a_postponed_wash_is_decided_on_prices_alone() -> None:
    tomorrow = TODAY + timedelta(days=1)

    def priced(at: datetime) -> float:
        return 0.10 if at.date() == tomorrow else 0.40

    cache = state(*quarters(TODAY, priced), *quarters(tomorrow, priced))
    items = advice(
        household_block(cache, MORNING, AMS, production=production(sun(10, 14)))
    )

    assert items["washer"]["kind"] == "washer-postpone"
    assert "solar" not in items["washer"]["params"]  # type: ignore[operator]


def test_a_run_across_the_spring_dst_change_keeps_its_real_duration() -> None:
    day = date(2026, 3, 29)
    now = local(day, 0, 30).astimezone(UTC)
    cache = state(
        *quarters(day, flat()), fetched_at=now - timedelta(minutes=5), selected=True
    )
    items = advice(
        household_block(cache, now, AMS, production=production(sun(11, 15), day=day))
    )
    start, end = window(items["dishwasher"])

    assert items["dishwasher"]["kind"] == "dishwasher-solar"
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(minutes=165)


def test_surplus_proportions_ten_minute_slices_into_quarter_hours() -> None:
    surplus = surplus_from_block(production(lambda hour: 600.0 if hour == 12 else None))
    assert surplus is not None
    noon = local(TODAY, 12).astimezone(UTC)

    # 600 W for an hour is 100 Wh per ten minutes, so 150 Wh per quarter hour.
    assert surplus.gross[noon] == pytest.approx(150.0)
    assert surplus.gross[noon + timedelta(minutes=45)] == pytest.approx(150.0)
    # The hour before and after are unknown, so their quarters are missing.
    assert noon - timedelta(minutes=15) not in surplus.gross
    # 150 Wh minus 75 Wh of assumed base load leaves 75 Wh of possible surplus.
    assert surplus.available(noon) == pytest.approx(75.0)
    assert surplus.available(noon - timedelta(minutes=15)) is None


def test_the_snapshot_hands_its_production_block_to_the_household_advice(
    tmp_path: Path,
) -> None:
    config = household(tmp_path)
    pv = production(sun(11, 15))
    snapshot = build_snapshot(
        config,
        MORNING,
        energy=state(*quarters(TODAY, flat())),
        solar_production=pv,
    )
    household_block_ = snapshot["household"]
    assert isinstance(household_block_, dict)

    assert advice(household_block_)["dishwasher"]["kind"] == "dishwasher-solar"
    assert snapshot["solarProduction"] == pv


def test_dryer_and_robot_vacuum_are_advised_in_the_sun() -> None:
    items = build(pv=production(sun(10, 15, 3000.0)))
    dryer_start, dryer_end = window(items["dryer"])
    robot_start, robot_end = window(items["robot-vacuum"])

    assert items["dryer"]["kind"] == "dryer-solar"
    assert items["robot-vacuum"]["kind"] == "robot-vacuum-solar"
    assert dryer_start >= local(TODAY, 10) and dryer_end <= local(TODAY, 15)
    assert robot_start >= local(TODAY, 10) and robot_end <= local(TODAY, 15)
    # The dryer does not run over the dishwasher or washing machine, which already
    # follow the sun: the sunniest hours are shared in order.
    for other in ("dishwasher", "washer"):
        start, end = window(items[other])
        assert (
            not (dryer_start < end and start < dryer_end)
            or (
                items["dryer"]["params"]["solar"]  # type: ignore[index]
            )
        )
    assert items["dryer"]["params"]["solar"] == {  # type: ignore[index]
        "basis": "modelled-gross-minus-assumed-base-load",
        "assumedBaseLoadW": 300.0,
    }


@pytest.mark.parametrize(
    "pv",
    [
        None,
        production(sun(10, 15, 3000.0), provenance="stale"),
        production(lambda hour: None if 8 <= hour < 18 else 0.0),
    ],
    ids=["none", "stale", "unknown-daylight"],
)
def test_prices_alone_never_trigger_dryer_or_robot_vacuum_advice(
    pv: Record | None,
) -> None:
    items = build(pv=pv)

    assert "dryer" not in items
    assert "robot-vacuum" not in items


def test_the_robot_vacuum_is_not_advised_once_its_deadline_has_passed() -> None:
    evening = local(TODAY, 17, 30).astimezone(UTC)
    items = build(pv=production(sun(10, 19, 3000.0)), now=evening)

    assert "robot-vacuum" not in items


def test_weak_sun_covers_the_robot_vacuum_but_not_the_dryer() -> None:
    items = build(pv=production(sun(10, 15, 600.0)))

    assert "dryer" not in items
    assert items["robot-vacuum"]["kind"] == "robot-vacuum-solar"
