"""Compare the photovoltaic building blocks with pvlib-python 0.16.1.

The expected values were produced by `scripts/solar_reference_values.py`,
which calls pvlib's own implementation of each model. pvlib is not a
dependency; these constants are the independent reference.
"""

import pytest

from habiwise import solar_model as model

CLEAR_SKY = [  # zenith, elevation_m, ghi, dni, dhi (Linke 3.0)
    (20, 0, 981.1382870265267, 929.4178509117078, 107.7711908980973),
    (60, 0, 468.5893790101852, 786.0746084949787, 75.55207476269572),
    (80, 0, 107.24851231878378, 411.800073362757, 35.74018001623277),
    (45, 500, 720.4178676492585, 897.0434487905848, 86.11236199046846),
]
PLANE_OF_ARRAY = [  # (tilt, azimuth, zenith, sun azimuth), beam, sky, ground, IAM
    ((0, 0, 30, 150), 433.01270189221935, 120.0, 0.0, 0.9922649730810374),
    ((35, 180, 30, 150), 478.88618118114977, 117.87642222711813, 10.850877342660493, 0.9977955284941847),
    ((35, 90, 60, 100), 449.38065768886327, 148.61341637338205, 10.850877342660493, 0.9943678770497746),
    ((35, 270, 60, 250), 438.17559806180697, 146.62140577301648, 10.850877342660493, 0.9929452481822741),
    ((35, 0, 60, 180), 0.0, 68.7235216731397, 10.850877342660493, 0.0),
    ((90, 180, 75, 170), 475.62562128209885, 201.12678088574677, 59.99999999999999, 0.9974376507880087),
    ((90, 0, 85, 60), 249.0486745229365, 291.7789400613633, 59.99999999999999, 0.9496180162456653),
]  # fmt: skip
EXTRATERRESTRIAL = [
    (1, 1408.70305),
    (100, 1355.7096159262007),
    (172, 1316.6896343530445),
    (300, 1378.4707357739417),
]
SANDIA = {
    "open_rack_glass_polymer": model.CellTemperatureModel(-3.56, -0.075, 3.0),
    "close_mount_glass_glass": model.CellTemperatureModel(-2.98, -0.0471, 1.0),
}
CELL_TEMPERATURE = [  # model, poa, air, wind m/s, cell
    ("open_rack_glass_polymer", 800, 20, 2, 41.98201861732213),
    ("open_rack_glass_polymer", 1000, 35, 0.5, 65.39211721124346),
    ("open_rack_glass_polymer", 200, -5, 6, -0.7733209526397848),
    ("close_mount_glass_glass", 800, 20, 2, 57.781275895207074),
    ("close_mount_glass_glass", 1000, 35, 0.5, 85.61063762501557),
    ("close_mount_glass_glass", 200, -5, 6, 2.857743564622475),
]
DC_POWER = [(900, 45, 4185.0), (100, 5, 535.0), (1000, 25, 5000.0)]
INVERTER = [  # dc input W, AC output W for a 4000 W, 0.96 inverter
    (50, 24.602125972813116),
    (500, 465.55035799522676),
    (2000, 1924.0490609110718),
    (4000, 3841.6024904015776),
    (4500, 4000.0),
    (6000, 4000.0),
]


@pytest.mark.parametrize(("zenith", "elevation", "ghi", "dni", "dhi"), CLEAR_SKY)
def test_clear_sky_matches_ineichen_perez(
    zenith: float, elevation: float, ghi: float, dni: float, dhi: float
) -> None:
    sky = model.clear_sky(zenith, elevation, 3.0, 1361.0)
    assert sky.ghi == pytest.approx(ghi, rel=1e-5)
    assert sky.dni == pytest.approx(dni, rel=1e-5)
    assert sky.dhi == pytest.approx(dhi, rel=1e-5)
    # The three components stay physically consistent with one another.
    assert sky.ghi == pytest.approx(sky.dhi + sky.dni * _cos(zenith), rel=1e-9)


@pytest.mark.parametrize(
    ("geometry", "beam", "sky", "ground", "modifier"), PLANE_OF_ARRAY
)
def test_plane_of_array_matches_hay_davies(
    geometry: tuple[float, float, float, float],
    beam: float,
    sky: float,
    ground: float,
    modifier: float,
) -> None:
    tilt, azimuth, zenith, sun_azimuth = geometry
    plane = model.plane_of_array(
        tilt,
        azimuth,
        zenith,
        sun_azimuth,
        model.Irradiance(600.0, 500.0, 120.0),
        1350.0,
        0.2,
    )
    assert plane.beam == pytest.approx(beam, abs=1e-9)
    assert plane.sky_diffuse == pytest.approx(sky, rel=1e-9)
    assert plane.ground == pytest.approx(ground, abs=1e-9)
    assert model.incidence_modifier(plane.cos_incidence) == pytest.approx(modifier)


@pytest.mark.parametrize(("day", "expected"), EXTRATERRESTRIAL)
def test_extraterrestrial_irradiance_follows_the_earth_sun_distance(
    day: int, expected: float
) -> None:
    assert model.extraterrestrial_irradiance(day) == pytest.approx(expected)


@pytest.mark.parametrize(("name", "poa", "air", "wind", "expected"), CELL_TEMPERATURE)
def test_cell_temperature_matches_sandia(
    name: str, poa: float, air: float, wind: float, expected: float
) -> None:
    assert model.cell_temperature(poa, air, wind, SANDIA[name]) == pytest.approx(
        expected
    )


@pytest.mark.parametrize(("irradiance", "cell", "expected"), DC_POWER)
def test_dc_power_matches_pvwatts(
    irradiance: float, cell: float, expected: float
) -> None:
    assert model.dc_power(irradiance, cell, 5000.0, -0.0035) == pytest.approx(expected)


@pytest.mark.parametrize(("dc", "expected"), INVERTER)
def test_inverter_matches_pvwatts_and_clips_at_its_rating(
    dc: float, expected: float
) -> None:
    assert model.inverter_ac_power(dc, 4000.0, 0.96) == pytest.approx(expected)


def test_inverter_curve_reports_what_clipping_removed() -> None:
    assert model.inverter_curve(6000.0, 4000.0, 0.96) > 4000.0
    assert model.inverter_curve(0.0, 4000.0, 0.96) == 0.0


def test_beam_ignores_a_sun_behind_the_array_and_the_sun_below_the_horizon() -> None:
    behind = model.plane_of_array(
        35, 0, 60, 180, model.Irradiance(600.0, 500.0, 120.0), 1350.0, 0.2
    )
    assert behind.beam == 0.0
    assert model.clear_sky(95.0, 0.0, 3.0, 1361.0) == model.Irradiance(0.0, 0.0, 0.0)


def _cos(degrees: float) -> float:
    from math import cos, radians

    return cos(radians(degrees))
