"""Read roof surfaces near one position from the experimental 3DBAG API.

Direction and slope are computed from each roof polygon itself (its outward
normal in RD coordinates), then corrected from RD grid north to true north. The
documented `b3_azimut` and `b3_hellingshoek` attributes are only a cross-check:
a surface whose attributes disagree with its geometry gets no direction.
"""

import json
import math
import re
from collections.abc import Callable, Sequence
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from habiwise import rd
from habiwise._provider_http import NoRedirects
from habiwise.solar_roof import RoofSurface, bearing

# `latest` serves the newest 3DBAG release; unversioned paths were retired with
# v20261215 and now redirect to an archive.
ENDPOINT = "https://api.3dbag.nl/latest/features/collections/pand/items"
# The server answers with links under the release it served.
_PAGE = re.compile(
    r"https://api\.3dbag\.nl/(latest|v[0-9]{8})/features/collections/pand/items\?[^#\s]*"
)
ATTRIBUTION = "© 3DBAG by tudelft3d and 3DGI"
ATTRIBUTION_URL = "https://docs.3dbag.nl/en/copyright/"
RADIUS_M = 15.0
FLAT_TILT_DEG = 5.0
_MAX_BYTES = 4 * 1024 * 1024
_MAX_PAGES = 5
# The limit counts buildings and their parts, so ask well above a small box.
_PAGE_SIZE = 100
_MAX_SURFACES = 400
_DISAGREEMENT_DEG = 15.0
_OPENER = build_opener(NoRedirects())

type Vector = tuple[float, float, float]


class RoofsUnavailable(ValueError):
    """No usable roof geometry could be obtained."""


def _download(url: str) -> bytes:
    # api.3dbag.nl answers 403 to urllib's default client name.
    request = Request(url, headers={"User-Agent": "Habiwise"})
    with _OPENER.open(request, timeout=15) as response:
        body: bytes = response.read(_MAX_BYTES + 1)
    return body


def fetch_roofs(
    latitude: float,
    longitude: float,
    download: Callable[[str], bytes] = _download,
) -> tuple[RoofSurface, ...]:
    x, y = rd.from_wgs84(latitude, longitude)
    box = f"{x - RADIUS_M:.0f},{y - RADIUS_M:.0f},{x + RADIUS_M:.0f},{y + RADIUS_M:.0f}"
    url: str | None = f"{ENDPOINT}?{urlencode({'bbox': box, 'limit': _PAGE_SIZE})}"
    surfaces: list[RoofSurface] = []
    try:
        for _ in range(_MAX_PAGES):
            if url is None:
                break
            body = download(url)
            if len(body) > _MAX_BYTES:
                raise RoofsUnavailable("The 3DBAG response is too large.")
            document = json.loads(body)
            surfaces.extend(parse_roofs(document))
            url = _next_page(document)
    except HTTPError as error:
        error.close()
        raise RoofsUnavailable("3DBAG is unavailable.") from None
    except (OSError, HTTPException):
        raise RoofsUnavailable("3DBAG is unavailable.") from None
    except RoofsUnavailable:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
        raise RoofsUnavailable("3DBAG returned an unexpected response.") from None
    return tuple(surfaces[:_MAX_SURFACES])


def _next_page(document: dict[str, object]) -> str | None:
    """The server's own next page, only when it stays on the same endpoint."""
    links = document.get("links", [])
    assert isinstance(links, list)
    for link in links:
        if link.get("rel") == "next" and _PAGE.fullmatch(str(link.get("href"))):
            return str(link["href"])
    return None


def parse_roofs(document: dict[str, object]) -> tuple[RoofSurface, ...]:
    """CityJSONFeature collection to roof surfaces, from the LoD 2.2 geometry."""
    shared = document.get("metadata")
    features = document.get("features", [document.get("feature")])
    assert isinstance(features, list)
    surfaces: list[RoofSurface] = []
    for feature in features:
        transform = feature.get("transform") or shared["transform"]  # type: ignore[index]
        scale, move = transform["scale"], transform["translate"]
        vertices = [
            (
                v[0] * scale[0] + move[0],
                v[1] * scale[1] + move[1],
                v[2] * scale[2] + move[2],
            )
            for v in feature["vertices"]
        ]
        for name, item in feature["CityObjects"].items():
            for geometry in item.get("geometry", []):
                if str(geometry.get("lod")) != "2.2":
                    continue
                surfaces.extend(_roofs_of(name, geometry, vertices))
                if len(surfaces) > _MAX_SURFACES:
                    return tuple(surfaces[:_MAX_SURFACES])
    return tuple(surfaces)


def _roofs_of(
    name: str, geometry: dict[str, object], vertices: Sequence[Vector]
) -> list[RoofSurface]:
    boundaries = geometry["boundaries"]
    semantics = geometry["semantics"]
    assert isinstance(boundaries, list) and isinstance(semantics, dict)
    values = semantics["values"]
    if geometry.get("type") == "Solid":
        boundaries = [face for shell in boundaries for face in shell]
        values = [value for shell in values for value in shell]
    roofs = []
    for index, (face, value) in enumerate(zip(boundaries, values, strict=True)):
        if value is None or semantics["surfaces"][value]["type"] != "RoofSurface":
            continue
        ring = [vertices[i] for i in face[0]]
        surface = _surface(f"{name}-{index}", ring, semantics["surfaces"][value])
        if surface is not None:
            roofs.append(surface)
    return roofs


def _surface(
    identifier: str, ring: Sequence[Vector], attributes: dict[str, object]
) -> RoofSurface | None:
    if len(ring) < 3:
        return None
    nx = ny = nz = 0.0
    # Newell's method: robust for polygons with many, nearly collinear points.
    for (x1, y1, z1), (x2, y2, z2) in zip(ring, [*ring[1:], ring[0]], strict=True):
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-6:
        return None
    if nz < 0:
        nx, ny, nz = -nx, -ny, -nz
    tilt = math.degrees(math.acos(min(1.0, nz / length)))
    grid = math.degrees(math.atan2(nx, ny)) % 360.0
    azimuth = None
    if tilt >= FLAT_TILT_DEG and _agrees(attributes, grid, tilt):
        azimuth = (grid + _grid_north(ring[0][0], ring[0][1])) % 360.0
    outline = tuple(rd.to_wgs84(x, y) for x, y, _ in ring)
    return RoofSurface(identifier, outline, azimuth, tilt)


def _agrees(attributes: dict[str, object], grid: float, tilt: float) -> bool:
    slope = attributes.get("b3_hellingshoek")
    if isinstance(slope, (int, float)) and abs(slope - tilt) > _DISAGREEMENT_DEG:
        return False
    azimuth = attributes.get("b3_azimut")
    if isinstance(azimuth, (int, float)):
        return abs((azimuth - grid + 180) % 360 - 180) <= _DISAGREEMENT_DEG
    return True


def _grid_north(x: float, y: float) -> float:
    """True azimuth of RD grid north at this position, in degrees."""
    angle = bearing(rd.to_wgs84(x, y), rd.to_wgs84(x, y + 100.0))
    return (angle + 180.0) % 360.0 - 180.0
