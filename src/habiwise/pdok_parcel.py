"""Find the cadastral parcel around one position (Kadaster, served by PDOK).

The Kadastrale Kaart gives an indication of where boundaries lie; it is shown to
help people recognise their home, never measured from.
"""

import json
from collections.abc import Callable
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener

from habiwise._provider_http import NoRedirects
from habiwise.solar_roof import GeoPoint, inside

ENDPOINT = (
    "https://api.pdok.nl/kadaster/brk-kadastrale-kaart/ogc/v1/collections/perceel/items"
)
ATTRIBUTION = "Perceel: Kadaster, via PDOK (CC BY 4.0)"
_MAX_BYTES = 2 * 1024 * 1024
_OPENER = build_opener(NoRedirects())


class ParcelUnavailable(ValueError):
    """No usable parcel boundary could be obtained."""


def _download(url: str) -> bytes:
    with _OPENER.open(url, timeout=10) as response:
        body: bytes = response.read(_MAX_BYTES + 1)
    return body


def fetch_parcel(
    latitude: float,
    longitude: float,
    download: Callable[[str], bytes] = _download,
) -> tuple[GeoPoint, ...]:
    """The outer boundary of the parcel containing the position; empty if none."""
    reach = 0.00002  # about 2 m: enough to select the parcels at this point
    query = urlencode(
        {
            "f": "json",
            "bbox": f"{longitude - reach:.7f},{latitude - reach:.7f},"
            f"{longitude + reach:.7f},{latitude + reach:.7f}",
            "limit": 10,
        }
    )
    try:
        body = download(f"{ENDPOINT}?{query}")
    except HTTPError as error:
        error.close()
        raise ParcelUnavailable("The parcel service is unavailable.") from None
    except (OSError, HTTPException):
        raise ParcelUnavailable("The parcel service is unavailable.") from None
    if len(body) > _MAX_BYTES:
        raise ParcelUnavailable("The parcel response is too large.")
    try:
        for feature in json.loads(body)["features"]:
            geometry = feature["geometry"]
            polygons = geometry["coordinates"]
            if geometry["type"] == "Polygon":
                polygons = [polygons]
            for polygon in polygons:
                ring = tuple((float(lat), float(lon)) for lon, lat, *_ in polygon[0])
                if inside((latitude, longitude), ring):
                    return ring
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        raise ParcelUnavailable("The parcel service returned bad data.") from None
    return ()
