"""Provider-independent energy readings, tariffs and sustainability intervals.

These records carry explicit units, currency and timezone-aware boundaries. A
value that a provider did not supply is absent, never zero. They are separate
from the weather observation models: interval-based energy data is not a
temperature or humidity observation.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum


class Quantity(Enum):
    NET_POWER = "net power"
    ELECTRICITY_IMPORTED = "electricity imported"
    ELECTRICITY_EXPORTED = "electricity exported"
    GAS_CONSUMED = "gas consumed"
    ELECTRICITY_COST = "electricity cost"
    GAS_COST = "gas cost"


class Unit(Enum):
    WATT = "W"
    KILOWATT_HOUR = "kWh"
    CUBIC_METER = "m³"
    EURO = "EUR"


class Commodity(Enum):
    ELECTRICITY = "electricity"
    GAS = "gas"


_UNITS = {
    Quantity.NET_POWER: Unit.WATT,
    Quantity.ELECTRICITY_IMPORTED: Unit.KILOWATT_HOUR,
    Quantity.ELECTRICITY_EXPORTED: Unit.KILOWATT_HOUR,
    Quantity.GAS_CONSUMED: Unit.CUBIC_METER,
    Quantity.ELECTRICITY_COST: Unit.EURO,
    Quantity.GAS_COST: Unit.EURO,
}
_COSTS = (Quantity.ELECTRICITY_COST, Quantity.GAS_COST)


def _aware_utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} requires a timezone-aware timestamp")
    return value.astimezone(UTC)


def _finite(value: Decimal, name: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"{name} requires a finite decimal value")


@dataclass(frozen=True, slots=True)
class EnergyReading:
    """One meter quantity: an instant (`measured_at`) or a period total.

    A period total has an explicit `period_start` and `period_end`. Costs state
    whether tax is included. Readings of different periods overlap and must not
    be added together.
    """

    quantity: Quantity
    value: Decimal
    unit: Unit
    measured_at: datetime | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    tax_included: bool | None = None

    def __post_init__(self) -> None:
        if self.unit is not _UNITS[self.quantity]:
            raise ValueError("The unit must match the quantity")
        _finite(self.value, "A reading")
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("A period needs both a start and an end")
        if self.measured_at is not None:
            object.__setattr__(
                self, "measured_at", _aware_utc(self.measured_at, "A reading")
            )
        if self.period_start is not None and self.period_end is not None:
            start = _aware_utc(self.period_start, "A period")
            end = _aware_utc(self.period_end, "A period")
            if end <= start:
                raise ValueError("A period must end after it starts")
            object.__setattr__(self, "period_start", start)
            object.__setattr__(self, "period_end", end)
        if (self.measured_at is None) == (self.period_start is None):
            raise ValueError("A reading is either an instant or a period total")
        if (self.quantity in _COSTS) != (self.tax_included is not None):
            raise ValueError("Only a cost states whether tax is included")


@dataclass(frozen=True, slots=True)
class TariffInterval:
    """A price per unit that applies from `start` up to, not including, `end`."""

    commodity: Commodity
    start: datetime
    end: datetime
    currency: str
    unit: Unit  # the quantity the price applies to: kWh or m³
    price_including_tax: Decimal | None
    price_excluding_tax: Decimal | None

    def __post_init__(self) -> None:
        start = _aware_utc(self.start, "A tariff")
        end = _aware_utc(self.end, "A tariff")
        if end <= start:
            raise ValueError("A tariff interval must end after it starts")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        if not self.currency:
            raise ValueError("A tariff requires a currency")
        if self.unit not in (Unit.KILOWATT_HOUR, Unit.CUBIC_METER):
            raise ValueError("A tariff is a price per kWh or per m³")
        prices = (self.price_including_tax, self.price_excluding_tax)
        if all(price is None for price in prices):
            raise ValueError("A tariff requires at least one price")
        for price in prices:
            if price is not None:
                _finite(price, "A tariff")

    def covers(self, instant: datetime) -> bool:
        return self.start <= instant < self.end


@dataclass(frozen=True, slots=True)
class SustainabilityInterval:
    """A provider-reported sustainability score for an interval.

    The score keeps the provider's unit and source. It is not a verified carbon
    intensity measurement.
    """

    start: datetime
    end: datetime
    value: Decimal
    unit: str
    source: str

    def __post_init__(self) -> None:
        start = _aware_utc(self.start, "A score")
        end = _aware_utc(self.end, "A score")
        if end <= start:
            raise ValueError("A score interval must end after it starts")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        _finite(self.value, "A score")
        if not self.unit or not self.source:
            raise ValueError("A score keeps its unit and source")
