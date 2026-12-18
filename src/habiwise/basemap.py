"""A provider-neutral map background for the studio scenes, cut to one view.

A *viewport* is a rectangle in kilometres east and north of an origin (the
household for the weather radar, the middle of the routes for the commute). A
provider adapter, such as `pdok_brt`, turns its tiles into `Shape`s and `Label`s
in latitude and longitude. `compose` projects them with the same local plane that
places the radar cells and the routes, clips them to the viewport, ranks the
labels and returns plain JSON-able data. The studio only draws that data: no
provider, tile, coordinate or network request reaches the frontend.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from habiwise.geometry import Point, plane

SCHEMA = 2
Pair = tuple[float, float]

AREA_ROLES = ("land", "wood", "urban", "sea", "water")
LINE_ROLES = ("rail", "waterway", "regional", "main", "motorway")
"""Drawing order, bottom to top."""

TOP_INSET = 0.13
CORNER_WIDTH, CORNER_HEIGHT = 0.16, 0.2
"""Top right corner, as shares of the view width, kept free for the north arrow."""
"""Share of the view width kept free of labels at the top, where scenes put a badge."""
MAX_PLACES = 9
MAX_WATER_NAMES = 3
MAX_ROAD_NUMBERS = 4
MIN_AREA_DIVISOR = 50_000.0
"""Smallest drawn area in km2: the squared view width over this, so detail scales with the view."""


@dataclass(frozen=True)
class Viewport:
    """A rectangle in km east/north of `origin`."""

    origin: Point
    west: float
    south: float
    east: float
    north: float

    @classmethod
    def around(cls, origin: Point, half_width: float, half_height: float) -> Viewport:
        return cls(origin, -half_width, -half_height, half_width, half_height)

    @property
    def width(self) -> float:
        return self.east - self.west

    @property
    def height(self) -> float:
        return self.north - self.south

    def corners(self) -> list[Point]:
        """The four corners as latitude and longitude, via the local plane."""
        from habiwise.geometry import offset

        return [
            offset(self.origin, x * 1000.0, y * 1000.0)
            for x, y in (
                (self.west, self.south),
                (self.east, self.south),
                (self.east, self.north),
                (self.west, self.north),
            )
        ]


@dataclass(frozen=True)
class Shape:
    """Parts in latitude and longitude: rings for areas, open lines for lines.

    The rings of an area are one multi-polygon in the usual vector-tile order: a
    ring that winds like the first ring starts a new polygon, a ring that winds the
    opposite way is a hole in the polygon before it (an island in a lake, a lake in a
    wood). `compose` keeps that structure; losing it would fill every hole.
    """

    role: str
    parts: tuple[tuple[Point, ...], ...]


@dataclass(frozen=True)
class Label:
    """A name or road number at a position; a larger `rank` matters more."""

    role: str  # "place", "water" or "road"
    text: str
    position: Point
    rank: float = 0.0


@dataclass(frozen=True)
class Attribution:
    provider: str
    dataset: str
    licence: str
    text: str


def _intersect(a: Pair, b: Pair, axis: int, at: float) -> Pair:
    t = (at - a[axis]) / (b[axis] - a[axis])
    return (
        (at, a[1] + t * (b[1] - a[1])) if axis == 0 else (a[0] + t * (b[0] - a[0]), at)
    )


def clip_ring(
    ring: Sequence[Pair], box: tuple[float, float, float, float]
) -> list[Pair]:
    """Sutherland-Hodgman clip of a closed ring to (west, south, east, north)."""
    west, south, east, north = box
    edges = ((0, west, True), (0, east, False), (1, south, True), (1, north, False))
    current = list(ring)
    for axis, at, keep_above in edges:

        def inside(
            p: Pair, axis: int = axis, at: float = at, above: bool = keep_above
        ) -> bool:
            return p[axis] >= at if above else p[axis] <= at

        if not current:
            break
        out: list[Pair] = []
        previous = current[-1]
        for point in current:
            if inside(point):
                if not inside(previous):
                    out.append(_intersect(previous, point, axis, at))
                out.append(point)
            elif inside(previous):
                out.append(_intersect(previous, point, axis, at))
            previous = point
        current = out
    return current


def _clip_segment(
    a: Pair, b: Pair, box: tuple[float, float, float, float]
) -> tuple[Pair, Pair] | None:
    """Liang-Barsky: the part of a-b inside the box, or None."""
    west, south, east, north = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, a[0] - west),
        (dx, east - a[0]),
        (-dy, a[1] - south),
        (dy, north - a[1]),
    ):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return None
            t0 = max(t0, t)
        else:
            if t < t0:
                return None
            t1 = min(t1, t)
    return (a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy)


def clip_line(
    line: Sequence[Pair], box: tuple[float, float, float, float]
) -> list[list[Pair]]:
    """An open line cut to the box; it may fall apart into several pieces."""
    pieces: list[list[Pair]] = []
    current: list[Pair] = []
    for a, b in zip(line, line[1:], strict=False):
        cut = _clip_segment(a, b, box)
        if cut is None:
            if len(current) > 1:
                pieces.append(current)
            current = []
            continue
        start, end = cut
        if current and current[-1] == start:
            current.append(end)
        else:
            if len(current) > 1:
                pieces.append(current)
            current = [start, end]
    if len(current) > 1:
        pieces.append(current)
    return pieces


def simplify(points: Sequence[Pair], tolerance: float) -> list[Pair]:
    """Douglas-Peucker, iterative; `tolerance` in the units of the points."""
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


def _area(ring: Sequence[Pair]) -> float:
    return (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(ring, [*ring[1:], ring[0]], strict=False)
            )
        )
        / 2
    )


def _signed(ring: Sequence[Pair]) -> float:
    return sum(
        a[0] * b[1] - b[0] * a[1]
        for a, b in zip(ring, [*ring[1:], ring[0]], strict=False)
    )


def polygons(rings: Iterable[Sequence[Pair]]) -> list[list[Sequence[Pair]]]:
    """Group rings into polygons, each an outer ring followed by its holes."""
    grouped: list[list[Sequence[Pair]]] = []
    outer = 0.0
    for ring in rings:
        turn = _signed(ring)
        if turn == 0:
            continue
        if not grouped or turn * outer > 0:
            grouped.append([ring])
            outer = turn
        else:
            grouped[-1].append(ring)
    return grouped


def _round(points: Iterable[Pair]) -> list[list[float]]:
    return [[round(x, 2), round(y, 2)] for x, y in points]


def _overlaps(
    a: tuple[str, float, float], b: tuple[str, float, float], char: float, height: float
) -> bool:
    half = (len(a[0]) + len(b[0])) * char / 2 + char
    return abs(a[1] - b[1]) < half and abs(a[2] - b[2]) < height


def compose(
    viewport: Viewport,
    shapes: Iterable[Shape],
    labels: Iterable[Label],
    attribution: Attribution,
    *,
    keep_clear: Sequence[Pair] = (),
) -> dict[str, Any]:
    """The base map of one view in km east/north, ready to draw offline.

    `keep_clear` lists positions (km) that no label may cover, such as the home marker.
    """
    box = (viewport.west, viewport.south, viewport.east, viewport.north)

    def local(point: Point) -> Pair:
        east, north = plane(point, viewport.origin)
        return east / 1000.0, north / 1000.0

    smallest = viewport.width**2 / MIN_AREA_DIVISOR
    areas: dict[str, list[list[list[list[float]]]]] = {role: [] for role in AREA_ROLES}
    lines: dict[str, list[list[list[float]]]] = {role: [] for role in LINE_ROLES}
    for shape in shapes:
        if shape.role in areas:
            for polygon in polygons([[local(p) for p in part] for part in shape.parts]):
                outer = clip_ring(list(polygon[0]), box)
                if len(outer) < 3 or _area(outer) < smallest:
                    continue
                rings = [_round(outer)]
                for hole in polygon[1:]:
                    inner = clip_ring(list(hole), box)
                    if len(inner) >= 3 and _area(inner) >= smallest:
                        rings.append(_round(inner))
                areas[shape.role].append(rings)
        elif shape.role in lines:
            for part in shape.parts:
                for piece in clip_line([local(p) for p in part], box):
                    lines[shape.role].append(_round(piece))
    char = viewport.width / 50.0
    height = viewport.width / 18.0
    margin = viewport.width * 0.04
    inside = (
        viewport.west + margin,
        viewport.south + margin,
        viewport.east - margin,
        viewport.north - TOP_INSET * viewport.width,
    )
    placed: list[tuple[str, float, float]] = []
    places: list[dict[str, Any]] = []
    water: list[dict[str, Any]] = []
    roads: list[dict[str, Any]] = []
    ordered = sorted(labels, key=lambda item: -item.rank)
    for item in ordered:
        x, y = local(item.position)
        half = 0 if item.role == "road" else len(item.text) * char * 0.45
        if not (
            inside[0] + half <= x <= inside[2] - half and inside[1] <= y <= inside[3]
        ):
            continue
        if (
            x > viewport.east - CORNER_WIDTH * viewport.width
            and y > viewport.north - CORNER_HEIGHT * viewport.width
        ):
            continue  # the north arrow
        if any(math.hypot(x - kx, y - ky) < height for kx, ky in keep_clear):
            continue
        entry = (item.text, x, y)
        if item.role == "road":
            if len(roads) >= MAX_ROAD_NUMBERS or any(
                r["text"] == item.text
                and math.hypot(x - r["x"], y - r["y"]) < viewport.width / 4
                for r in roads
            ):
                continue
            roads.append({"text": item.text, "x": round(x, 1), "y": round(y, 1)})
            continue
        if any(o[0] == item.text or _overlaps(entry, o, char, height) for o in placed):
            continue
        if item.role == "place" and len(places) < MAX_PLACES:
            places.append({"name": item.text, "x": round(x, 1), "y": round(y, 1)})
        elif item.role == "water" and len(water) < MAX_WATER_NAMES:
            water.append({"name": item.text, "x": round(x, 1), "y": round(y, 1)})
        else:
            continue
        placed.append(entry)
    return {
        "schema": SCHEMA,
        "extentKm": {
            "west": round(viewport.west, 2),
            "south": round(viewport.south, 2),
            "east": round(viewport.east, 2),
            "north": round(viewport.north, 2),
        },
        "areas": areas,
        "lines": lines,
        "labels": {"places": places, "water": water, "roads": roads},
        "source": {
            "provider": attribution.provider,
            "dataset": attribution.dataset,
            "licence": attribution.licence,
        },
        "attribution": attribution.text,
    }
