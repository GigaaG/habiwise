"""Fetch one bounded, north-up aerial image from the PDOK ortho photo WMS.

The image is requested in Web Mercator (EPSG:3857), which is conformal with
true north up, so a direction drawn on it needs no grid correction.
"""

import math
from collections.abc import Callable
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener

from habiwise._provider_http import NoRedirects

ENDPOINT = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
LAYER = "Actueel_orthoHR"
ATTRIBUTION = "Luchtfoto: Beeldmateriaal Nederland, via PDOK (CC BY 4.0)"
SPANS_M = (25, 35, 50, 70, 100, 140, 200)
PIXELS = 1024
_EARTH_RADIUS = 6_378_137.0
_MAX_BYTES = 3 * 1024 * 1024
_OPENER = build_opener(NoRedirects())


class AerialUnavailable(ValueError):
    """No usable aerial image could be obtained."""


def covers(latitude: float, longitude: float) -> bool:
    return 50.6 <= latitude <= 53.7 and 3.1 <= longitude <= 7.3


def url_for(latitude: float, longitude: float, span_m: int) -> str:
    """A square of `span_m` ground metres centred on the position."""
    if span_m not in SPANS_M or not covers(latitude, longitude):
        raise AerialUnavailable("No aerial image is available for this view.")
    x = _EARTH_RADIUS * math.radians(longitude)
    y = _EARTH_RADIUS * math.asinh(math.tan(math.radians(latitude)))
    half = span_m / math.cos(math.radians(latitude)) / 2
    query = urlencode(
        {
            "service": "WMS",
            "version": "1.3.0",
            "request": "GetMap",
            "layers": LAYER,
            "styles": "",
            "crs": "EPSG:3857",
            "bbox": f"{x - half:.2f},{y - half:.2f},{x + half:.2f},{y + half:.2f}",
            "width": PIXELS,
            "height": PIXELS,
            "format": "image/jpeg",
        }
    )
    return f"{ENDPOINT}?{query}"


def _download(url: str) -> bytes:
    with _OPENER.open(url, timeout=10) as response:
        body: bytes = response.read(_MAX_BYTES + 1)
    return body


def fetch_aerial(
    latitude: float,
    longitude: float,
    span_m: int,
    download: Callable[[str], bytes] = _download,
) -> bytes:
    url = url_for(latitude, longitude, span_m)
    try:
        body = download(url)
    except HTTPError as error:
        error.close()
        raise AerialUnavailable("PDOK aerial imagery is unavailable.") from None
    except (OSError, HTTPException):
        raise AerialUnavailable("PDOK aerial imagery is unavailable.") from None
    # WMS reports errors as XML with status 200.
    if len(body) > _MAX_BYTES or not body.startswith(b"\xff\xd8\xff"):
        raise AerialUnavailable("PDOK returned no usable image.")
    return body
