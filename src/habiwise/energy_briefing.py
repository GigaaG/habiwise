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
from habiwise.planned_advice import apply_plan
from habiwise.planning_settings import QUIET_START, PlanningSettings, default_settings
from habiwise.solar_advice import production_w_from_block
from habiwise.zonneplan_cache import TOMORROW_FROM_HOUR, ClockError, State, is_due

SECTION = "electricity_tariffs"
STEP = timedelta(minutes=15)
DISHWASHER_SAVING_EUR = 0.05
WASHER_SAVING_EUR = 0.20
WASHER_SAVING_SHARE = 0.30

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
    settings: PlanningSettings | None = None,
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
    washer = next(
        (a for a in (settings or default_settings()).appliances if a.id == "washer"),
        None,
    )
    advice = appliance_advice(
        prices,
        now,
        timezone,
        tomorrow_status=tomorrow_status,
        washer_from=(
            washer.start_after if washer and washer.start_after else QUIET_START
        ),
    )
    production_w = production_w_from_block(production)
    if production_w is not None:
        # A fresh production forecast: plan the appliances together (see planned_advice).
        advice, summary = apply_plan(
            advice,
            buy=_slots(prices),
            market=_market_slots(prices),
            now=now,
            earliest=_ceil(now),
            timezone=timezone,
            production_w=production_w,
            settings=settings or default_settings(),
        )
        block["planning"] = summary
    block["advice"] = advice
    return block


def appliance_advice(
    prices: Sequence[TariffInterval],
    now: datetime,
    timezone: tzinfo,
    *,
    tomorrow_status: str,
    washer_from: time = QUIET_START,
) -> list[Record]:
    """Dishwasher and washing machine starts from published prices only.

    The washing machine never starts before `washer_from` (7:00 unless the
    household names a start), neither today nor tomorrow.
    """
    slots = _slots(prices)
    local = now.astimezone(timezone)
    earliest = _ceil(now)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(), timezone)
    advice: list[Record] = []

    dinner = datetime.combine(local.date(), DISHWASHER.finish_by, timezone)
    before_dinner = _cheapest(slots, DISHWASHER, earliest, dinner)
    dish = before_dinner or _cheapest(slots, DISHWASHER, earliest, midnight)
    dish_window = None
    if dish is not None:
        dish_window = (dish.start, dish.end(DISHWASHER))
        now_run = _cost(slots, DISHWASHER, earliest)
        savings = 0.0 if now_run is None else now_run - dish.cost
        delay = savings >= DISHWASHER_SAVING_EUR
        advice.append(
            {
                "id": "dishwasher",
                "kind": "dishwasher-delay" if delay else "dishwasher-anytime",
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
                },
                "reason": {"kind": "published-tariffs", "params": {}},
            }
        )

    finish = datetime.combine(local.date(), WASHER.finish_by, timezone)
    washer_earliest = max(
        earliest, datetime.combine(local.date(), washer_from, timezone)
    )
    today = _cheapest(slots, WASHER, washer_earliest, finish, avoid=dish_window) or (
        _cheapest(slots, WASHER, washer_earliest, finish)
    )
    later = None
    any_later = None
    if tomorrow_status == "published":
        tomorrow = local.date() + timedelta(days=1)
        start = datetime.combine(tomorrow, washer_from, timezone)
        tomorrow_finish = datetime.combine(tomorrow, WASHER.finish_by, timezone)
        later = _cheapest(slots, WASHER, start, tomorrow_finish)
        any_later = _cheapest(slots, WASHER, midnight, tomorrow_finish)
    if today is None and later is None:
        return advice
    params: Record = {"tomorrowStatus": tomorrow_status}
    # Quiet hours keep the wash out of the night. Say so when the night was cheaper, so
    # that the card never calls the chosen start "the cheapest" when it is not.
    any_today = _cheapest(slots, WASHER, earliest, finish, avoid=dish_window) or (
        _cheapest(slots, WASHER, earliest, finish)
    )
    if washer_from == QUIET_START and any(
        run is not None and free is not None and free.cost < run.cost - 0.005
        for run, free in ((today, any_today), (later, any_later))
    ):
        params["daytimeOnly"] = True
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
    advice.append(
        {
            "id": "washer",
            "kind": "washer-postpone" if postpone else "washer-today",
            "tone": "info" if postpone else "good",
            "certainty": "known",
            "params": params,
            "reason": {
                "kind": "published-tariffs" if postpone else "small-benefit",
                "params": {"tomorrowStatus": tomorrow_status},
            },
        }
    )
    return advice


def _cheapest(
    slots: Slots,
    appliance: Appliance,
    earliest: datetime,
    finish_by: datetime,
    *,
    avoid: tuple[datetime, datetime] | None = None,
) -> _Run | None:
    best = None
    # Step in UTC so that daylight saving transitions keep real durations.
    start = earliest.astimezone(UTC)
    while start + appliance.duration <= finish_by:
        end = start + appliance.duration
        overlaps = avoid is not None and start < avoid[1] and end > avoid[0]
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


def _market_slots(prices: Sequence[TariffInterval]) -> Slots | None:
    """The price before tax of each quarter hour, when the provider gives it."""
    slots: Slots = {}
    for tariff in prices:
        value = tariff.price_excluding_tax
        if value is None:
            continue
        instant = _ceil(tariff.start)
        while instant + STEP <= tariff.end:
            slots[instant] = float(value)
            instant += STEP
    return slots or None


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
