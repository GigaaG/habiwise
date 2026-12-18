"""Small planar geometry for matching events to a route.

Distances use a local flat plane in metres around the point of interest. That is
accurate to well under a metre over the few hundred metres that matter when
deciding whether an event lies on a road, and needs no dependency.
"""

import math
from collections.abc import Sequence

Point = tuple[float, float]  # latitude, longitude in degrees (WGS84)

_METRES_PER_DEGREE_LATITUDE = 110_540.0
_METRES_PER_DEGREE_LONGITUDE_AT_EQUATOR = 111_320.0


def plane(point: Point, origin: Point) -> tuple[float, float]:
    """Return the east and north offset of `point` from `origin`, in metres."""
    return (
        (point[1] - origin[1])
        * math.cos(math.radians(origin[0]))
        * _METRES_PER_DEGREE_LONGITUDE_AT_EQUATOR,
        (point[0] - origin[0]) * _METRES_PER_DEGREE_LATITUDE,
    )


def heading(dx: float, dy: float) -> float:
    """Compass heading in degrees (0 north, 90 east) of an east/north offset."""
    return math.degrees(math.atan2(dx, dy)) % 360.0


def angle_between(a: float, b: float) -> float:
    """Smallest absolute difference between two headings, 0 to 180 degrees."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _segment(route: Sequence[Point], index: int, point: Point) -> tuple[float, float]:
    """Distance in metres from `point` to one route segment and that segment's heading."""
    ax, ay = plane(route[index], point)
    bx, by = plane(route[index + 1], point)
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
    return math.hypot(ax + t * dx, ay + t * dy), heading(dx, dy)


def nearest_on_route(route: Sequence[Point], point: Point) -> tuple[float, int, float]:
    """Return (distance in metres, segment index, route heading) to a polyline.

    A route with fewer than two points has no segment: the distance is infinite.
    """
    best = (math.inf, 0, 0.0)
    for index in range(len(route) - 1):
        distance, route_heading = _segment(route, index, point)
        if distance < best[0]:
            best = (distance, index, route_heading)
    return best


class RouteIndex:
    """A grid over the segments of a route for fast nearest-segment queries.

    A national event list has thousands of vertices and a long route thousands of
    segments; testing every pair is slow. Queries only look at the cells around
    the point, so they are exact for distances up to `MAX_DISTANCE`.
    """

    CELL = 0.003  # degrees: about 330 m of latitude and 200 m of longitude in NL
    MAX_DISTANCE = 150.0

    def __init__(self, route: Sequence[Point]) -> None:
        self._route = tuple(route)
        self._cells: dict[tuple[int, int], list[int]] = {}
        for index in range(len(self._route) - 1):
            (lat_a, lon_a), (lat_b, lon_b) = self._route[index], self._route[index + 1]
            for x in range(
                self._cell(min(lat_a, lat_b)), self._cell(max(lat_a, lat_b)) + 1
            ):
                for y in range(
                    self._cell(min(lon_a, lon_b)), self._cell(max(lon_a, lon_b)) + 1
                ):
                    self._cells.setdefault((x, y), []).append(index)

    @classmethod
    def _cell(cls, degrees: float) -> int:
        return math.floor(degrees / cls.CELL)

    def nearest(self, point: Point, limit: float) -> tuple[float, int, float] | None:
        """Nearest segment within `limit` metres as (distance, index, heading)."""
        if limit > self.MAX_DISTANCE:
            raise ValueError("The limit exceeds the grid's reach.")
        x, y = self._cell(point[0]), self._cell(point[1])
        best: tuple[float, int, float] | None = None
        seen: set[int] = set()
        for cell in ((x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1)):
            for index in self._cells.get(cell, ()):
                if index in seen:
                    continue
                seen.add(index)
                distance, route_heading = _segment(self._route, index, point)
                if distance <= limit and (best is None or distance < best[0]):
                    best = (distance, index, route_heading)
        return best


def offset(origin: Point, east_m: float, north_m: float) -> Point:
    """Inverse of `plane`: the latitude and longitude `east_m`, `north_m` from `origin`."""
    return (
        origin[0] + north_m / _METRES_PER_DEGREE_LATITUDE,
        origin[1]
        + east_m
        / (math.cos(math.radians(origin[0])) * _METRES_PER_DEGREE_LONGITUDE_AT_EQUATOR),
    )
