"""Provider-neutral roof geometry for the solar setup wizard.

Positions are WGS84 (latitude, longitude). Azimuths are clockwise from true
north. Nothing here contacts a provider; adapters supply `RoofSurface` values.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

type GeoPoint = tuple[float, float]

_METRES_PER_DEGREE = 111_320.0
MIN_ARROW_M = 0.5
_MIN_SHARE = 0.5
_MIN_LEAD = 0.25
_GRID = 20


@dataclass(frozen=True, slots=True)
class RoofSurface:
    id: str
    outline: tuple[GeoPoint, ...]
    azimuth_deg: float | None
    """None for a flat surface, or when the direction cannot be trusted."""
    tilt_deg: float


class MatchStatus(StrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class Match:
    status: MatchStatus
    surface: RoofSurface | None = None


def bearing(start: GeoPoint, end: GeoPoint) -> float:
    """Direction from `start` to `end` over a few hundred metres at most."""
    east, north = _offset(start, end)
    if math.hypot(east, north) < MIN_ARROW_M:
        raise ValueError("The direction arrow is too short.")
    return math.degrees(math.atan2(east, north)) % 360.0


def match_surface(
    outline: Sequence[GeoPoint], surfaces: Sequence[RoofSurface]
) -> Match:
    """Find the one roof surface a drawn panel outline lies on.

    A match needs at least half of the drawn area on one surface, clearly more
    than on any other. Anything else is reported, never guessed.
    """
    if len(outline) < 3:
        return Match(MatchStatus.NONE)
    samples = _samples(outline)
    if not samples:
        return Match(MatchStatus.NONE)
    shares = sorted(
        (
            (
                sum(_inside(point, surface.outline) for point in samples)
                / len(samples),
                index,
            )
            for index, surface in enumerate(surfaces)
        ),
        reverse=True,
    )
    if not shares or shares[0][0] == 0:
        return Match(MatchStatus.NONE)
    best, index = shares[0]
    second = shares[1][0] if len(shares) > 1 else 0.0
    if best < _MIN_SHARE or best - second < _MIN_LEAD:
        return Match(MatchStatus.AMBIGUOUS)
    return Match(MatchStatus.MATCHED, surfaces[index])


def _offset(origin: GeoPoint, point: GeoPoint) -> tuple[float, float]:
    north = (point[0] - origin[0]) * _METRES_PER_DEGREE
    east = (
        (point[1] - origin[1]) * _METRES_PER_DEGREE * math.cos(math.radians(origin[0]))
    )
    return east, north


def _samples(outline: Sequence[GeoPoint]) -> list[GeoPoint]:
    """An even grid over the drawing, so a share approximates an area share."""
    lats = [point[0] for point in outline]
    lons = [point[1] for point in outline]
    points = (
        (
            min(lats) + (max(lats) - min(lats)) * (row + 0.5) / _GRID,
            min(lons) + (max(lons) - min(lons)) * (column + 0.5) / _GRID,
        )
        for row in range(_GRID)
        for column in range(_GRID)
    )
    return [point for point in points if _inside(point, outline)]


def _inside(point: GeoPoint, polygon: Sequence[GeoPoint]) -> bool:
    inside = False
    lat, lon = point
    for (lat1, lon1), (lat2, lon2) in zip(
        polygon, [*polygon[1:], polygon[0]], strict=True
    ):
        if (lat1 > lat) != (lat2 > lat):
            if lon < lon1 + (lat - lat1) / (lat2 - lat1) * (lon2 - lon1):
                inside = not inside
    return inside
