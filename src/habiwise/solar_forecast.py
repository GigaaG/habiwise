"""Forecast gross photovoltaic production for today and tomorrow.

The forecast combines the configured installation (`solar_installation`), the
offline sun position (`solar_geometry`) and the stored Open-Meteo irradiance
forecast. It never requests data: the caller supplies the weather and the
clock. Everything here is presentation-neutral and performs no I/O.

Time semantics. Open-Meteo irradiance values are means over the hour that
*ends* at the valid time; air temperature and wind are instants at that time.
The native weather resolution is therefore one hour, and every result keeps
that hourly interval. Inside an interval the sun position is sampled at six
sub-steps (10 minutes) so the sun's motion and inverter clipping are not
smeared across the hour; the hourly mean irradiance is held constant over the
sunlit sub-steps. This subdivision does not add weather information and is
exposed only as `sub_steps`, so day boundaries inside an hour and "after
now" are exact. Energy is power times elapsed time: Wh = W × hours of the actual
interval duration, and local days are formed from timezone-aware instants, so
23- and 25-hour days need no special case.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from typing import Any

from habiwise import solar_model as model
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import (
    Mounting,
    Provenance,
    Quantity,
    SolarInstallation,
)
from habiwise.weather import WeatherForecast, WeatherVariable

METHOD = (
    "Hay-Davies transposition, ASHRAE incidence modifier, Sandia cell temperature, "
    "PVWatts DC and inverter models"
)
VERSION = "1"
FRESH_FOR = timedelta(hours=2)
"""Same freshness window as the weather briefing: older stored weather is stale."""
INTERVAL = timedelta(hours=1)
"""Native resolution of the weather forecast."""
SUB_STEPS = 6
LINKE_TURBIDITY = 3.0
"""Clear-sky atmosphere: a moderately clear mid-latitude sky (Ineichen-Perez)."""
CLEAR_SKY_AMBIENT_C = 20.0
CLEAR_SKY_WIND_MS = 1.0
"""Fixed reference conditions, so the clear-sky series needs no weather at all."""
MIN_PEAK_POWER_W = 0.5
"""Below this mean AC power (it would display as 0 W) no peak is reported."""
_MAX_IRRADIANCE = 1600.0
_OPEN_METEO_FIELDS = {
    "ghi": "globalHorizontalIrradianceWm2",
    "dni": "directNormalIrradianceWm2",
    "dhi": "diffuseHorizontalIrradianceWm2",
    "temperature": "temperatureC",
    "wind": "windSpeedKmh",
}

# Sandia (King et al. 2004) coefficients as published in pvlib-python.
_CELL_TEMPERATURE = {
    Mounting.OPEN_RACK: model.CellTemperatureModel(-3.56, -0.075, 3.0),
    Mounting.CLOSE_MOUNT: model.CellTemperatureModel(-2.98, -0.0471, 1.0),
    Mounting.INSULATED_BACK: model.CellTemperatureModel(-2.81, -0.0455, 0.0),
}


class IntervalState(StrEnum):
    ESTIMATED = "estimated"
    """Modelled from forecast irradiance (gross production, not measured)."""
    NIGHT = "night"
    """The sun is below the horizon throughout: production is physically zero."""
    UNKNOWN = "unknown"
    """Daylight, but a required weather input is missing: not zero, not known."""


class UnknownReason(StrEnum):
    NOT_IN_FORECAST = "not-in-forecast"
    MISSING_IRRADIANCE = "missing-irradiance"
    MISSING_AMBIENT = "missing-ambient-conditions"
    NO_WEATHER = "no-weather"


class Freshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


class AvailabilityStatus(StrEnum):
    AVAILABLE = "available"
    """Every interval from now to the end of tomorrow has a known value."""
    PARTIAL = "partial"
    """Some interval that has not yet ended is unknown."""
    UNAVAILABLE = "unavailable"
    """No weather-based value can be given; see the reason."""


@dataclass(frozen=True, slots=True)
class WeatherHour:
    """Inputs for the hour ending at `valid_at` (irradiance: mean; others: instant)."""

    valid_at: datetime
    ghi_w_m2: float | None
    dni_w_m2: float | None
    dhi_w_m2: float | None
    temperature_c: float | None
    wind_speed_ms: float | None


@dataclass(frozen=True, slots=True)
class WeatherInput:
    provider: str
    model: str
    retrieved_at: datetime
    hours: tuple[WeatherHour, ...]
    model_initialized_at: datetime | None = None
    """Only when the provider supplies it; Open-Meteo's forecast endpoint does not."""


@dataclass(frozen=True, slots=True)
class ArrayOutput:
    array_id: str
    poa_irradiance_w_m2: float
    """Mean plane-of-array irradiance over the interval, in W/m² (0 at night)."""
    cell_temperature_c: float | None
    """Mean over the sunlit sub-steps; None when the sun is down."""
    dc_power_w: float
    """Mean DC power after system losses, in W."""
    dc_energy_wh: float
    ac_power_w: float
    """Mean AC power allocated to this array, in W (see `inverters`)."""
    ac_energy_wh: float


@dataclass(frozen=True, slots=True)
class InverterOutput:
    inverter_id: str
    dc_input_w: float
    ac_power_w: float
    ac_energy_wh: float
    clipped_energy_wh: float
    """Energy the inverter's AC limit removed from its unclipped output."""


@dataclass(frozen=True, slots=True)
class SubStep:
    """One equal slice of an interval (10 minutes per hour), in watts."""

    start: datetime
    end: datetime
    sun_up: bool
    dc_power_w: float
    ac_power_w: float
    clipped_power_w: float
    array_dc_w: tuple[float, ...]
    array_ac_w: tuple[float, ...]
    """Per array, in installation order."""

    @property
    def hours(self) -> float:
        return (self.end - self.start) / timedelta(hours=1)

    @property
    def midpoint(self) -> datetime:
        return self.start + (self.end - self.start) / 2


@dataclass(frozen=True, slots=True)
class ModelledOutput:
    """Gross output of the whole installation over one interval."""

    dc_power_w: float
    ac_power_w: float
    dc_energy_wh: float
    ac_energy_wh: float
    clipped_energy_wh: float
    arrays: tuple[ArrayOutput, ...]
    inverters: tuple[InverterOutput, ...]
    sub_steps: tuple[SubStep, ...]
    """The equal slices the interval is computed from. They add no weather
    information; they exist so day boundaries inside an interval and "after
    now" are exact."""


@dataclass(frozen=True, slots=True)
class IntervalForecast:
    start: datetime
    end: datetime
    state: IntervalState
    unknown_reason: UnknownReason | None
    expected: ModelledOutput | None
    """Forecast-weather production; None only when the state is unknown."""
    clear_sky: ModelledOutput
    """Cloud-free reference for the same interval; a comparison, not a limit."""

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    def remaining_ac_energy_wh(self, now: datetime) -> float | None:
        """Expected AC energy after `now`; None when the interval is unknown."""
        if self.expected is None:
            return None
        return sum(
            step.ac_power_w * _overlap_hours(step, now)
            for step in self.expected.sub_steps
        )


@dataclass(frozen=True, slots=True)
class Peak:
    start: datetime
    end: datetime
    ac_power_w: float
    """Mean AC power over the interval, not an instantaneous peak."""


@dataclass(frozen=True, slots=True)
class ArrayDay:
    array_id: str
    dc_energy_wh: float
    """DC energy of the covered part of the day."""
    ac_energy_wh: float
    """Allocated AC energy of the covered part of the day."""
    clear_sky_ac_energy_wh: float
    """Clear-sky AC energy of the whole day."""


@dataclass(frozen=True, slots=True)
class DayForecast:
    """Separate quantities for one local date. None of them is measured output.

    * `full_day_energy_wh`: the estimate for the whole local day; present only
      when every daylight hour of the day has a forecast (`complete`).
    * `covered_energy_wh`: the sum over the hours that do have a forecast. With
      partial coverage it is not a bound on the day's actual production.
    * `remaining_energy_wh`: the estimate from `now` to the end of the day.
    * `clear_sky_energy_wh`: the cloud-free reference for the whole day.
    """

    local_date: date
    complete: bool
    """True when no daylight hour of the day lacks forecast data."""
    unknown_intervals: int
    full_day_energy_wh: float | None
    covered_energy_wh: float | None
    """None when no daylight hour of the day is covered."""
    remaining_energy_wh: float | None
    remaining_complete: bool
    """True when no daylight hour after `now` lacks forecast data."""
    peak: Peak | None
    """Highest mean-power covered hour of the whole day; it may be in the past."""
    remaining_peak: Peak | None
    """Highest mean power over the part of the day after `now` (an hour already
    partly elapsed counts only its remaining part; its start is then `now`).
    None when no positive production is expected. Use this, not `peak`, for
    anything that looks ahead."""
    clear_sky_energy_wh: float
    clear_sky_peak: Peak | None
    arrays: tuple[ArrayDay, ...]


@dataclass(frozen=True, slots=True)
class Availability:
    status: AvailabilityStatus
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Assumption:
    subject: str
    name: str
    value: float | str
    unit: str
    source: Provenance
    basis: str | None


@dataclass(frozen=True, slots=True)
class WeatherProvenance:
    provider: str
    model: str
    retrieved_at: datetime
    model_initialized_at: datetime | None
    freshness: Freshness


@dataclass(frozen=True, slots=True)
class SolarForecast:
    created_at: datetime
    timezone: tzinfo
    availability: Availability
    method: str
    version: str
    installation_fingerprint: str | None
    installation_revision: int | None
    capacity_wp: float | None
    ac_rating_w: float | None
    assumptions: tuple[Assumption, ...]
    weather: WeatherProvenance | None
    valid_from: datetime | None
    valid_until: datetime | None
    native_resolution: timedelta
    intervals: tuple[IntervalForecast, ...]
    days: tuple[DayForecast, ...]
    """Today first, then tomorrow."""


def weather_from_forecast(forecast: WeatherForecast) -> WeatherInput:
    """Adapt a freshly fetched provider forecast; missing fields stay None."""
    return WeatherInput(
        forecast.provider,
        forecast.model,
        forecast.retrieved_at,
        tuple(
            WeatherHour(
                hour.valid_at,
                _value(hour.values.get(WeatherVariable.GLOBAL_IRRADIANCE)),
                _value(hour.values.get(WeatherVariable.DIRECT_NORMAL_IRRADIANCE)),
                _value(hour.values.get(WeatherVariable.DIFFUSE_IRRADIANCE)),
                _value(hour.values.get(WeatherVariable.TEMPERATURE)),
                _wind(hour.values.get(WeatherVariable.WIND_SPEED)),
            )
            for hour in (*forecast.earlier, *forecast.hourly)
        ),
        forecast.model_initialized_at,
    )


def weather_from_record(record: Mapping[str, object]) -> WeatherInput:
    """Adapt a stored Morning Studio forecast record (`forecast_record`)."""
    source = record["source"]
    hours = record["hourly"]
    earlier = record.get("earlier", [])
    if (
        not isinstance(source, Mapping)
        or not isinstance(hours, list)
        or not isinstance(earlier, list)
    ):
        raise ValueError("The stored forecast is malformed.")
    # Earlier hours of today are model estimates from the same request.
    hours = [*earlier, *hours]
    retrieved = _instant(record["retrievedAt"])
    parsed = []
    for hour in hours:
        if not isinstance(hour, Mapping):
            raise ValueError("The stored forecast is malformed.")
        fields = {
            name: _value(hour.get(key)) for name, key in _OPEN_METEO_FIELDS.items()
        }
        parsed.append(
            WeatherHour(
                _instant(hour["validAt"]),
                fields["ghi"],
                fields["dni"],
                fields["dhi"],
                fields["temperature"],
                _wind(fields["wind"]),
            )
        )
    return WeatherInput(
        str(source["provider"]), str(source["model"]), retrieved, tuple(parsed)
    )


def forecast_solar(
    installation: SolarInstallation | None,
    geometry: SolarGeometry,
    weather: WeatherInput | None,
    now: datetime,
    *,
    missing: str = "not-refreshed",
) -> SolarForecast:
    """Forecast today and tomorrow (local dates at `now`) from stored weather.

    `missing` names why `weather` is absent. It is reported as the reason when
    there is no usable forecast.
    """
    if now.utcoffset() is None:
        raise ValueError("The forecast clock must be timezone-aware.")
    timezone = geometry.timezone
    base = _base(now, timezone, installation)
    if installation is None:
        return SolarForecast(
            **base,
            availability=Availability(
                AvailabilityStatus.UNAVAILABLE, "installation-missing"
            ),
            weather=None,
            valid_from=None,
            valid_until=None,
            intervals=(),
            days=(),
        )

    reason = None
    freshness = Freshness.UNAVAILABLE
    rows: dict[datetime, WeatherHour] = {}
    if weather is None:
        reason = missing
    elif not any(hour.valid_at > now for hour in weather.hours):
        reason = "weather-expired"
    else:
        age = now - weather.retrieved_at
        fresh = timedelta(0) <= age <= FRESH_FOR
        freshness = Freshness.FRESH if fresh else Freshness.STALE
        rows = {hour.valid_at: hour for hour in weather.hours}

    today = now.astimezone(timezone).date()
    chain = _Chain(installation)
    intervals = tuple(
        _interval(
            chain,
            geometry,
            start,
            rows.get(start + INTERVAL),
            UnknownReason.NO_WEATHER if reason else UnknownReason.NOT_IN_FORECAST,
        )
        for start in _grid(today, timezone)
    )
    days = tuple(
        _day(
            installation,
            intervals,
            timezone,
            today + timedelta(days=offset),
            now,
        )
        for offset in (0, 1)
    )
    if (
        reason is None
        and any(item.state is IntervalState.UNKNOWN for item in intervals)
        and not any(item.state is IntervalState.ESTIMATED for item in intervals)
    ):
        reason = "weather-without-irradiance"
    status = _status(reason, intervals, now)
    covered = sorted(rows)
    return SolarForecast(
        **base,
        availability=Availability(status, reason),
        weather=None
        if weather is None
        else WeatherProvenance(
            weather.provider,
            weather.model,
            weather.retrieved_at,
            weather.model_initialized_at,
            freshness,
        ),
        valid_from=covered[0] - INTERVAL if covered else None,
        valid_until=covered[-1] if covered else None,
        intervals=intervals,
        days=days,
    )


def _base(
    now: datetime, timezone: tzinfo, installation: SolarInstallation | None
) -> dict[str, Any]:
    return {
        "created_at": now,
        "timezone": timezone,
        "method": METHOD,
        "version": VERSION,
        "installation_fingerprint": installation.fingerprint if installation else None,
        "installation_revision": installation.revision if installation else None,
        "capacity_wp": installation.capacity_wp if installation else None,
        "ac_rating_w": installation.ac_rating_w if installation else None,
        "assumptions": assumptions(installation) if installation else (),
        "native_resolution": INTERVAL,
    }


def _status(
    reason: str | None, intervals: Sequence[IntervalForecast], now: datetime
) -> AvailabilityStatus:
    if reason is not None:
        return AvailabilityStatus.UNAVAILABLE
    future = [interval for interval in intervals if interval.end > now]
    if any(interval.state is IntervalState.UNKNOWN for interval in future):
        return AvailabilityStatus.PARTIAL
    return AvailabilityStatus.AVAILABLE


def assumptions(installation: SolarInstallation) -> tuple[Assumption, ...]:
    """Every value that is not user-confirmed, plus fixed model assumptions."""
    found = []

    def add(subject: str, name: str, quantity: Quantity, unit: str) -> None:
        if quantity.source is not Provenance.CONFIRMED:
            found.append(
                Assumption(
                    subject,
                    name,
                    quantity.value,
                    unit,
                    quantity.source,
                    quantity.basis,
                )
            )

    add("site", "albedo", installation.site.albedo, "")
    add("site", "elevation", installation.site.elevation_m, "m")
    for inverter in installation.inverters:
        add(inverter.id, "AC rating", inverter.ac_rating_w, "W")
        add(inverter.id, "nominal efficiency", inverter.efficiency, "")
    for array in installation.arrays:
        add(array.id, "capacity", array.capacity_wp, "Wp")
        add(array.id, "azimuth", array.azimuth_deg, "°")
        add(array.id, "tilt", array.tilt_deg, "°")
        add(array.id, "system loss", array.system_loss, "")
        add(
            array.id,
            "temperature coefficient",
            array.temperature_coefficient_per_k,
            "1/K",
        )
        if array.mounting_source is not Provenance.CONFIRMED:
            found.append(
                Assumption(
                    array.id,
                    "mounting",
                    array.mounting.value,
                    "",
                    array.mounting_source,
                    None,
                )
            )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class _Sun:
    instant: datetime
    zenith_deg: float
    azimuth_deg: float
    dni_extra: float

    @property
    def up(self) -> bool:
        return self.zenith_deg < 90.0


@dataclass(frozen=True, slots=True)
class _Step:
    """One equal sub-interval's result for every array and inverter."""

    poa: tuple[float, ...]
    cell: tuple[float | None, ...]
    dc: tuple[float, ...]
    ac: tuple[float, ...]
    inverter_dc: tuple[float, ...]
    inverter_ac: tuple[float, ...]
    inverter_unclipped: tuple[float, ...]
    up: bool = False


class _Chain:
    """Evaluate the model for one installation at one sun position."""

    def __init__(self, installation: SolarInstallation) -> None:
        self.installation = installation
        self.index = {
            inverter.id: [
                position
                for position, array in enumerate(installation.arrays)
                if array.inverter == inverter.id
            ]
            for inverter in installation.inverters
        }

    def step(
        self,
        sun: _Sun,
        irradiance: model.Irradiance | None,
        ambient_c: float,
        wind_ms: float,
    ) -> _Step:
        arrays = self.installation.arrays
        if irradiance is None or not sun.up:
            zeros = tuple(0.0 for _ in arrays)
            inverters = tuple(0.0 for _ in self.installation.inverters)
            return _Step(
                zeros,
                tuple(None for _ in arrays),
                zeros,
                zeros,
                inverters,
                inverters,
                inverters,
                sun.up,
            )
        poa, cell, dc = [], [], []
        for array in arrays:
            plane = model.plane_of_array(
                array.tilt_deg.value,
                array.azimuth_deg.value,
                sun.zenith_deg,
                sun.azimuth_deg,
                irradiance,
                sun.dni_extra,
                self.installation.site.albedo.value,
            )
            effective = (
                plane.beam * model.incidence_modifier(plane.cos_incidence)
                + plane.sky_diffuse
                + plane.ground
            )
            temperature = model.cell_temperature(
                plane.total, ambient_c, wind_ms, _CELL_TEMPERATURE[array.mounting]
            )
            raw = model.dc_power(
                effective,
                temperature,
                array.capacity_wp.value,
                array.temperature_coefficient_per_k.value,
            )
            poa.append(plane.total)
            cell.append(temperature)
            dc.append(max(0.0, raw) * (1.0 - array.system_loss.value))
        ac = [0.0] * len(arrays)
        inverter_dc, inverter_ac, inverter_unclipped = [], [], []
        for inverter in self.installation.inverters:
            members = self.index[inverter.id]
            total = sum(dc[position] for position in members)
            rating, efficiency = inverter.ac_rating_w.value, inverter.efficiency.value
            output = model.inverter_ac_power(total, rating, efficiency)
            for position in members:
                # Shared inverter: AC is allocated in proportion to each
                # array's DC contribution at that instant.
                ac[position] = output * dc[position] / total if total > 0.0 else 0.0
            inverter_dc.append(total)
            inverter_ac.append(output)
            inverter_unclipped.append(model.inverter_curve(total, rating, efficiency))
        return _Step(
            tuple(poa),
            tuple(cell),
            tuple(dc),
            tuple(ac),
            tuple(inverter_dc),
            tuple(inverter_ac),
            tuple(inverter_unclipped),
            True,
        )

    def combine(
        self, steps: Sequence[_Step], start: datetime, duration: timedelta
    ) -> ModelledOutput:
        """Average power and integrate energy over equal sub-intervals."""
        count = len(steps)
        hours = duration / timedelta(hours=1)

        def mean(values: Sequence[float]) -> float:
            return sum(values) / count

        arrays = []
        for position, array in enumerate(self.installation.arrays):
            cells = [
                value for step in steps if (value := step.cell[position]) is not None
            ]
            dc = mean([step.dc[position] for step in steps])
            ac = mean([step.ac[position] for step in steps])
            arrays.append(
                ArrayOutput(
                    array.id,
                    mean([step.poa[position] for step in steps]),
                    sum(cells) / len(cells) if cells else None,
                    dc,
                    dc * hours,
                    ac,
                    ac * hours,
                )
            )
        inverters = []
        for position, inverter in enumerate(self.installation.inverters):
            ac = mean([step.inverter_ac[position] for step in steps])
            clipped = mean(
                [
                    step.inverter_unclipped[position] - step.inverter_ac[position]
                    for step in steps
                ]
            )
            inverters.append(
                InverterOutput(
                    inverter.id,
                    mean([step.inverter_dc[position] for step in steps]),
                    ac,
                    ac * hours,
                    clipped * hours,
                )
            )
        ac_power = sum(item.ac_power_w for item in inverters)
        dc_power = sum(item.dc_power_w for item in arrays)
        width = duration / count
        sub_steps = tuple(
            SubStep(
                start + index * width,
                start + (index + 1) * width,
                step.up,
                sum(step.dc),
                sum(step.inverter_ac),
                sum(
                    unclipped - ac
                    for unclipped, ac in zip(
                        step.inverter_unclipped, step.inverter_ac, strict=True
                    )
                ),
                step.dc,
                step.ac,
            )
            for index, step in enumerate(steps)
        )
        return ModelledOutput(
            dc_power,
            ac_power,
            dc_power * hours,
            ac_power * hours,
            sum(item.clipped_energy_wh for item in inverters),
            tuple(arrays),
            tuple(inverters),
            sub_steps,
        )


def _grid(today: date, timezone: tzinfo) -> list[datetime]:
    """Hourly UTC-aligned intervals that overlap today or tomorrow (local dates).

    The first and last interval may start before local midnight or end after it,
    also in zones with non-whole-hour offsets; days are formed from sub-steps.
    """
    start = datetime.combine(today, time(), tzinfo=timezone)
    end = datetime.combine(today + timedelta(days=2), time(), tzinfo=timezone)
    first = start.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    grid = []
    while first < end:
        if first + INTERVAL > start:
            grid.append(first)
        first += INTERVAL
    return grid


def _interval(
    chain: _Chain,
    geometry: SolarGeometry,
    start: datetime,
    hour: WeatherHour | None,
    absent: UnknownReason,
) -> IntervalForecast:
    suns = _suns(geometry, start)
    up = [sun for sun in suns if sun.up]
    clear = chain.combine(
        [
            chain.step(
                sun, _clear_sky(chain, sun), CLEAR_SKY_AMBIENT_C, CLEAR_SKY_WIND_MS
            )
            for sun in suns
        ],
        start,
        INTERVAL,
    )
    end = start + INTERVAL
    if not up:
        dark = chain.combine(
            [chain.step(sun, None, 0.0, 0.0) for sun in suns], start, INTERVAL
        )
        return IntervalForecast(start, end, IntervalState.NIGHT, None, dark, clear)
    reason = _unknown(hour, absent)
    if reason is not None or hour is None:
        return IntervalForecast(start, end, IntervalState.UNKNOWN, reason, None, clear)
    assert hour.ghi_w_m2 is not None
    assert hour.dni_w_m2 is not None
    assert hour.dhi_w_m2 is not None
    assert hour.temperature_c is not None
    assert hour.wind_speed_ms is not None
    # Irradiance is a mean over the whole hour, including any dark part of it.
    sunlit = len(up) / len(suns)
    irradiance = model.Irradiance(
        hour.ghi_w_m2 / sunlit, hour.dni_w_m2 / sunlit, hour.dhi_w_m2 / sunlit
    )
    steps = [
        chain.step(sun, irradiance, hour.temperature_c, hour.wind_speed_ms)
        for sun in suns
    ]
    return IntervalForecast(
        start,
        end,
        IntervalState.ESTIMATED,
        None,
        chain.combine(steps, start, INTERVAL),
        clear,
    )


def _unknown(hour: WeatherHour | None, absent: UnknownReason) -> UnknownReason | None:
    if hour is None:
        return absent
    irradiance = (hour.ghi_w_m2, hour.dni_w_m2, hour.dhi_w_m2)
    if any(
        value is None or not 0.0 <= value <= _MAX_IRRADIANCE for value in irradiance
    ):
        return UnknownReason.MISSING_IRRADIANCE
    if hour.temperature_c is None or hour.wind_speed_ms is None:
        return UnknownReason.MISSING_AMBIENT
    return None


def _clear_sky(chain: _Chain, sun: _Sun) -> model.Irradiance | None:
    if not sun.up:
        return None
    return model.clear_sky(
        sun.zenith_deg,
        chain.installation.site.elevation_m.value,
        LINKE_TURBIDITY,
        sun.dni_extra,
    )


def _suns(geometry: SolarGeometry, start: datetime) -> list[_Sun]:
    """Sun position for each sub-step, at its midpoint.

    A slice whose midpoint is below the horizon but whose start or end is above
    it (sunrise or sunset inside the slice) is sampled at its sunniest edge, so
    an interval that contains daylight is never classified as entirely dark.
    """
    width = INTERVAL / SUB_STEPS
    suns = []
    for index in range(SUB_STEPS):
        begin = start + index * width
        instants = (begin + width / 2, begin, begin + width)
        positions = [geometry.position_at(instant) for instant in instants]
        best = max(range(3), key=lambda item: positions[item].elevation_deg)
        # Prefer the midpoint when the sun is up there.
        chosen = 0 if positions[0].elevation_deg > 0 else best
        position, instant = positions[chosen], instants[chosen]
        suns.append(
            _Sun(
                instant,
                90.0 - position.elevation_deg,
                position.azimuth_deg,
                model.extraterrestrial_irradiance(
                    instant.astimezone(UTC).timetuple().tm_yday
                ),
            )
        )
    return suns


def _overlap_hours(step: SubStep, now: datetime) -> float:
    """Hours of the sub-step that lie after `now`."""
    return max(timedelta(0), step.end - max(step.start, now)) / timedelta(hours=1)


def _day(
    installation: SolarInstallation,
    intervals: Sequence[IntervalForecast],
    timezone: tzinfo,
    local_date: date,
    now: datetime,
) -> DayForecast:
    def on_day(step: SubStep) -> bool:
        return step.midpoint.astimezone(timezone).date() == local_date

    def sunlit(item: IntervalForecast) -> bool:
        return any(on_day(s) and s.sun_up for s in item.clear_sky.sub_steps)

    members = [
        item for item in intervals if any(on_day(s) for s in item.clear_sky.sub_steps)
    ]
    unknown = [
        item for item in members if item.state is IntervalState.UNKNOWN and sunlit(item)
    ]
    estimated = [
        item
        for item in members
        if item.state is IntervalState.ESTIMATED and sunlit(item)
    ]
    covered = sum(
        s.ac_power_w * s.hours
        for item in members
        if item.expected
        for s in item.expected.sub_steps
        if on_day(s)
    )
    future_unknown = [
        item
        for item in unknown
        if any(on_day(s) and s.sun_up and s.end > now for s in item.clear_sky.sub_steps)
    ]
    remaining = sum(
        s.ac_power_w * _overlap_hours(s, now)
        for item in members
        if item.expected
        for s in item.expected.sub_steps
        if on_day(s)
    )
    future_estimated = any(item.end > now for item in estimated)
    arrays = []
    for position, array in enumerate(installation.arrays):
        arrays.append(
            ArrayDay(
                array.id,
                sum(
                    s.array_dc_w[position] * s.hours
                    for item in members
                    if item.expected
                    for s in item.expected.sub_steps
                    if on_day(s)
                ),
                sum(
                    s.array_ac_w[position] * s.hours
                    for item in members
                    if item.expected
                    for s in item.expected.sub_steps
                    if on_day(s)
                ),
                sum(
                    s.array_ac_w[position] * s.hours
                    for item in members
                    for s in item.clear_sky.sub_steps
                    if on_day(s)
                ),
            )
        )
    complete = not unknown
    return DayForecast(
        local_date,
        complete,
        len(unknown),
        covered if complete else None,
        covered if estimated or complete else None,
        remaining if future_estimated or not future_unknown else None,
        not future_unknown,
        _peak(estimated, False),
        _remaining_peak(estimated, now, on_day),
        sum(
            s.ac_power_w * s.hours
            for item in members
            for s in item.clear_sky.sub_steps
            if on_day(s)
        ),
        _peak([item for item in members if sunlit(item)], True),
        tuple(arrays),
    )


def _remaining_peak(
    members: Sequence[IntervalForecast],
    now: datetime,
    on_day: Callable[[SubStep], bool],
) -> Peak | None:
    """Highest mean power over the part of an hour that lies after `now`.

    Only the remaining sub-steps count, so a sunset hour that is almost over
    reports nothing rather than its earlier output. Below MIN_PEAK_POWER_W
    (displayed as 0 W) there is no peak.
    """
    best: Peak | None = None
    for item in members:
        if item.expected is None:
            continue
        steps = [s for s in item.expected.sub_steps if on_day(s) and s.end > now]
        if not steps:
            continue
        weights = [_overlap_hours(s, now) for s in steps]
        power = sum(
            s.ac_power_w * w for s, w in zip(steps, weights, strict=True)
        ) / sum(weights)
        if power >= MIN_PEAK_POWER_W and (best is None or power > best.ac_power_w):
            best = Peak(max(item.start, now), item.end, power)
    return best


def _peak(members: Sequence[IntervalForecast], clear_sky: bool) -> Peak | None:
    best: IntervalForecast | None = None
    best_power = MIN_PEAK_POWER_W
    for item in members:
        output = item.clear_sky if clear_sky else item.expected
        if output is not None and output.ac_power_w >= best_power:
            best, best_power = item, output.ac_power_w
    return None if best is None else Peak(best.start, best.end, best_power)


def _value(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _wind(speed_kmh: object) -> float | None:
    value = _value(speed_kmh)
    return None if value is None else model.wind_ms(value)


def _instant(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("An instant must be text.")
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError("An instant needs a UTC offset.")
    return instant


if __name__ == "__main__":
    from habiwise._solar_cli import main

    raise SystemExit(main())
