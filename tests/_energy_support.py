"""Fictional quarter-hour electricity prices in a cached Zonneplan state."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from habiwise.energy import Commodity, TariffInterval, Unit
from habiwise.zonneplan_cache import Section, Selection, State

AMS = ZoneInfo("Europe/Amsterdam")
TODAY = date(2026, 12, 16)
# 08:00 in Amsterdam, before tomorrow's prices are published.
MORNING = datetime(2026, 12, 16, 7, 0, tzinfo=UTC)
SELECTION = Selection("00000000-0000-4000-8000-0000000000a1", None, None, None, False)


def winter(local: datetime) -> float:
    """Cheap at night and around 13:00, expensive in the evening peak."""
    hour = local.hour
    if 12 <= hour < 15:
        return 0.18
    if 17 <= hour < 20:
        return 0.40
    return 0.30


def quarters(
    day: date, price: Callable[[datetime], float] = winter, count: int = 96
) -> tuple[TariffInterval, ...]:
    start = datetime.combine(day, time(), AMS).astimezone(UTC)
    intervals = []
    for index in range(count):
        begin = start + index * timedelta(minutes=15)
        value = Decimal(str(price(begin.astimezone(AMS))))
        intervals.append(
            TariffInterval(
                Commodity.ELECTRICITY,
                begin,
                begin + timedelta(minutes=15),
                "EUR",
                Unit.KILOWATT_HOUR,
                value,
                None,
            )
        )
    return tuple(intervals)


def state(
    *tariffs: TariffInterval, fetched_at: datetime = MORNING, selected: bool = True
) -> State:
    return State(
        SELECTION if selected else None,
        {"electricity_tariffs": Section(fetched_at, tariffs=tariffs)},
    )
