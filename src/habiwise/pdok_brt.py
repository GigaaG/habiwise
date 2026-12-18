"""PDOK BRT Achtergrondkaart as the base map: vector tiles, cached for 30 days.

The BRT Achtergrondkaart (Kadaster, derived from the BRT/TOP10NL, CC BY 4.0, no key)
is served by PDOK as Mapbox vector tiles in the Dutch RD grid (`NetherlandsRDNewQuad`,
256-pixel tiles, level 0 = 880.8 km). Vector tiles were chosen over the raster WMTS
because the studio restyles them (dark, subtle, names, road classes, lakes) and
draws them offline as SVG, where raster tiles would carry PDOK's own colours and
labels. The tile set carries water, land, built-up area, woods, railways, road
classes, place names, lake names and motorway numbers; it has no N-road numbers.

One tile is 100 to 170 KB at the levels used here. A view needs at most 16 tiles,
each fetched once and kept in a cache directory for 30 days; the processed view
is stored by the caller, so scene rotation, radar animation and the five-minute
radar or commute refreshes never touch PDOK. Requests are sequential, send a
descriptive User-Agent, are never retried and stop at the first failure.
"""

from __future__ import annotations

import os
import zlib
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from habiwise import mvt, rd
from habiwise._provider_http import NoRedirects
from habiwise.basemap import (
    SCHEMA,
    Attribution,
    Label,
    Shape,
    Viewport,
    compose,
    simplify,
)

API = "https://api.pdok.nl/kadaster/brt-achtergrondkaart/ogc/v1/tiles/NetherlandsRDNewQuad"
USER_AGENT = "habiwise-basemap/0.1 (personal household display)"
ATTRIBUTION = Attribution(
    "PDOK",
    "BRT Achtergrondkaart",
    "CC BY 4.0",
    "Kaartgegevens: Kadaster (BRT), via PDOK",
)
MAX_AGE = timedelta(days=30)
MAX_TILES = 16
MIN_ZOOM, MAX_ZOOM = 4, 7
MAX_TILE_BYTES = 2 * 1024 * 1024
TIMEOUT = 20.0
ORIGIN_X, ORIGIN_Y = -285_401.92, 903_401.92
LEVEL0_CELL = 3440.64  # metres per pixel; a tile is 256 pixels
MIN_WATER_NAME_M2 = 3e7
"""Only lakes and seas of 30 km2 or more are named; ponds stay unnamed."""
TOLERANCE_M = 90.0
"""Simplification in the tile, well under a pixel at the sizes the studio draws."""

_AREA = {
    "meer, plas": "water",
    "waterloop": "water",
    "zee": "sea",
    "droogvallend": "sea",
    "bos": "wood",
    "bebouwd gebied": "urban",
}
_ROAD = {
    "autosnelweg": "motorway",
    "autosnelweg op brug": "motorway",
    "autosnelweg in tunnel": "motorway",
    "hoofdweg": "main",
    "hoofdweg op brug": "main",
    "hoofdweg in tunnel": "main",
    "regionale weg": "regional",
    "regionale weg op brug": "regional",
    "regionale weg in tunnel": "regional",
}


class BasemapUnavailable(Exception):
    """The map cannot be built. `reason` is a short code, never provider text."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# -- the tile grid ---------------------------------------------------------------


def tile_size_m(zoom: int) -> float:
    return float(256 * LEVEL0_CELL / 2**zoom)


def tiles_for(
    bounds: tuple[float, float, float, float], zoom: int
) -> list[tuple[int, int]]:
    """(row, column) of the tiles that cover RD bounds (min x, min y, max x, max y)."""
    size = tile_size_m(zoom)
    last = 2**zoom - 1
    col0 = max(0, min(last, int((bounds[0] - ORIGIN_X) // size)))
    col1 = max(0, min(last, int((bounds[2] - ORIGIN_X) // size)))
    row0 = max(0, min(last, int((ORIGIN_Y - bounds[3]) // size)))
    row1 = max(0, min(last, int((ORIGIN_Y - bounds[1]) // size)))
    return [(r, c) for r in range(row0, row1 + 1) for c in range(col0, col1 + 1)]


def choose_zoom(bounds: tuple[float, float, float, float]) -> int:
    """The most detailed level that needs at most `MAX_TILES` tiles."""
    for zoom in range(MAX_ZOOM, MIN_ZOOM - 1, -1):
        if len(tiles_for(bounds, zoom)) <= MAX_TILES:
            return zoom
    raise BasemapUnavailable("too-large")


def _bounds(view: Viewport) -> tuple[float, float, float, float]:
    points = [rd.from_wgs84(*corner) for corner in view.corners()]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def covers(view: Viewport) -> bool:
    """Whether the view lies within the Netherlands' RD grid (the tile set's extent)."""
    x0, y0, x1, y1 = _bounds(view)
    return -7_000 <= x0 and x1 <= 300_000 and 289_000 <= y0 and y1 <= 629_000


# -- the cache and the one request kind -------------------------------------------


class TileStore:
    """Raw tiles in one directory, each valid for 30 days."""

    def __init__(
        self,
        directory: Path,
        now: datetime,
        *,
        download: bool,
        opener: Callable[..., Any] | None = None,
    ):
        self.directory = directory
        self.now = now
        self.download = download
        self.opener = opener
        self.requests = 0

    def _path(self, zoom: int, row: int, col: int) -> Path:
        return self.directory / f"{zoom}-{row}-{col}.mvt"

    def _fresh(self, path: Path) -> bool:
        try:
            age = self.now.timestamp() - path.stat().st_mtime
        except OSError:
            return False
        return 0 <= age < MAX_AGE.total_seconds()

    def get(self, zoom: int, row: int, col: int) -> bytes:
        path = self._path(zoom, row, col)
        if self._fresh(path):
            try:
                return path.read_bytes()
            except OSError:
                pass
        if not self.download:
            raise BasemapUnavailable("not-downloaded")
        data = self._fetch(zoom, row, col)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".part")
            temporary.write_bytes(data)
            temporary.replace(path)
            stamp = self.now.timestamp()
            os.utime(path, (stamp, stamp))  # the tile is as old as this download
        except OSError:
            pass  # a cache that cannot be written only costs a later request
        return data

    def _fetch(self, zoom: int, row: int, col: int) -> bytes:
        url = f"{API}/{zoom}/{row}/{col}?f=mvt"
        open_url = self.opener or build_opener(NoRedirects()).open
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.mapbox-vector-tile",
        }
        self.requests += 1
        try:
            with open_url(Request(url, headers=headers), timeout=TIMEOUT) as response:
                if response.status != 200:
                    raise BasemapUnavailable(f"http-{response.status}")
                data: bytes = response.read(MAX_TILE_BYTES + 1)
        except HTTPError as error:
            code = error.code
            error.close()
            if code == 429:
                raise BasemapUnavailable("rate-limited") from None
            raise BasemapUnavailable(
                "server-error" if code >= 500 else f"http-{code}"
            ) from None
        except TimeoutError:
            raise BasemapUnavailable("timeout") from None
        except (OSError, HTTPException):
            raise BasemapUnavailable("network") from None
        if len(data) > MAX_TILE_BYTES:
            raise BasemapUnavailable("too-large")
        return _plain(data)


def _plain(data: bytes) -> bytes:
    """Undo gzip, bounded, when the server compressed the tile."""
    if data[:2] != b"\x1f\x8b":
        return data
    try:
        inflater = zlib.decompressobj(31)
        plain = inflater.decompress(data, MAX_TILE_BYTES + 1)
    except zlib.error:
        raise BasemapUnavailable("malformed") from None
    if len(plain) > MAX_TILE_BYTES or inflater.unconsumed_tail:
        raise BasemapUnavailable("too-large")
    return plain


# -- tile to neutral shapes -------------------------------------------------------


def _shapes_and_labels(
    layers: dict[str, mvt.Layer], zoom: int, row: int, col: int
) -> Iterator[Shape | Label]:
    size = tile_size_m(zoom)

    def to_wgs(point: tuple[float, float], extent: int) -> tuple[float, float]:
        x = ORIGIN_X + col * size + point[0] / extent * size
        y = ORIGIN_Y - row * size - point[1] / extent * size
        return rd.to_wgs84(x, y)

    for name, layer in layers.items():
        tolerance = TOLERANCE_M / size * layer.extent
        if name in (
            "nederland",
            "terreinvlak",
            "waterdeelvlak",
            "wegdeellijn",
            "spoorbaandeellijn",
        ):
            for feature in layer.features:
                kind = str(feature.properties.get("vistext", ""))
                if name == "nederland":
                    role = "land"
                elif name == "terreinvlak":
                    role = _AREA.get(kind, "")
                    if role == "water":
                        role = ""
                elif name == "waterdeelvlak":
                    role = _AREA.get(kind, "")
                elif name == "wegdeellijn":
                    role = _ROAD.get(kind, "")
                else:
                    role = "rail" if kind == "treinspoor" else ""
                if not role:
                    continue
                parts = tuple(
                    tuple(to_wgs(p, layer.extent) for p in simplify(part, tolerance))
                    for part in feature.parts
                    if len(part) >= 2
                )
                if parts:
                    yield Shape(role, parts)
        elif name == "annotaties":
            for feature in layer.features:
                kind = str(feature.properties.get("vistext", ""))
                text = feature.properties.get("label")
                if not isinstance(text, str) or not feature.parts:
                    continue
                position = to_wgs(feature.parts[0][0], layer.extent)
                if kind == "plaatsnamen":
                    importance = feature.properties.get("size")
                    rank = (
                        float(importance)
                        if isinstance(importance, int | float)
                        else 0.0
                    )
                    yield Label("place", text, position, rank)
                elif kind.endswith("wegnummers"):
                    yield Label("road", text, position, 0.0)
        elif name == "waterdeelvlak_label":
            for feature in layer.features:
                text = feature.properties.get("naam")
                area = feature.properties.get("area")
                if (
                    isinstance(text, str)
                    and isinstance(area, int | float)
                    and area >= MIN_WATER_NAME_M2
                    and feature.parts
                ):
                    ring = feature.parts[0]
                    middle = (
                        sum(p[0] for p in ring) / len(ring),
                        sum(p[1] for p in ring) / len(ring),
                    )
                    yield Label(
                        "water", text, to_wgs(middle, layer.extent), float(area) / 1e9
                    )


def read_shapes(store: TileStore, view: Viewport) -> tuple[list[Shape], list[Label]]:
    """The neutral shapes and labels of every tile the view needs."""
    if not covers(view):
        raise BasemapUnavailable("outside-coverage")
    bounds = _bounds(view)
    zoom = choose_zoom(bounds)
    shapes: list[Shape] = []
    labels: list[Label] = []
    for row, col in tiles_for(bounds, zoom):
        try:
            layers = mvt.decode(store.get(zoom, row, col))
        except mvt.MvtError:
            raise BasemapUnavailable("malformed") from None
        for item in _shapes_and_labels(layers, zoom, row, col):
            if isinstance(item, Shape):
                shapes.append(item)
            else:
                labels.append(item)
    return shapes, labels


def view(
    store: TileStore,
    viewport: Viewport,
    built_at: str,
    *,
    extra_places: Sequence[Label] = (),
    keep_clear: Sequence[tuple[float, float]] = ((0.0, 0.0),),
) -> dict[str, Any]:
    """The composed base map of `viewport`, or `BasemapUnavailable`."""
    shapes, labels = read_shapes(store, viewport)
    document = compose(
        viewport,
        shapes,
        [*labels, *extra_places],
        ATTRIBUTION,
        keep_clear=keep_clear,
    )
    document["builtAt"] = built_at
    return document


def reusable(document: object, now: datetime) -> bool:
    """Whether a stored base map is of the current schema and younger than 30 days."""
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        return False
    try:
        built = datetime.fromisoformat(str(document["builtAt"]))
    except (KeyError, ValueError):
        return False
    return timedelta(0) <= now - built < MAX_AGE
