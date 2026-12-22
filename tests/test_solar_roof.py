import pytest

from habiwise import rd
from habiwise.solar_roof import MatchStatus, RoofSurface, bearing, match_surface

LAT, LON = 52.1, 5.2
D = 0.0001  # about 11 m north, 7 m east


def square(lat: float, lon: float, size: float = D) -> tuple[tuple[float, float], ...]:
    return (
        (lat, lon),
        (lat, lon + size),
        (lat + size, lon + size),
        (lat + size, lon),
    )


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


def test_a_click_without_a_direction_is_rejected() -> None:
    with pytest.raises(ValueError):
        bearing((LAT, LON), (LAT, LON))


def test_a_drawing_on_one_roof_matches_it() -> None:
    east = RoofSurface("east", square(LAT, LON), 90, 35)
    west = RoofSurface("west", square(LAT, LON + D), 270, 35)
    match = match_surface(square(LAT + D / 4, LON + D / 4, D / 2), [west, east])
    assert (match.status, match.surface) == (MatchStatus.MATCHED, east)


def test_a_drawing_across_the_ridge_is_ambiguous() -> None:
    east = RoofSurface("east", square(LAT, LON), 90, 35)
    west = RoofSurface("west", square(LAT, LON + D), 270, 35)
    across = square(LAT + D / 4, LON + D * 0.75, D / 2)
    assert match_surface(across, [east, west]).status is MatchStatus.AMBIGUOUS


def test_no_overlap_or_no_area_is_no_match() -> None:
    roof = RoofSurface("a", square(LAT, LON), 90, 35)
    assert match_surface(square(LAT + 5 * D, LON), [roof]).status is MatchStatus.NONE
    assert match_surface(((LAT, LON),), [roof]).status is MatchStatus.NONE


def test_rd_round_trip_stays_within_a_metre() -> None:
    x, y = rd.from_wgs84(LAT, LON)
    assert rd.to_wgs84(x, y) == pytest.approx((LAT, LON), abs=1e-7)
