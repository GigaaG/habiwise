"""Photovoltaic model building blocks: transposition, temperature, conversion.

Small, pure functions that implement published models. They follow the
definitions and defaults used by pvlib-python (BSD-3-Clause), whose outputs
the tests compare against recorded reference values (see docs/solar-forecast.md).
Angles are degrees. Azimuth is clockwise from true north, tilt is from
horizontal, and irradiance is in W/m². Nothing here performs I/O.

The chain is: Hay-Davies transposition (Hay and Davies 1980, as used in pvlib's
`irradiance.haydavies`), ASHRAE incidence-angle modifier for the direct beam,
Sandia (SAPM) cell temperature, PVWatts DC conversion and the PVWatts inverter
curve with clipping, and Ineichen-Perez clear-sky irradiance.
"""

from dataclasses import dataclass
from math import cos, exp, log, pi, radians, sin

SOLAR_CONSTANT = 1361.0
"""W/m²; total solar irradiance at one astronomical unit."""
_MIN_ZENITH_COS = cos(radians(85.0))
"""Floor on the sun's zenith cosine in the beam ratio, as pvlib's Hay-Davies."""
ASHRAE_B0 = 0.05
"""Incidence-angle modifier coefficient for typical glazed modules."""


@dataclass(frozen=True, slots=True)
class Irradiance:
    """Clear-sky or measured components on a horizontal plane."""

    ghi: float
    dni: float
    dhi: float


@dataclass(frozen=True, slots=True)
class PlaneOfArray:
    """Irradiance on a tilted plane, in W/m²."""

    beam: float
    sky_diffuse: float
    ground: float
    cos_incidence: float

    @property
    def total(self) -> float:
        return self.beam + self.sky_diffuse + self.ground


@dataclass(frozen=True, slots=True)
class CellTemperatureModel:
    """Sandia array performance model coefficients (King et al. 2004)."""

    a: float
    b: float
    delta_t: float


def extraterrestrial_irradiance(day_of_year: int) -> float:
    """Direct normal irradiance above the atmosphere (Spencer 1971 Fourier series)."""
    angle = 2.0 * pi * (day_of_year - 1) / 365.0
    return SOLAR_CONSTANT * (
        1.00011
        + 0.034221 * cos(angle)
        + 0.00128 * sin(angle)
        + 0.000719 * cos(2 * angle)
        + 0.000077 * sin(2 * angle)
    )


def relative_airmass(zenith_deg: float) -> float:
    """Kasten and Young (1989) relative optical air mass; zenith below 90°."""
    return 1.0 / (
        cos(radians(zenith_deg)) + 0.50572 * exp(-1.6364 * log(96.07995 - zenith_deg))
    )


def pressure_at(elevation_m: float) -> float:
    """Standard-atmosphere pressure in pascal at an elevation."""
    return 101325.0 * exp(5.25588 * log(1.0 - 2.25577e-5 * elevation_m))


def clear_sky(
    zenith_deg: float, elevation_m: float, linke_turbidity: float, dni_extra: float
) -> Irradiance:
    """Ineichen-Perez clear-sky components for a sun above the horizon."""
    cos_zenith = cos(radians(zenith_deg))
    if zenith_deg >= 90.0 or cos_zenith <= 0.0:
        return Irradiance(0.0, 0.0, 0.0)
    airmass = relative_airmass(zenith_deg) * pressure_at(elevation_m) / 101325.0
    tl = linke_turbidity
    fh1 = exp(-elevation_m / 8000.0)
    fh2 = exp(-elevation_m / 1250.0)
    cg1 = 5.09e-05 * elevation_m + 0.868
    cg2 = 3.92e-05 * elevation_m + 0.0387
    ghi = max(
        cg1 * dni_extra * cos_zenith * exp(-cg2 * airmass * (fh1 + fh2 * (tl - 1.0))),
        0.0,
    )
    b = 0.664 + 0.163 / fh1
    bnci = dni_extra * max(b * exp(-0.09 * airmass * (tl - 1.0)), 0.0)
    ratio = (1.0 - (0.1 - 0.2 * exp(-tl)) / (0.1 + 0.882 / fh1)) / cos_zenith
    bnci_2 = ghi * min(max(ratio, 0.0), 1e20)
    dni = min(bnci, bnci_2)
    return Irradiance(ghi, dni, ghi - dni * cos_zenith)


def plane_of_array(
    tilt_deg: float,
    azimuth_deg: float,
    sun_zenith_deg: float,
    sun_azimuth_deg: float,
    irradiance: Irradiance,
    dni_extra: float,
    albedo: float,
) -> PlaneOfArray:
    """Hay-Davies sky diffuse plus beam and isotropic ground reflection."""
    tilt = radians(tilt_deg)
    zenith = radians(sun_zenith_deg)
    cos_incidence = cos(tilt) * cos(zenith) + sin(tilt) * sin(zenith) * cos(
        radians(sun_azimuth_deg - azimuth_deg)
    )
    cos_incidence = max(-1.0, min(1.0, cos_incidence))
    beam = irradiance.dni * max(cos_incidence, 0.0)
    anisotropy = min(max(irradiance.dni / dni_extra, 0.0), 1.0)
    ratio = max(cos_incidence, 0.0) / max(cos(zenith), _MIN_ZENITH_COS)
    sky = irradiance.dhi * (
        anisotropy * ratio + (1.0 - anisotropy) * 0.5 * (1.0 + cos(tilt))
    )
    ground = irradiance.ghi * albedo * 0.5 * (1.0 - cos(tilt))
    return PlaneOfArray(beam, sky, ground, cos_incidence)


def incidence_modifier(cos_incidence: float, b0: float = ASHRAE_B0) -> float:
    """ASHRAE incidence-angle modifier for the direct beam (0 to 1)."""
    if cos_incidence <= 0.0:
        return 0.0
    return min(max(1.0 - b0 * (1.0 / cos_incidence - 1.0), 0.0), 1.0)


def cell_temperature(
    poa_global: float,
    air_temperature_c: float,
    wind_speed_ms: float,
    model: CellTemperatureModel,
) -> float:
    """Sandia module back-surface temperature plus the cell offset (°C)."""
    module = poa_global * exp(model.a + model.b * wind_speed_ms) + air_temperature_c
    return module + poa_global / 1000.0 * model.delta_t


def dc_power(
    effective_irradiance: float,
    cell_temperature_c: float,
    capacity_wp: float,
    temperature_coefficient: float,
) -> float:
    """PVWatts DC power in W at the module terminals, before system losses."""
    return (
        capacity_wp
        * effective_irradiance
        / 1000.0
        * (1.0 + temperature_coefficient * (cell_temperature_c - 25.0))
    )


def inverter_curve(
    dc_input_w: float,
    ac_rating_w: float,
    nominal_efficiency: float,
    reference_efficiency: float = 0.9637,
) -> float:
    """PVWatts inverter conversion (NREL 2014) without the AC power limit."""
    if dc_input_w <= 0.0:
        return 0.0
    zeta = dc_input_w / (ac_rating_w / nominal_efficiency)
    efficiency = (
        nominal_efficiency
        / reference_efficiency
        * (-0.0162 * zeta - 0.0059 / zeta + 0.9858)
    )
    return max(0.0, efficiency * dc_input_w)


def inverter_ac_power(
    dc_input_w: float,
    ac_rating_w: float,
    nominal_efficiency: float,
    reference_efficiency: float = 0.9637,
) -> float:
    """Inverter output in W: the PVWatts curve, clipped at the AC rating."""
    return min(
        ac_rating_w,
        inverter_curve(
            dc_input_w, ac_rating_w, nominal_efficiency, reference_efficiency
        ),
    )


def wind_ms(speed_kmh: float) -> float:
    return speed_kmh / 3.6
