"""Identity and measurement rules for capability discovery."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from math import isfinite


def _validate_name(value: str) -> None:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("Names must be nonempty and have no surrounding whitespace")


@dataclass(frozen=True)
class IntegrationId:
    name: str

    def __post_init__(self) -> None:
        _validate_name(self.name)


@dataclass(frozen=True)
class DeviceId:
    integration: IntegrationId
    local_id: str

    def __post_init__(self) -> None:
        _validate_name(self.local_id)


@dataclass(frozen=True)
class CapabilityId:
    device: DeviceId
    local_id: str

    def __post_init__(self) -> None:
        _validate_name(self.local_id)


@dataclass(frozen=True)
class Location:
    name: str

    def __post_init__(self) -> None:
        _validate_name(self.name)


class CapabilityType(Enum):
    TEMPERATURE = "temperature"
    RELATIVE_HUMIDITY = "relative humidity"


class Unit(Enum):
    CELSIUS = "°C"
    PERCENT = "%"


class Availability(Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


_UNITS = {
    CapabilityType.TEMPERATURE: Unit.CELSIUS,
    CapabilityType.RELATIVE_HUMIDITY: Unit.PERCENT,
}


@dataclass(frozen=True)
class Observation:
    source: CapabilityId
    kind: CapabilityType
    value: float
    unit: Unit
    observed_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.source, CapabilityId):
            raise ValueError("An observation requires a capability identity")
        if (
            not isinstance(self.kind, CapabilityType)
            or self.unit is not _UNITS[self.kind]
        ):
            raise ValueError("The unit must match the capability type")
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError("An observation requires a numeric value")
        if isinstance(self.value, float) and not isfinite(self.value):
            raise ValueError("An observation requires a finite value")
        if self.kind is CapabilityType.TEMPERATURE and self.value < -273.15:
            raise ValueError("Temperature cannot be below absolute zero")
        if self.kind is CapabilityType.RELATIVE_HUMIDITY and not 0 <= self.value <= 100:
            raise ValueError("Relative humidity must be between 0 and 100 percent")
        if (
            not isinstance(self.observed_at, datetime)
            or self.observed_at.utcoffset() is None
        ):
            raise ValueError("An observation requires a timezone-aware timestamp")
        object.__setattr__(self, "observed_at", self.observed_at.astimezone(UTC))


@dataclass(frozen=True)
class CapabilityReading:
    availability: Availability
    observation: Observation | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.availability, Availability):
            raise ValueError("A reading requires an availability state")
        if self.observation is not None and (
            self.availability is not Availability.AVAILABLE
            or not isinstance(self.observation, Observation)
        ):
            raise ValueError("Only an available reading can carry an observation")
