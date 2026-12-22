"""Print the pvlib-python reference values used by tests/test_solar_model.py.

pvlib is deliberately not a dependency of Habiwise. Run this on demand to
regenerate or audit the recorded values:

    uv run --no-project --with pvlib==0.16.1 python scripts/solar_reference_values.py

Every call below uses pvlib's own implementation of the model that
`habiwise.solar_model` re-implements, with the same constants and arguments.
"""

import pandas as pd
from pvlib import atmosphere, clearsky, inverter, irradiance, temperature
from pvlib.iam import ashrae
from pvlib.pvsystem import pvwatts_dc

SOLAR_CONSTANT = 1361.0
POA_CASES = [  # tilt, azimuth, sun zenith, sun azimuth
    (0, 0, 30, 150),
    (35, 180, 30, 150),
    (35, 90, 60, 100),
    (35, 270, 60, 250),
    (35, 0, 60, 180),
    (90, 180, 75, 170),
    (90, 0, 85, 60),
]
DNI_EXTRA, GHI, DNI, DHI, ALBEDO = 1350.0, 600.0, 500.0, 120.0, 0.2


def main() -> None:
    print("CLEAR_SKY = [  # zenith, elevation_m, ghi, dni, dhi (Linke 3.0)")
    for zenith, elevation in [(20, 0), (60, 0), (80, 0), (45, 500)]:
        pressure = atmosphere.alt2pres(elevation)
        airmass = atmosphere.get_absolute_airmass(
            atmosphere.get_relative_airmass(zenith, "kastenyoung1989"), pressure
        )
        sky = clearsky.ineichen(
            zenith, airmass, 3.0, altitude=elevation, dni_extra=SOLAR_CONSTANT
        )
        print(
            f"    ({zenith}, {elevation}, {float(sky['ghi'])!r}, "
            f"{float(sky['dni'])!r}, {float(sky['dhi'])!r}),"
        )
    print("]")
    print("PLANE_OF_ARRAY = [  # case, beam, sky diffuse, ground, ashrae modifier")
    for tilt, azimuth, zenith, sun_azimuth in POA_CASES:
        total = irradiance.get_total_irradiance(
            tilt, azimuth, zenith, sun_azimuth, DNI, GHI, DHI,
            dni_extra=DNI_EXTRA, albedo=ALBEDO, model="haydavies",
        )  # fmt: skip
        modifier = float(ashrae(irradiance.aoi(tilt, azimuth, zenith, sun_azimuth)))
        print(
            f"    (({tilt}, {azimuth}, {zenith}, {sun_azimuth}), "
            f"{float(total['poa_direct'])!r}, {float(total['poa_sky_diffuse'])!r}, "
            f"{float(total['poa_ground_diffuse'])!r}, {modifier!r}),"
        )
    print("]")
    print("EXTRATERRESTRIAL = [  # day of year 2026, irradiance")
    for day in (1, 100, 172, 300):
        stamp = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01") + pd.Timedelta(days=day - 1)]
        )
        value = irradiance.get_extra_radiation(
            stamp, solar_constant=SOLAR_CONSTANT, method="spencer"
        ).iloc[0]
        print(f"    ({day}, {float(value)!r}),")
    print("]")
    parameters = temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"]
    print("CELL_TEMPERATURE = [  # model, poa, air, wind m/s, cell")
    for name in ("open_rack_glass_polymer", "close_mount_glass_glass"):
        for poa, air, wind in [(800, 20, 2), (1000, 35, 0.5), (200, -5, 6)]:
            cell = temperature.sapm_cell(poa, air, wind, **parameters[name])
            print(f'    ("{name}", {poa}, {air}, {wind}, {float(cell)!r}),')
    print("]")
    print("DC_POWER = [  # effective irradiance, cell temperature, 5000 Wp, -0.0035")
    for effective, cell in [(900, 45), (100, 5), (1000, 25)]:
        print(
            f"    ({effective}, {cell}, {float(pvwatts_dc(effective, cell, 5000, -0.0035))!r}),"
        )
    print("]")
    print("INVERTER = [  # dc input W, 4000 W AC rating, 0.96 nominal efficiency")
    for dc in (50, 500, 2000, 4000, 4500, 6000):
        print(
            f"    ({dc}, {float(inverter.pvwatts(dc, 4000 / 0.96, 0.96, 0.9637))!r}),"
        )
    print("]")


if __name__ == "__main__":
    main()
