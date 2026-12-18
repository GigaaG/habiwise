"""The shared base map: tile decoding, RD alignment, caching, composition, radar use."""

import gzip
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _mvt_support import TileOpener, layer, sample_tile
from _radar_support import LATITUDE, LONGITUDE

from habiwise import basemap, mvt, pdok_brt, rd
from habiwise.geometry import Point, offset, plane

NOW = datetime(2026, 12, 17, 8, 3, tzinfo=UTC)
HOME = (LATITUDE, LONGITUDE)


# -- decoding and projection --------------------------------------------------------


def test_the_decoder_reads_layers_features_and_properties() -> None:
    layers = mvt.decode(sample_tile())
    lake = layers["waterdeelvlak"].features[0]
    assert lake.kind == "polygon" and lake.properties["vistext"] == "meer, plas"
    assert layers["wegdeellijn"].features[0].parts == (((0, 3000), (4096, 3100)),)
    town = layers["annotaties"].features[0]
    assert town.properties == {
        "vistext": "plaatsnamen",
        "label": "Teststad",
        "size": 10.0,
    }


@pytest.mark.parametrize("data", [b"\x0a", b"\x1a\xff\xff\xff\xff\x0f", b"\x07"])
def test_the_decoder_rejects_malformed_tiles(data: bytes) -> None:
    with pytest.raises(mvt.MvtError):
        mvt.decode(data)


def test_rd_matches_the_published_reference_points_in_both_directions() -> None:
    # The Amersfoort origin of the transformation, and a point in Amsterdam.
    assert rd.to_wgs84(155_000, 463_000) == pytest.approx(
        (52.1551744, 5.38720621), abs=1e-7
    )
    lat, lon = rd.to_wgs84(121_394, 487_316)
    assert (lat, lon) == pytest.approx((52.3727, 4.8937), abs=2e-4)
    x, y = rd.from_wgs84(lat, lon)
    assert (x, y) == pytest.approx((121_394, 487_316), abs=0.01)


def test_the_tile_grid_matches_pdoks_definition() -> None:
    assert pdok_brt.tile_size_m(0) == pytest.approx(880_803.84)
    # Level 5, tile (row 15, column 14) holds RD (121000, 487000): checked against the
    # grid published by PDOK (origin -285401.92, 903401.92).
    assert pdok_brt.tiles_for((121_000, 487_000, 121_000, 487_000), 5) == [(15, 14)]


def test_the_zoom_keeps_a_view_within_sixteen_tiles() -> None:
    view = basemap.Viewport.around(HOME, 40.5, 40.5)
    bounds = pdok_brt._bounds(view)
    zoom = pdok_brt.choose_zoom(bounds)
    assert zoom >= 5 and len(pdok_brt.tiles_for(bounds, zoom)) <= pdok_brt.MAX_TILES
    huge = pdok_brt._bounds(basemap.Viewport.around(HOME, 150, 150))
    with pytest.raises(pdok_brt.BasemapUnavailable, match="too-large"):
        pdok_brt.choose_zoom(huge)


# -- the cache and the request ----------------------------------------------------


def store(
    tmp_path: Path, opener: TileOpener | None, *, download: bool = True
) -> pdok_brt.TileStore:
    return pdok_brt.TileStore(tmp_path / "tiles", NOW, download=download, opener=opener)


def test_a_tile_is_downloaded_once_decompressed_and_kept_for_thirty_days(
    tmp_path: Path,
) -> None:
    opener = TileOpener()
    first = store(tmp_path, opener)
    assert first.get(5, 15, 14) == sample_tile()
    assert opener.urls == [f"{pdok_brt.API}/5/15/14?f=mvt"]
    assert opener.requests[0].get_header("User-agent") == pdok_brt.USER_AGENT
    again = store(tmp_path, opener)
    assert again.get(5, 15, 14) == sample_tile()
    assert len(opener.requests) == 1  # a cached tile costs no request
    path = tmp_path / "tiles" / "5-15-14.mvt"
    old = (NOW - timedelta(days=31)).timestamp()
    os.utime(path, (old, old))
    store(tmp_path, opener).get(5, 15, 14)
    assert len(opener.requests) == 2  # older than 30 days: fetched again


def test_without_permission_to_download_a_missing_tile_is_unavailable(
    tmp_path: Path,
) -> None:
    opener = TileOpener()
    with pytest.raises(pdok_brt.BasemapUnavailable, match="not-downloaded"):
        store(tmp_path, opener, download=False).get(5, 15, 14)
    assert not opener.requests


@pytest.mark.parametrize(
    ("fail", "reason"),
    [
        (429, "rate-limited"),
        (503, "server-error"),
        (404, "http-404"),
        (OSError(), "network"),
    ],
)
def test_a_failed_request_is_reported_by_code_and_not_retried(
    tmp_path: Path, fail: int | Exception, reason: str
) -> None:
    opener = TileOpener(fail=fail)
    with pytest.raises(pdok_brt.BasemapUnavailable, match=reason):
        store(tmp_path, opener).get(5, 15, 14)
    assert len(opener.requests) == 1


def test_a_tile_that_is_too_large_or_damaged_is_refused(tmp_path: Path) -> None:
    bomb = gzip.compress(b"\x00" * (pdok_brt.MAX_TILE_BYTES + 10))
    opener = TileOpener()
    opener.data = bomb
    with pytest.raises(pdok_brt.BasemapUnavailable, match="too-large"):
        store(tmp_path, opener).get(5, 15, 14)
    opener.data = b"\x1f\x8bbroken"
    with pytest.raises(pdok_brt.BasemapUnavailable, match="malformed"):
        store(tmp_path, opener).get(5, 15, 14)


# -- alignment and composition --------------------------------------------------------


def test_a_feature_lands_where_its_coordinates_say_relative_to_the_origin(
    tmp_path: Path,
) -> None:
    """A tile point at a known position must come out where the radar plane puts it."""
    target = offset(HOME, 12_300.0, -7_700.0)  # 12.3 km east, 7.7 km south of home
    x, y = rd.from_wgs84(*target)
    zoom, size = 5, pdok_brt.tile_size_m(5)
    ((row, col),) = pdok_brt.tiles_for((x, y, x, y), zoom)
    tx = round((x - pdok_brt.ORIGIN_X - col * size) / size * 4096)
    ty = round((pdok_brt.ORIGIN_Y - row * size - y) / size * 4096)
    one = layer(
        "annotaties",
        "point",
        [({"vistext": "plaatsnamen", "label": "Doel", "size": 9.0}, [[(tx, ty)]])],
    )
    layers = mvt.decode(one)
    shapes, labels = list(pdok_brt._shapes_and_labels(layers, zoom, row, col)), []
    labels = [item for item in shapes if isinstance(item, basemap.Label)]
    view = basemap.Viewport.around(HOME, 30.0, 30.0)
    composed = basemap.compose(view, [], labels, pdok_brt.ATTRIBUTION)
    place = composed["labels"]["places"][0]
    east, north = plane(target, HOME)
    assert (place["x"], place["y"]) == pytest.approx(
        (east / 1000, north / 1000), abs=0.1
    )


def test_areas_and_lines_are_clipped_to_the_viewport_and_small_areas_dropped() -> None:
    view = basemap.Viewport.around((52.0, 5.0), 10.0, 10.0)
    far = offset((52.0, 5.0), 30_000.0, 0.0)
    near = offset((52.0, 5.0), 2_000.0, 0.0)
    wide = (offset(near, -40_000.0, 0.0), offset(near, 40_000.0, 0.0))
    ring = tuple(
        offset((52.0, 5.0), dx, dy)
        for dx, dy in (
            (-30000, -30000),
            (30000, -30000),
            (30000, 30000),
            (-30000, 30000),
        )
    )
    speck = tuple(
        offset((52.0, 5.0), dx, dy) for dx, dy in ((0, 0), (50, 0), (50, 50), (0, 50))
    )
    composed = basemap.compose(
        view,
        [
            basemap.Shape("land", (ring,)),
            basemap.Shape("water", (speck,)),
            basemap.Shape("motorway", (wide, (far, offset(far, 1000.0, 0.0)))),
        ],
        [],
        pdok_brt.ATTRIBUTION,
    )
    assert composed["areas"]["water"] == []
    xs = [p[0] for p in composed["areas"]["land"][0][0]]
    assert min(xs) == pytest.approx(-10.0) and max(xs) == pytest.approx(10.0)
    assert len(composed["lines"]["motorway"]) == 1  # the far road is outside
    line = composed["lines"]["motorway"][0]
    assert line[0][0] == pytest.approx(-10.0) and line[-1][0] == pytest.approx(10.0)


def test_holes_stay_holes_and_a_second_outer_ring_starts_a_new_polygon() -> None:
    # Vector tiles wind outer rings one way and holes the other way.
    def square(x: float, y: float, size: float, clockwise: bool) -> tuple[Point, ...]:
        corners = [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]
        ordered = corners[::-1] if clockwise else corners
        return tuple(offset((52.0, 5.0), cx * 1000, cy * 1000) for cx, cy in ordered)

    view = basemap.Viewport.around((52.0, 5.0), 20.5, 20.5)
    sea = basemap.Shape(
        "sea",
        (
            square(-15, -15, 30, False),  # open water
            square(-3, -3, 6, True),  # an island in it
            square(-1, -1, 2, False),  # a second outer ring: a lone sandbank
        ),
    )
    composed = basemap.compose(view, [sea], [], pdok_brt.ATTRIBUTION)
    polygons = composed["areas"]["sea"]
    assert [len(rings) for rings in polygons] == [2, 1]
    assert basemap.polygons([r for rings in polygons for r in rings]) == [
        [r for r in rings] for rings in polygons
    ]


@pytest.mark.parametrize("kind", ["zee", "droogvallend"])
def test_the_sea_and_tidal_flats_are_water_drawn_over_the_land_with_islands_open(
    tmp_path: Path, kind: str
) -> None:
    # PDOK's "nederland" polygon is an underlay that covers the whole tile, sea
    # included. Only the water classes make the sea; islands are holes in them.
    square = [(0, 0), (4096, 0), (4096, 4096), (0, 4096), (0, 0)]
    open_sea = [(0, 0), (2000, 0), (2000, 4096), (0, 4096), (0, 0)]
    island = [(500, 500), (500, 1500), (1500, 1500), (1500, 500), (500, 500)]
    tile = layer(
        "nederland", "polygon", [({"vistext": "onderlegger Nederland"}, [square])]
    ) + layer("waterdeelvlak", "polygon", [({"vistext": kind}, [open_sea, island])])
    document = pdok_brt.view(
        store(tmp_path, TileOpener(tile)),
        basemap.Viewport.around(HOME, 20.5, 20.5),
        "2026-12-17T09:03:00+01:00",
    )
    assert document["areas"]["land"]
    assert document["areas"]["water"] == []
    assert any(len(rings) == 2 for rings in document["areas"]["sea"])


def test_labels_do_not_overlap_cover_the_home_marker_or_repeat() -> None:
    view = basemap.Viewport.around((52.0, 5.0), 40.0, 40.0)

    def at(
        name: str, east: float, north: float, rank: float, role: str = "place"
    ) -> basemap.Label:
        return basemap.Label(
            role, name, offset((52.0, 5.0), east * 1000, north * 1000), rank
        )

    composed = basemap.compose(
        view,
        [],
        [
            at("Grote Stad", 10, 10, 11),
            at("Kleine Stad", 11, 10.5, 9),  # overlaps the larger town
            at("Thuisdorp", 0.5, 0.5, 10),  # under the home marker
            at("Elders", -10, -10, 9),
            at("Elders", 20, 20, 9),  # same name twice
            at("Buiten", 90, 0, 9),  # outside the view
            at("A12", 5, 5, 0, "road"),
            at("A12", 6, 5, 0, "road"),
        ],
        pdok_brt.ATTRIBUTION,
        keep_clear=[(0.0, 0.0)],
    )
    assert [p["name"] for p in composed["labels"]["places"]] == ["Grote Stad", "Elders"]
    assert [r["text"] for r in composed["labels"]["roads"]] == ["A12"]


# -- the adapter and the radar use it -----------------------------------------------------


def test_the_adapter_turns_tiles_into_roles_and_names(tmp_path: Path) -> None:
    opener = TileOpener()
    document = pdok_brt.view(
        store(tmp_path, opener),
        basemap.Viewport.around(HOME, 20.5, 20.5),
        "2026-12-17T09:03:00+01:00",
    )
    assert document["schema"] == basemap.SCHEMA and document["builtAt"].startswith(
        "2026"
    )
    assert document["areas"]["land"] and document["lines"]["motorway"]
    assert (
        document["lines"]["regional"] == [] and document["lines"]["main"] == []
    )  # straat: not drawn
    labels = document["labels"]
    assert any(p["name"] == "Teststad" for p in labels["places"])
    assert any(r["text"] == "A99" for r in labels["roads"])
    assert document["attribution"] == "Kaartgegevens: Kadaster (BRT), via PDOK"
    text = json.dumps(document)
    assert str(LATITUDE) not in text and "52.12" not in text


def test_a_view_outside_the_netherlands_is_not_requested(tmp_path: Path) -> None:
    opener = TileOpener()
    with pytest.raises(pdok_brt.BasemapUnavailable, match="outside-coverage"):
        pdok_brt.view(
            store(tmp_path, opener), basemap.Viewport.around((48.85, 2.35), 20, 20), "x"
        )  # Paris
    assert not opener.requests


def test_reuse_needs_the_current_schema_and_thirty_days() -> None:
    built = NOW - timedelta(days=29)
    fresh = {"schema": basemap.SCHEMA, "builtAt": built.isoformat()}
    assert pdok_brt.reusable(fresh, NOW)
    assert not pdok_brt.reusable(
        {**fresh, "builtAt": (NOW - timedelta(days=31)).isoformat()}, NOW
    )
    assert not pdok_brt.reusable({**fresh, "schema": 0}, NOW)
    assert not pdok_brt.reusable({"schema": basemap.SCHEMA}, NOW)
    assert not pdok_brt.reusable(None, NOW)
