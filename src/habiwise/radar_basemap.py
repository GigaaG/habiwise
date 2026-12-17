"""The public-domain base map of the Morning Studio radar, cut to the household's view.

`data/basemap_nl.json` holds simplified Natural Earth land, lake and place data for
the area of the KNMI radar grid (regenerate it with
`scripts/build_radar_basemap.py`). Here it is converted to kilometres east and
north of the household and clipped to the square the radar shows, so a snapshot
carries shapes and names but no coordinates.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from typing import Any

from habiwise.geometry import Point, plane

Ring = list[tuple[float, float]]
CHAR_WIDTH_KM = 1.6
LABEL_HEIGHT_KM = 3.6
"""Space a label needs on the map at the size the studio draws it (about 2.7 km high)."""
MAX_PLACES = 8
LABEL_MARGIN_KM = 3.0


def _cut(
    a: tuple[float, float], b: tuple[float, float], axis: int, at: float
) -> tuple[float, float]:
    t = (at - a[axis]) / (b[axis] - a[axis])
    return (
        (at, a[1] + t * (b[1] - a[1])) if axis == 0 else (a[0] + t * (b[0] - a[0]), at)
    )


def clip_ring(ring: Ring, west: float, south: float, east: float, north: float) -> Ring:
    """Sutherland-Hodgman clip of a closed ring to a rectangle."""
    edges: list[tuple[Callable[[tuple[float, float]], bool], int, float]] = [
        (lambda p: p[0] >= west, 0, west),
        (lambda p: p[0] <= east, 0, east),
        (lambda p: p[1] >= south, 1, south),
        (lambda p: p[1] <= north, 1, north),
    ]
    for inside, axis, at in edges:
        if not ring:
            break
        out: Ring = []
        previous = ring[-1]
        for point in ring:
            if inside(point):
                if not inside(previous):
                    out.append(_cut(previous, point, axis, at))
                out.append(point)
            elif inside(previous):
                out.append(_cut(previous, point, axis, at))
            previous = point
        ring = out
    return ring


def simplify(points: Sequence[tuple[float, float]], tolerance: float) -> Ring:
    """Douglas-Peucker, iterative."""
    if len(points) < 3:
        return list(points)
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        ax, ay = points[first]
        bx, by = points[last]
        length = math.hypot(bx - ax, by - ay)
        far, worst = -1, tolerance
        for i in range(first + 1, last):
            px, py = points[i]
            d = (
                math.hypot(px - ax, py - ay)
                if length == 0
                else abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length
            )
            if d > worst:
                far, worst = i, d
        if far >= 0:
            keep.add(far)
            stack += [(first, far), (far, last)]
    return [points[i] for i in sorted(keep)]


@dataclass(frozen=True)
class NamedPlace:
    name: str
    latitude: float
    longitude: float


def _basemap() -> dict[str, Any]:
    text = (
        resources.files("habiwise").joinpath("data/basemap_nl.json").read_text("utf-8")
    )
    document: dict[str, Any] = json.loads(text)
    return document


def _overlap(a: str, ax: float, ay: float, b: str, bx: float, by: float) -> bool:
    """Whether two place labels would overlap (labels sit just above their point)."""
    half_widths = (len(a) + len(b)) * CHAR_WIDTH_KM / 2 + 2.0
    return abs(ax - bx) < half_widths and abs(ay - by) < LABEL_HEIGHT_KM


def local_view(
    home: Point, radius_km: int, places: Sequence[NamedPlace] = ()
) -> dict[str, object]:
    """Land, lakes and place names within `radius_km` of `home`, in km east/north."""
    document = _basemap()

    def local(ring: Sequence[Sequence[float]]) -> Ring:
        out: Ring = []
        for lon, lat in ring:
            east, north = plane((lat, lon), home)
            out.append((east / 1000.0, north / 1000.0))
        return out

    def shapes(rings: Sequence[Sequence[Sequence[float]]]) -> list[list[list[float]]]:
        result = []
        for ring in rings:
            clipped = clip_ring(
                local(ring), -radius_km, -radius_km, radius_km, radius_km
            )
            if len(clipped) >= 3:
                result.append([[round(x, 2), round(y, 2)] for x, y in clipped])
        return result

    def km(latitude: float, longitude: float) -> tuple[float, float]:
        east, north = plane((latitude, longitude), home)
        return east / 1000.0, north / 1000.0

    candidates: list[tuple[str, float, float]] = []
    for place in places:
        candidates.append((place.name, *km(place.latitude, place.longitude)))
    for p in document["places"]:
        candidates.append((p["name"], *km(p["lat"], p["lon"])))
    shown: list[tuple[str, float, float]] = []
    limit = radius_km - LABEL_MARGIN_KM
    for name, x, y in candidates:
        if abs(x) > limit or abs(y) > limit:
            continue
        if math.hypot(x, y) < 3.0:
            continue  # the household marker sits there
        if any(
            name == oname or _overlap(name, x, y, oname, ox, oy)
            for oname, ox, oy in shown
        ):
            continue
        shown.append((name, x, y))
        if len(shown) == MAX_PLACES:
            break
    return {
        "land": shapes(document["land"]),
        "lakes": shapes(document["lakes"]),
        "places": [
            {"name": n, "x": round(x, 1), "y": round(y, 1)} for n, x, y in shown
        ],
        "attribution": "Natural Earth (publiek domein)",
    }
