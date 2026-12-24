import pytest

from habiwise import rd
from habiwise.solar_roof import bearing, inside

LAT, LON = 52.1, 5.2
D = 0.0001  # about 11 m north, 7 m east


@pytest.mark.parametrize(
    ("north", "east", "expected"),
    [(D, 0, 0), (0, D, 90), (-D, 0, 180), (0, -D, 270)],
)
def test_bearing_is_clockwise_from_north(
    north: float, east: float, expected: float
) -> None:
    assert bearing((LAT, LON), (LAT + north, LON + east)) == pytest.approx(expected)


def test_bearing_accounts_for_latitude() -> None:
    # Equal ground distances north and east give exactly north-east.
    assert bearing((60.0, 5.0), (60.0 + D, 5.0 + 2 * D)) == pytest.approx(45, abs=0.01)


def test_a_point_is_inside_or_outside_an_outline() -> None:
    square = ((LAT, LON), (LAT, LON + D), (LAT + D, LON + D), (LAT + D, LON))
    assert inside((LAT + D / 2, LON + D / 2), square)
    assert not inside((LAT + 2 * D, LON + D / 2), square)


def test_rd_round_trip_stays_within_a_metre() -> None:
    x, y = rd.from_wgs84(LAT, LON)
    assert rd.to_wgs84(x, y) == pytest.approx((LAT, LON), abs=1e-7)
