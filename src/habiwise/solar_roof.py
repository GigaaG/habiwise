"""Provider-neutral roof geometry for the solar setup wizard.

Positions are WGS84 (latitude, longitude). Azimuths are clockwise from true
north. Nothing here contacts a provider; adapters supply `RoofSurface` values.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

type GeoPoint = tuple[float, float]


@dataclass(frozen=True, slots=True)
class RoofSurface:
    id: str
    outline: tuple[GeoPoint, ...]
    azimuth_deg: float | None
    """None for a flat surface, or when the direction cannot be trusted."""
    tilt_deg: float


def bearing(start: GeoPoint, end: GeoPoint) -> float:
    """Direction from `start` to `end` over a few hundred metres at most."""
    north = end[0] - start[0]
    east = (end[1] - start[1]) * math.cos(math.radians(start[0]))
    return math.degrees(math.atan2(east, north)) % 360.0


def inside(point: GeoPoint, polygon: Sequence[GeoPoint]) -> bool:
    """Even-odd test, adequate at the size of a building or parcel."""
    result = False
    lat, lon = point
    for (lat1, lon1), (lat2, lon2) in zip(
        polygon, [*polygon[1:], polygon[0]], strict=True
    ):
        if (lat1 > lat) != (lat2 > lat):
            if lon < lon1 + (lat - lat1) / (lat2 - lat1) * (lon2 - lon1):
                result = not result
    return result
