"""PDOK aerial and 3DBAG adapters against fabricated responses."""

import io
import json
import math
from typing import Any
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from habiwise import bag3d, pdok_aerial, pdok_parcel, rd

JPEG = b"\xff\xd8\xff\xe0 fake"
LAT, LON = 52.1, 5.2


def test_aerial_request_is_a_bounded_square_in_web_mercator() -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        return JPEG

    assert pdok_aerial.fetch_aerial(LAT, LON, 50, download) == JPEG
    query = parse_qs(urlsplit(urls[0]).query)
    west, south, east, north = map(float, query["bbox"][0].split(","))
    assert query["crs"] == ["EPSG:3857"]
    assert east - west == pytest.approx(north - south, abs=0.02)
    # 50 ground metres are longer in Mercator units away from the equator.
    assert east - west == pytest.approx(50 / math.cos(math.radians(LAT)), abs=0.02)


@pytest.mark.parametrize(("lat", "span"), [(48.8, 50), (LAT, 5000)])
def test_aerial_refuses_other_places_and_sizes(lat: float, span: int) -> None:
    with pytest.raises(pdok_aerial.AerialUnavailable):
        pdok_aerial.url_for(lat, LON, span)


@pytest.mark.parametrize("body", [b"<ServiceException/>", JPEG + b"x" * 4_000_000])
def test_aerial_refuses_unusable_bodies(body: bytes) -> None:
    with pytest.raises(pdok_aerial.AerialUnavailable):
        pdok_aerial.fetch_aerial(LAT, LON, 50, lambda url: body)


def test_aerial_outage_is_reported_without_the_position() -> None:
    def download(url: str) -> bytes:
        raise URLError("down")

    with pytest.raises(pdok_aerial.AerialUnavailable) as caught:
        pdok_aerial.fetch_aerial(LAT, LON, 50, download)
    assert str(LAT) not in str(caught.value)


def roof_document(
    faces: list[list[tuple[float, float, float]]],
    attributes: list[dict[str, float]] | None = None,
    solid: bool = False,
) -> dict[str, Any]:
    """One CityJSON feature; face corners are metres from an RD origin."""
    x, y = (round(value) for value in rd.from_wgs84(LAT, LON))
    vertices: list[list[int]] = []
    boundaries = []
    for face in faces:
        start = len(vertices)
        vertices += [[round(v * 1000) for v in corner] for corner in face]
        boundaries.append([list(range(start, len(vertices)))])
    surfaces = [
        {"type": "RoofSurface", **(attributes[i] if attributes else {})}
        for i in range(len(faces))
    ]
    values = list(range(len(faces)))
    geometry = {
        "lod": "2.2",
        "type": "Solid" if solid else "MultiSurface",
        "boundaries": [boundaries] if solid else boundaries,
        "semantics": {"surfaces": surfaces, "values": [values] if solid else values},
    }
    return {
        "metadata": {
            "transform": {"scale": [0.001] * 3, "translate": [x, y, 0]},
        },
        "features": [
            {
                "vertices": vertices,
                "CityObjects": {"pand-1": {"geometry": [geometry]}},
            }
        ],
    }


# A 35 degree roof falling towards grid east, and its twin falling west.
RISE = 4 * math.tan(math.radians(35))
TOP = 3 + RISE
EAST = [(4.0, 0.0, 3.0), (4.0, 8.0, 3.0), (0.0, 8.0, TOP), (0.0, 0.0, TOP)]
WEST = [(-4.0, 8.0, 3.0), (-4.0, 0.0, 3.0), (0.0, 0.0, TOP), (0.0, 8.0, TOP)]
FLAT = [(0.0, 0.0, 3.0), (4.0, 0.0, 3.0), (4.0, 4.0, 3.0), (0.0, 4.0, 3.0)]


@pytest.mark.parametrize("solid", [False, True])
def test_direction_and_slope_come_from_the_roof_polygon(solid: bool) -> None:
    east, west, flat = bag3d.parse_roofs(roof_document([EAST, WEST, FLAT], solid=solid))
    assert east.tilt_deg == pytest.approx(35, abs=0.1)
    # Grid north differs from true north by less than two degrees here.
    assert east.azimuth_deg == pytest.approx(90, abs=2)
    assert west.azimuth_deg == pytest.approx(270, abs=2)
    assert flat.azimuth_deg is None
    assert flat.tilt_deg == pytest.approx(0)
    assert east.outline[0] == pytest.approx((LAT, LON), abs=2e-4)


def test_grid_north_is_corrected_to_true_north() -> None:
    (surface,) = bag3d.parse_roofs(roof_document([EAST]))
    assert surface.azimuth_deg is not None
    # West of the 5.39 degree RD central meridian grid north lies west of true.
    assert surface.azimuth_deg < 90
    assert surface.azimuth_deg == pytest.approx(89.85, abs=0.1)


@pytest.mark.parametrize(
    ("attributes", "trusted"),
    [
        ({"b3_azimut": 92.0, "b3_hellingshoek": 34.0}, True),
        ({"b3_azimut": 270.0, "b3_hellingshoek": 35.0}, False),
        ({"b3_azimut": 90.0, "b3_hellingshoek": 5.0}, False),
    ],
)
def test_conflicting_attributes_withhold_the_direction(
    attributes: dict[str, float], trusted: bool
) -> None:
    (surface,) = bag3d.parse_roofs(roof_document([EAST], [attributes]))
    assert (surface.azimuth_deg is not None) is trusted


def test_roof_request_is_a_small_rd_box() -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        return json.dumps(roof_document([EAST])).encode()

    assert len(bag3d.fetch_roofs(LAT, LON, download)) == 1
    west, south, east, north = map(
        float, parse_qs(urlsplit(urls[0]).query)["bbox"][0].split(",")
    )
    assert (east - west, north - south) == (30, 30)


def test_roof_requests_name_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Request] = []

    def open_(request: Request, timeout: float) -> io.BytesIO:
        opened.append(request)
        return io.BytesIO(json.dumps(roof_document([EAST])).encode())

    monkeypatch.setattr(bag3d._OPENER, "open", open_)
    assert len(bag3d.fetch_roofs(LAT, LON)) == 1
    assert opened[0].get_header("User-agent") == "Habiwise"


def test_roof_pages_are_followed_only_on_the_same_service() -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        document = roof_document([EAST])
        following = (
            "https://api.3dbag.nl/v20261215/features/collections/pand/items?offset=11"
            if len(urls) == 1
            else "https://elsewhere.example/items"
        )
        document["links"] = [{"rel": "next", "href": following}]
        return json.dumps(document).encode()

    assert len(bag3d.fetch_roofs(LAT, LON, download)) == 2
    assert [url.split("?")[1] for url in urls[1:]] == ["offset=11"]


def test_roof_paging_is_bounded() -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        document = roof_document([EAST])
        document["links"] = [{"rel": "next", "href": url}]  # never ends
        return json.dumps(document).encode()

    bag3d.fetch_roofs(LAT, LON, download)
    assert len(urls) == 5


@pytest.mark.parametrize(
    "body", [b"not json", b"[]", b'{"features": [{}]}', b"x" * 5_000_000]
)
def test_unexpected_roof_responses_are_unavailable(body: bytes) -> None:
    with pytest.raises(bag3d.RoofsUnavailable):
        bag3d.fetch_roofs(LAT, LON, lambda url: body)


def parcel_document(*rings: list[list[float]]) -> bytes:
    features = [
        {"geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}
        for ring in rings
    ]
    return json.dumps({"features": features}).encode()


def ring(west: float, south: float) -> list[list[float]]:
    d = 0.001
    return [[west, south], [west + d, south], [west + d, south + d], [west, south + d]]


def test_only_the_parcel_holding_the_position_is_returned() -> None:
    body = parcel_document(ring(5.3, 52.1), ring(LON - 0.0005, LAT - 0.0005))
    outline = pdok_parcel.fetch_parcel(LAT, LON, lambda url: body)
    assert outline[0] == (LAT - 0.0005, LON - 0.0005)
    assert pdok_parcel.fetch_parcel(48.0, LON, lambda url: body) == ()


@pytest.mark.parametrize("body", [b"nope", b'{"features": [{}]}'])
def test_unexpected_parcel_responses_are_unavailable(body: bytes) -> None:
    with pytest.raises(pdok_parcel.ParcelUnavailable):
        pdok_parcel.fetch_parcel(LAT, LON, lambda url: body)
