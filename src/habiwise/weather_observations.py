"""Provider-neutral contracts for measurements from weather stations."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum, StrEnum
from math import isfinite

from habiwise.home import Coordinates
from habiwise.weather import WeatherVariable


class StationClassification(StrEnum):
    OFFICIAL = "official"
    COMMUNITY = "community"
    PERSONAL = "personal"
    UNKNOWN = "unknown"


class MetadataOrigin(StrEnum):
    REPORTED = "reported"
    INFERRED = "inferred"
    ABSENT = "absent"
    UNKNOWN = "unknown"


class ObservationVariable(Enum):
    """Observation quantities with units or meaning distinct from forecast variables."""

    PRECIPITATION_INTENSITY = "precipitation intensity", "mm/h"
    CUMULATIVE_PRECIPITATION = "cumulative precipitation", "mm"
    SOLAR_IRRADIANCE = "solar irradiance", "W/m²"

    _value_: tuple[str, str]

    @property
    def unit(self) -> str:
        return self.value[1]


type ObservedVariable = WeatherVariable | ObservationVariable
type ProviderQualityFlag = str | int | float | bool | None

_OFFSET_HOURS = r"[+-](?:[01][0-9]|2[0-3])"
_OFFSET_MINUTE_OR_SECOND = r"[0-5][0-9]"
_PROVIDER_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    rf"(?:\.[0-9]{{1,6}})?(?:Z|{_OFFSET_HOURS}:{_OFFSET_MINUTE_OR_SECOND})"
)
_ISO_OFFSET_AT_END = re.compile(
    rf"(?:Z|{_OFFSET_HOURS}(?:(?P<separator>:?){_OFFSET_MINUTE_OR_SECOND}"
    rf"(?:(?P=separator){_OFFSET_MINUTE_OR_SECOND})?)?(?:[.,][0-9]+)?)\Z"
)


class ObservationAggregation(StrEnum):
    INSTANT = "instant"
    MEAN = "interval mean"
    MAXIMUM = "interval maximum"
    MINIMUM = "interval minimum"
    SUM = "interval sum"
    RATE = "rate"
    CUMULATIVE = "cumulative"
    UNKNOWN = "unknown"


class ObservationQuality(StrEnum):
    VERIFIED = "verified"
    PROVISIONAL = "provisional"
    SUSPECT = "suspect"
    INVALID = "invalid"
    MISSING = "missing"
    UNKNOWN = "unknown"


def _finite_number(value: object, field: str) -> None:
    if type(value) is not int and (type(value) is not float or not isfinite(value)):
        raise ValueError(f"{field} must be a finite number.")


def _positive_duration(value: timedelta, field: str) -> None:
    if not isinstance(value, timedelta) or value <= timedelta(0):
        raise ValueError(f"{field} must be a positive duration.")


def _as_utc(instant: datetime, field: str) -> datetime:
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError(f"{field} must be a timezone-aware datetime.")
    return instant.astimezone(UTC)


def _parse_provider_timestamp(timestamp: object) -> datetime:
    """Parse the timestamp format shared by the station providers."""
    if not isinstance(timestamp, str) or not _PROVIDER_TIMESTAMP.fullmatch(timestamp):
        raise ValueError("Invalid provider timestamp.")
    return datetime.fromisoformat(timestamp).astimezone(UTC)


def _parse_aware_iso_timestamp(timestamp: str) -> datetime:
    """Parse an explicit offset after checking its components before normalization."""
    if not _ISO_OFFSET_AT_END.search(timestamp):
        raise ValueError("Invalid UTC offset.")
    return _as_utc(datetime.fromisoformat(timestamp), "timestamp")


@dataclass(frozen=True, slots=True)
class StationIdentity:
    provider: str
    station_id: str

    def __post_init__(self) -> None:
        for field in ("provider", "station_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be a non-blank string.")


@dataclass(frozen=True, slots=True)
class StationMetadata[T]:
    """An optional fact with its provenance or reason for being unavailable."""

    origin: MetadataOrigin = MetadataOrigin.UNKNOWN
    value: T | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.origin, MetadataOrigin):
            raise ValueError("Invalid metadata origin.")
        has_value = self.origin in (MetadataOrigin.REPORTED, MetadataOrigin.INFERRED)
        if has_value != (self.value is not None):
            raise ValueError("Only reported and inferred metadata carry a value.")


@dataclass(frozen=True, slots=True)
class WeatherStation:
    """Station identity, WGS84 position and available descriptive metadata."""

    identity: StationIdentity
    display_name: str
    coordinates: Coordinates
    classification: StationClassification = StationClassification.UNKNOWN
    elevation_m: StationMetadata[float] = StationMetadata()
    country_code: StationMetadata[str] = StationMetadata()
    region: StationMetadata[str] = StationMetadata()
    supported_variables: StationMetadata[frozenset[ObservedVariable]] = (
        StationMetadata()
    )
    reporting_interval: StationMetadata[timedelta] = StationMetadata()

    def __post_init__(self) -> None:
        if not isinstance(self.identity, StationIdentity):
            raise ValueError("identity must be a StationIdentity.")
        if not isinstance(self.display_name, str) or not self.display_name.strip():
            raise ValueError("display_name must be a non-blank string.")
        if not isinstance(self.coordinates, Coordinates):
            raise ValueError("coordinates must be WGS84 Coordinates.")
        if not isinstance(self.classification, StationClassification):
            raise ValueError("Invalid station classification.")
        object.__setattr__(
            self,
            "coordinates",
            Coordinates.parse(self.coordinates.latitude, self.coordinates.longitude),
        )
        if self.elevation_m.value is not None:
            _finite_number(self.elevation_m.value, "elevation_m")
        if self.reporting_interval.value is not None:
            _positive_duration(self.reporting_interval.value, "reporting_interval")
        for value in (self.country_code.value, self.region.value):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(
                    "Country and region metadata must be non-blank strings."
                )
        variables = self.supported_variables.value
        if variables is not None and (
            not isinstance(variables, frozenset)
            or any(
                not isinstance(item, (WeatherVariable, ObservationVariable))
                for item in variables
            )
        ):
            raise ValueError(
                "supported_variables must be a frozenset of observed variables."
            )


@dataclass(frozen=True, slots=True)
class MeasurementInterval:
    """Explicit measurement boundaries or duration, as established by the source."""

    start: datetime | None = None
    end: datetime | None = None
    duration: timedelta | None = None

    def __post_init__(self) -> None:
        start = (
            _as_utc(self.start, "interval start") if self.start is not None else None
        )
        end = _as_utc(self.end, "interval end") if self.end is not None else None
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        if start is None and end is None and self.duration is None:
            raise ValueError("An interval must have a boundary or known duration.")
        if self.duration is not None:
            _positive_duration(self.duration, "interval duration")
        if start is not None and end is not None:
            if end <= start:
                raise ValueError("Interval end must be after its start.")
            if self.duration is not None and self.duration != end - start:
                raise ValueError("Interval duration must match its boundaries.")


@dataclass(frozen=True, slots=True)
class WeatherObservation:
    """One station measurement in its variable's canonical unit."""

    station: StationIdentity
    variable: ObservedVariable
    value: int | float | None
    valid_at: datetime
    retrieved_at: datetime
    interval: MeasurementInterval | None = None
    aggregation: ObservationAggregation = ObservationAggregation.UNKNOWN
    quality: ObservationQuality = ObservationQuality.UNKNOWN
    provider_quality_flags: tuple[tuple[str, ProviderQualityFlag], ...] = ()

    @property
    def unit(self) -> str:
        return self.variable.unit

    def __post_init__(self) -> None:
        if not isinstance(self.station, StationIdentity):
            raise ValueError("station must be a StationIdentity.")
        if not isinstance(self.variable, (WeatherVariable, ObservationVariable)):
            raise ValueError("Invalid observed variable.")
        if not isinstance(self.aggregation, ObservationAggregation):
            raise ValueError("Invalid observation aggregation.")
        if not isinstance(self.quality, ObservationQuality):
            raise ValueError("Invalid observation quality.")
        if self.interval is not None and not isinstance(
            self.interval, MeasurementInterval
        ):
            raise ValueError("interval must be a MeasurementInterval.")
        if self.value is not None:
            _finite_number(self.value, "value")
            if self.quality is ObservationQuality.MISSING:
                raise ValueError("A missing observation must have no value.")
        if self.variable is WeatherVariable.PRECIPITATION and self.aggregation in (
            ObservationAggregation.RATE,
            ObservationAggregation.CUMULATIVE,
        ):
            raise ValueError(
                "Use the distinct precipitation intensity or cumulative variable."
            )
        if (
            self.variable is ObservationVariable.PRECIPITATION_INTENSITY
            and self.aggregation
            in (
                ObservationAggregation.SUM,
                ObservationAggregation.CUMULATIVE,
            )
        ):
            raise ValueError("Precipitation intensity must retain its rate unit.")
        if (
            self.variable is ObservationVariable.CUMULATIVE_PRECIPITATION
            and self.aggregation
            not in (
                ObservationAggregation.CUMULATIVE,
                ObservationAggregation.UNKNOWN,
            )
        ):
            raise ValueError(
                "Cumulative precipitation must retain its counter semantics."
            )
        object.__setattr__(self, "valid_at", _as_utc(self.valid_at, "valid_at"))
        object.__setattr__(
            self, "retrieved_at", _as_utc(self.retrieved_at, "retrieved_at")
        )
        if not isinstance(self.provider_quality_flags, tuple):
            raise ValueError(
                "Provider quality flags must be a tuple of name and value pairs."
            )
        for flag in self.provider_quality_flags:
            if (
                not isinstance(flag, tuple)
                or len(flag) != 2
                or not isinstance(flag[0], str)
            ):
                raise ValueError(
                    "Each provider quality flag must have a string name and value."
                )
            flag_value = flag[1]
            if flag_value is not None and not isinstance(flag_value, (str, bool)):
                _finite_number(flag_value, "provider quality flag")
