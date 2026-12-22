"""Model-derived weather values shared by forecast consumers."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, StrEnum

from habiwise.home import Coordinates


class Aggregation(StrEnum):
    INSTANT = "instant"
    PRECEDING_SUM = "preceding interval sum"
    PRECEDING_MAX = "preceding interval maximum"
    PRECEDING_MEAN = "preceding interval mean"
    WEATHER_CODE = "instant for clouds and fog, preceding interval for precipitation"
    INTERPOLATED_HOURLY_MAX = "interpolated hourly maximum"


class WeatherVariable(Enum):
    TEMPERATURE = "temperature", "°C", Aggregation.INSTANT
    RELATIVE_HUMIDITY = "relative humidity", "%", Aggregation.INSTANT
    APPARENT_TEMPERATURE = "apparent temperature", "°C", Aggregation.INSTANT
    PRECIPITATION = "precipitation", "mm", Aggregation.PRECEDING_SUM
    WIND_SPEED = "wind speed", "km/h", Aggregation.INSTANT
    WIND_DIRECTION = "wind direction", "°", Aggregation.INSTANT
    WIND_GUST = "wind gust", "km/h", Aggregation.PRECEDING_MAX
    CLOUD_COVER = "total cloud cover", "%", Aggregation.INSTANT
    WEATHER_CODE = "weather code", "wmo code", Aggregation.WEATHER_CODE
    DEW_POINT = "dew point", "°C", Aggregation.INSTANT
    PRESSURE_MSL = "mean sea-level pressure", "hPa", Aggregation.INSTANT
    SURFACE_PRESSURE = "surface pressure", "hPa", Aggregation.INSTANT
    LOW_CLOUD_COVER = "low cloud cover", "%", Aggregation.INSTANT
    MID_CLOUD_COVER = "middle cloud cover", "%", Aggregation.INSTANT
    HIGH_CLOUD_COVER = "high cloud cover", "%", Aggregation.INSTANT
    GLOBAL_IRRADIANCE = (
        "global horizontal irradiance",
        "W/m²",
        Aggregation.PRECEDING_MEAN,
    )
    DIRECT_NORMAL_IRRADIANCE = (
        "direct normal irradiance",
        "W/m²",
        Aggregation.PRECEDING_MEAN,
    )
    DIFFUSE_IRRADIANCE = (
        "diffuse horizontal irradiance",
        "W/m²",
        Aggregation.PRECEDING_MEAN,
    )

    _value_: tuple[str, str, Aggregation]

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def unit(self) -> str:
        return self.value[1]

    @property
    def aggregation(self) -> Aggregation:
        return self.value[2]


type WeatherValues = Mapping[WeatherVariable, int | float | None]


@dataclass(frozen=True, slots=True)
class CurrentConditions:
    """Current model estimate and its backward-looking aggregation interval."""

    valid_at: datetime
    interval: timedelta
    values: WeatherValues
    wind_gust_aggregation: Aggregation


@dataclass(frozen=True, slots=True)
class HourlyForecast:
    """Forecast at one valid hour, with aggregates ending at that instant."""

    valid_at: datetime
    interval: timedelta
    values: WeatherValues


@dataclass(frozen=True, slots=True)
class WeatherForecast:
    """One retrieved forecast and the location and time information behind it."""

    provider: str
    model: str
    requested_coordinates: Coordinates
    grid_coordinates: Coordinates
    retrieved_at: datetime
    current: CurrentConditions
    hourly: tuple[HourlyForecast, ...]
    model_initialized_at: datetime | None = None
    model_published_at: datetime | None = None
    earlier: tuple[HourlyForecast, ...] = ()
    """Model estimates for the hours up to and including the current hour,
    returned by the same request. They are earlier model values, never
    measurements."""
