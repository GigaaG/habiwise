"""Presentation-neutral electricity prices and appliance timing for briefings.

Reads only the cached Zonneplan snapshot that `python -m habiwise.zonneplan
refresh` maintains; nothing here makes a request. Prices are the provider's
published quarter-hour (or longer) intervals. Tomorrow's prices are used only
once they are cached: an unpublished tariff is never estimated or presented as
known.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal

from habiwise.energy import Commodity, TariffInterval, Unit
from habiwise.solar_advice import (
    ASSUMED_BASE_LOAD_W,
    BASIS,
    FULL_SHARE,
    GAIN_SHARE,
    Surplus,
    surplus_from_block,
)
from habiwise.zonneplan_cache import TOMORROW_FROM_HOUR, ClockError, State, is_due

SECTION = "electricity_tariffs"
STEP = timedelta(minutes=15)
DISHWASHER_SAVING_EUR = 0.05
WASHER_SAVING_EUR = 0.20
WASHER_SAVING_SHARE = 0.30
SOLAR_EXTRA_COST_EUR = 0.05
"""A sunnier window may cost at most this much more than the cheapest window."""

type Record = dict[str, object]
type Slots = dict[datetime, float]


@dataclass(frozen=True, slots=True)
class Appliance:
    """A fixed profile; energy is spread evenly over a run of whole quarters."""

    energy_kwh: float
    duration: timedelta
    finish_by: time


DISHWASHER = Appliance(1.05, timedelta(minutes=165), time(18, 0))
"""Runs daily; finishing before dinner is preferred but not required."""
WASHER = Appliance(1.4, timedelta(minutes=120), time(22, 0))
"""May wait until tomorrow when tomorrow's published prices make it worth it."""
DRYER = Appliance(2.0, timedelta(minutes=120), time(22, 0))
"""ASSUMPTION (not measured): a heat-pump dryer cycle. Advised only in the sun."""
ROBOT_VACUUM = Appliance(0.05, timedelta(minutes=60), time(17, 0))
"""ASSUMPTION (not measured): one cleaning round. Advised only in the sun."""

type Window = tuple[datetime, datetime]


@dataclass(frozen=True, slots=True)
class _Run:
    start: datetime
    cost: float

    def end(self, appliance: Appliance) -> datetime:
        return self.start + appliance.duration


def household_block(
    state: State | None,
    now: datetime,
    timezone: tzinfo,
    *,
    missing: str = "no-cache",
    production: Mapping[str, object] | None = None,
) -> Record:
    """Describe today's and tomorrow's cached prices and appliance advice at `now`."""
    if state is None:
        return {"provenance": "unavailable", "reason": missing}
    if state.selection is None:
        return {"provenance": "unavailable", "reason": "not-selected"}
    section = state.sections.get(SECTION)
    if section is None:
        return {"provenance": "unavailable", "reason": "no-cache"}
    try:
        stale = is_due(SECTION, section, now, honor_gap=False)
    except ClockError:
        return {"provenance": "unavailable", "reason": "clock-before-cache"}
    prices = _prices(section.tariffs)
    if not any(interval.covers(now) for interval in prices):
        return {
            "provenance": "unavailable",
            "reason": "no-current-prices",
            "fetchedAt": _instant(section.fetched_at, timezone),
        }
    today = now.astimezone(timezone).date()
    tomorrow = today + timedelta(days=1)
    tomorrow_prices = _day(prices, tomorrow, timezone)
    if _covers_day(tomorrow_prices, tomorrow, timezone):
        tomorrow_status = "published"
    else:
        # A stale cache may simply not have fetched tomorrow's prices yet.
        tomorrow_status = "unknown" if stale else "not-published"
        tomorrow_prices = []
    block: Record = {
        "provenance": "stale" if stale else "real",
        "source": {"provider": "Zonneplan", "section": SECTION},
        "fetchedAt": _instant(section.fetched_at, timezone),
        "currency": "EUR",
        "unit": "kWh",
        "taxIncluded": all(p.price_including_tax is not None for p in prices),
        "validUntil": _instant(_known_until(prices, now), timezone),
        "tariffs": {
            "today": {
                "date": today.isoformat(),
                "intervals": _intervals(_day(prices, today, timezone), timezone),
            },
            "tomorrow": {
                "date": tomorrow.isoformat(),
                "status": tomorrow_status,
                # From here on, a missing tomorrow may simply not be fetched yet.
                "expectedFrom": _instant(
                    datetime.combine(today, time(TOMORROW_FROM_HOUR), timezone),
                    timezone,
                ),
                "intervals": _intervals(tomorrow_prices, timezone),
            },
        },
    }
    block["advice"] = appliance_advice(
        prices,
        now,
        timezone,
        tomorrow_status=tomorrow_status,
        surplus=surplus_from_block(production),
    )
    return block


def appliance_advice(
    prices: Sequence[TariffInterval],
    now: datetime,
    timezone: tzinfo,
    *,
    tomorrow_status: str,
    surplus: Surplus | None = None,
) -> list[Record]:
    """Dishwasher and washing machine starts from published prices.

    With a fresh solar production block (`surplus`), a window with clearly more
    possible solar surplus replaces the cheapest one only if it costs at most
    `SOLAR_EXTRA_COST_EUR` more. Without one the advice is price-only.
    """
    slots = _slots(prices)
    local = now.astimezone(timezone)
    earliest = _ceil(now)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(), timezone)
    advice: list[Record] = []

    dinner = datetime.combine(local.date(), DISHWASHER.finish_by, timezone)
    before_dinner = _cheapest(slots, DISHWASHER, earliest, dinner)
    dish = before_dinner or _cheapest(slots, DISHWASHER, earliest, midnight)
    taken: list[Window] = []
    if dish is not None:
        cheapest_dish = dish
        dish_solar: _Solar | None = None
        if surplus is not None:
            dish_solar = _sunnier(
                slots,
                DISHWASHER,
                earliest,
                dinner if before_dinner is not None else midnight,
                surplus,
                dish,
            )
            dish = dish_solar.run
            if dish_solar.used is not None:
                surplus.claim(dish_solar.used)
        taken.append((dish.start, dish.end(DISHWASHER)))
        now_run = _cost(slots, DISHWASHER, earliest)
        savings = 0.0 if now_run is None else now_run - dish.cost
        delay = savings >= DISHWASHER_SAVING_EUR
        changed = dish_solar is not None and dish_solar.changed
        advice.append(
            {
                "id": "dishwasher",
                "kind": (
                    "dishwasher-solar"
                    if changed
                    else "dishwasher-delay"
                    if delay
                    else "dishwasher-anytime"
                ),
                "tone": "good",
                "certainty": "known",
                "params": {
                    "startAt": _instant(dish.start, timezone),
                    "finishAt": _instant(dish.end(DISHWASHER), timezone),
                    "readyBefore": DISHWASHER.finish_by.strftime("%H:%M"),
                    "beforeDinner": before_dinner is not None,
                    "savingsEur": round(max(savings, 0.0), 2),
                    "costEur": round(dish.cost, 2),
                    "energyKwh": DISHWASHER.energy_kwh,
                }
                | _solar_params(dish_solar),
                "reason": _reason(dish_solar, cheapest_dish, dish, timezone),
            }
        )

    finish = datetime.combine(local.date(), WASHER.finish_by, timezone)
    today = _cheapest(slots, WASHER, earliest, finish, avoid=taken) or (
        _cheapest(slots, WASHER, earliest, finish)
    )
    cheapest_today = today
    washer_solar: _Solar | None = None
    if surplus is not None and today is not None:
        washer_solar = _sunnier(
            slots, WASHER, earliest, finish, surplus, today, avoid=taken
        )
        today = washer_solar.run
    later = None
    if tomorrow_status == "published":
        start = datetime.combine(local.date() + timedelta(days=1), time(), timezone)
        tomorrow_finish = datetime.combine(
            local.date() + timedelta(days=1), WASHER.finish_by, timezone
        )
        later = _cheapest(slots, WASHER, start, tomorrow_finish)
    if today is None and later is None:
        return advice + _sun_only(slots, earliest, local, timezone, surplus, taken)
    params: Record = {"tomorrowStatus": tomorrow_status}
    if today is not None:
        params |= {
            "startAt": _instant(today.start, timezone),
            "finishAt": _instant(today.end(WASHER), timezone),
        }
    benefit = None
    if today is not None and later is not None:
        benefit = today.cost - later.cost
        params["benefitEur"] = round(max(benefit, 0.0), 2)
    # The relative saving is only meaningful against a positive cost. A run
    # today that costs nothing, or earns money, is never postponed.
    postpone = later is not None and (
        today is None
        or (
            today.cost > 0
            and benefit is not None
            and benefit >= WASHER_SAVING_EUR
            and benefit / today.cost >= WASHER_SAVING_SHARE
        )
    )
    if postpone and later is not None:
        params |= {
            "tomorrowStartAt": _instant(later.start, timezone),
            "tomorrowFinishAt": _instant(later.end(WASHER), timezone),
        }
    reason: Record = {
        "kind": "published-tariffs" if postpone else "small-benefit",
        "params": {"tomorrowStatus": tomorrow_status},
    }
    kind = "washer-postpone" if postpone else "washer-today"
    if not postpone and washer_solar is not None:
        # Postponing is decided on prices alone; solar only shapes today's window.
        params |= _solar_params(washer_solar)
        if washer_solar.changed:
            assert cheapest_today is not None and today is not None
            kind = "washer-solar"
            reason = _reason(washer_solar, cheapest_today, today, timezone)
            reason["params"] |= {"tomorrowStatus": tomorrow_status}  # type: ignore[operator]
    advice.append(
        {
            "id": "washer",
            "kind": kind,
            "tone": "info" if postpone else "good",
            "certainty": "known",
            "params": params,
            "reason": reason,
        }
    )
    if not postpone and today is not None:
        taken.append((today.start, today.end(WASHER)))
        if washer_solar is not None and washer_solar.used is not None:
            surplus.claim(washer_solar.used)  # type: ignore[union-attr]
    return advice + _sun_only(slots, earliest, local, timezone, surplus, taken)


def _sun_only(
    slots: Slots,
    earliest: datetime,
    local: datetime,
    timezone: tzinfo,
    surplus: Surplus | None,
    taken: list[Window],
) -> list[Record]:
    """Dryer and robot vacuum: advised only where modelled solar surplus covers them.

    Without a usable production forecast, or without a window that is covered well
    enough, these appliances get no advice at all; prices alone never trigger it.
    """
    if surplus is None:
        return []
    advice: list[Record] = []
    for name, appliance, avoid in (
        ("dryer", DRYER, taken),
        ("robot-vacuum", ROBOT_VACUUM, []),
    ):
        finish = datetime.combine(local.date(), appliance.finish_by, timezone)
        found = _sunniest(slots, appliance, earliest, finish, surplus, avoid)
        if found is None:
            continue
        run, used, extra = found
        surplus.claim(used)
        if name == "dryer":
            taken.append((run.start, run.end(appliance)))
        advice.append(
            {
                "id": name,
                "kind": f"{name}-solar",
                "tone": "good",
                "certainty": "known",
                "params": {
                    "startAt": _instant(run.start, timezone),
                    "finishAt": _instant(run.end(appliance), timezone),
                    "readyBefore": appliance.finish_by.strftime("%H:%M"),
                    "costEur": round(run.cost, 2),
                    "energyKwh": appliance.energy_kwh,
                }
                | {"solar": {"basis": BASIS, "assumedBaseLoadW": ASSUMED_BASE_LOAD_W}},
                "reason": {"kind": "solar-window", "params": {"extraCostEur": extra}},
            }
        )
    return advice


def _sunniest(
    slots: Slots,
    appliance: Appliance,
    earliest: datetime,
    finish_by: datetime,
    surplus: Surplus,
    avoid: Sequence[Window],
) -> tuple[_Run, dict[datetime, float], float] | None:
    """The best covered window that costs at most `SOLAR_EXTRA_COST_EUR` over the cheapest."""
    quarters = appliance.duration // STEP
    total = appliance.energy_kwh * 1000
    cheapest = _cheapest(slots, appliance, earliest, finish_by)
    if cheapest is None:
        return None
    best: tuple[_Run, dict[datetime, float], float] | None = None
    best_covered = 0.0
    start = earliest.astimezone(UTC)
    while start + appliance.duration <= finish_by:
        end = start + appliance.duration
        cost = _cost(slots, appliance, start)
        found = surplus.coverage(start, quarters, appliance.energy_kwh)
        if cost is not None and found is not None:
            covered, used = found
            overlaps = any(start < w[1] and end > w[0] for w in avoid)
            if (
                cost <= cheapest.cost + SOLAR_EXTRA_COST_EUR
                and covered >= GAIN_SHARE * total
                and (not overlaps or covered >= FULL_SHARE * total)
                and (
                    best is None
                    or covered > best_covered + 1e-6
                    or (
                        abs(covered - best_covered) <= 1e-6
                        and cost < best[0].cost - 1e-9
                    )
                )
            ):
                best = (
                    _Run(start, cost),
                    used,
                    round(max(cost - cheapest.cost, 0.0), 2),
                )
                best_covered = covered
        start += STEP
    return best


@dataclass(frozen=True, slots=True)
class _Solar:
    run: _Run
    changed: bool
    used: dict[datetime, float] | None


def _sunnier(
    slots: Slots,
    appliance: Appliance,
    earliest: datetime,
    finish_by: datetime,
    surplus: Surplus,
    cheapest: _Run,
    *,
    avoid: Sequence[Window] = (),
) -> _Solar:
    """The window with the most covered energy among those not materially dearer.

    The cheapest run stays unless another one is covered by at least `GAIN_SHARE`
    of the run's energy more; an unknown production forecast never counts as help.
    """
    quarters = appliance.duration // STEP
    total = appliance.energy_kwh * 1000
    base = surplus.coverage(cheapest.start, quarters, appliance.energy_kwh)
    best = _Solar(cheapest, False, base[1] if base else None)
    base_covered = base[0] if base else 0.0
    best_covered = base_covered
    start = earliest.astimezone(UTC)
    while start + appliance.duration <= finish_by:
        end = start + appliance.duration
        cost = _cost(slots, appliance, start)
        if cost is not None and cost <= cheapest.cost + SOLAR_EXTRA_COST_EUR:
            found = surplus.coverage(start, quarters, appliance.energy_kwh)
            if found is not None:
                covered, used = found
                # Overlapping the other appliance is fine only when the sun covers both.
                overlaps = any(start < w[1] and end > w[0] for w in avoid)
                lifts = covered >= base_covered + GAIN_SHARE * total
                better = (
                    not best.changed
                    or covered > best_covered + 1e-6
                    or (
                        abs(covered - best_covered) <= 1e-6
                        and cost < best.run.cost - 1e-9
                    )
                )
                if lifts and better and (not overlaps or covered >= FULL_SHARE * total):
                    best = _Solar(_Run(start, cost), True, used)
                    best_covered = covered
        start += STEP
    return best


def _solar_params(solar: _Solar | None) -> Record:
    if solar is None or not solar.changed:
        return {}
    return {"solar": {"basis": BASIS, "assumedBaseLoadW": ASSUMED_BASE_LOAD_W}}


def _reason(
    solar: _Solar | None, cheapest: _Run, chosen: _Run, timezone: tzinfo
) -> Record:
    if solar is None or not solar.changed:
        return {"kind": "published-tariffs", "params": {}}
    return {
        "kind": "solar-window",
        "params": {
            "cheapestStartAt": _instant(cheapest.start, timezone),
            "extraCostEur": round(max(chosen.cost - cheapest.cost, 0.0), 2),
        },
    }


def _cheapest(
    slots: Slots,
    appliance: Appliance,
    earliest: datetime,
    finish_by: datetime,
    *,
    avoid: Sequence[Window] = (),
) -> _Run | None:
    best = None
    # Step in UTC so that daylight saving transitions keep real durations.
    start = earliest.astimezone(UTC)
    while start + appliance.duration <= finish_by:
        end = start + appliance.duration
        overlaps = any(start < w[1] and end > w[0] for w in avoid)
        cost = None if overlaps else _cost(slots, appliance, start)
        if cost is not None and (best is None or cost < best.cost - 1e-9):
            best = _Run(start, cost)
        start += STEP
    return best


def _cost(slots: Slots, appliance: Appliance, start: datetime) -> float | None:
    """The cost of one run, or None when a published price is missing."""
    quarters = appliance.duration // STEP
    per_quarter = appliance.energy_kwh / quarters
    total = 0.0
    for index in range(quarters):
        price = slots.get((start + index * STEP).astimezone(UTC))
        if price is None:
            return None
        total += price * per_quarter
    return total


def _slots(prices: Sequence[TariffInterval]) -> Slots:
    """The price of each quarter hour that a published interval fully covers."""
    slots: Slots = {}
    for tariff in prices:
        instant = _ceil(tariff.start)
        while instant + STEP <= tariff.end:
            slots[instant] = _price(tariff)
            instant += STEP
    return slots


def _prices(tariffs: Sequence[TariffInterval]) -> list[TariffInterval]:
    return sorted(
        (
            t
            for t in tariffs
            if t.commodity is Commodity.ELECTRICITY
            and t.unit is Unit.KILOWATT_HOUR
            and t.currency == "EUR"
        ),
        key=lambda t: t.start,
    )


def _price(tariff: TariffInterval) -> float:
    price = tariff.price_including_tax
    if price is None:
        price = tariff.price_excluding_tax
    assert isinstance(price, Decimal)
    return float(price)


def _day(
    prices: Sequence[TariffInterval], day: date, timezone: tzinfo
) -> list[TariffInterval]:
    return [p for p in prices if p.start.astimezone(timezone).date() == day]


def _covers_day(prices: Sequence[TariffInterval], day: date, timezone: tzinfo) -> bool:
    start = datetime.combine(day, time(), timezone).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), timezone).astimezone(UTC)
    instant = start
    while instant < end:
        if not any(p.covers(instant) for p in prices):
            return False
        instant += STEP
    return True


def _known_until(prices: Sequence[TariffInterval], now: datetime) -> datetime:
    until = now
    for price in prices:
        if price.start <= until < price.end:
            until = price.end
    return until


def _intervals(prices: Sequence[TariffInterval], timezone: tzinfo) -> list[Record]:
    return [
        {
            "start": _instant(p.start, timezone),
            "end": _instant(p.end, timezone),
            "price": round(_price(p), 5),
        }
        for p in prices
    ]


def _ceil(instant: datetime) -> datetime:
    instant = instant.astimezone(UTC)
    floor = instant.replace(
        minute=instant.minute - instant.minute % 15, second=0, microsecond=0
    )
    return floor if floor == instant else floor + STEP


def _instant(value: datetime, timezone: tzinfo) -> str:
    return value.astimezone(timezone).isoformat()
