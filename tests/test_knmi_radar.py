"""KNMI radar adapter: file layout, projection, honest missing data, bounded requests."""

import socket
from collections.abc import Sequence
from datetime import timedelta
from urllib.error import HTTPError

import numpy as np
import pytest
from _radar_support import (
    LATITUDE,
    LINK,
    LISTING,
    LONGITUDE,
    NAME,
    NORTH_10KM_CELL,
    STORAGE,
    Opener,
    forecast_file,
)

from habiwise import knmi_radar
from habiwise.knmi_radar import RadarFile, RadarUnavailable, read_region
from habiwise.precipitation import Kind

HOME = (LATITUDE, LONGITUDE)
KEY = "k" * 20


def region(data: bytes, radius: int = 40) -> knmi_radar.RadarRegion:
    return read_region(RadarFile(NAME, data), HOME, radius)


def test_projection_matches_the_corners_of_the_real_knmi_grid() -> None:
    projection = knmi_radar.Projection.from_proj4(
        "+proj=stere +lat_0=90 +lon_0=0 +lat_ts=60 +a=6378137 +b=6356752 +units=km"
    )
    corners = {  # product corners reported by KNMI in the real file (lon, lat)
        (0.0, 49.362064): (0.0, -4415.0),
        (0.0, 55.973602): (0.0, -3650.0),
        (10.856453, 55.388973): (700.0, -3650.0),
        (9.0093, 48.8953): (700.0, -4415.0),
    }
    for (lon, lat), (x, y) in corners.items():
        px, py = projection.forward(np.float64(lat), np.float64(lon))
        assert (px, py) == (pytest.approx(x, abs=0.01), pytest.approx(y, abs=0.01))


def test_the_series_and_labels_come_from_the_household_cell() -> None:
    values: Sequence[float | None] = [0.0, 0.0, 1.2, 6.0] + [0.0] * 21
    result = region(forecast_file(values))
    steps = result.nowcast.steps
    assert len(steps) == 25 and result.frames[0].kind is Kind.OBSERVED
    assert [s.kind for s in steps].count(Kind.OBSERVED) == 1
    assert steps[0].valid_at.minute == 0 and steps[24].valid_at.hour == 10
    assert [s.intensity_mm_per_hour for s in steps[:4]] == [0.0, 0.0, 1.2, 6.0]
    assert result.nowcast.analysis_at == steps[0].valid_at
    assert result.home_cell == (332, 428)


def test_missing_cells_stay_missing_and_dry_is_not_missing() -> None:
    values: Sequence[float | None] = [0.0, None] + [0.0] * 23
    result = region(forecast_file(values))
    assert result.nowcast.steps[1].intensity_mm_per_hour is None
    assert result.nowcast.steps[0].intensity_mm_per_hour == 0.0
    middle = len(result.frames[1].rows) // 2
    assert result.frames[1].rows[middle][middle] == "."  # the household cell itself
    assert result.frames[1].rows[middle][middle + 3] == "0"  # dry is not no data


def test_map_is_north_up_centred_on_home_and_cut_to_the_radius() -> None:
    result = region(forecast_file(), radius=20)
    rows = result.frames[0].rows
    assert len(rows) == 41 and all(len(row) == 41 for row in rows)
    assert rows[20 - 10][20] == "5"  # 10 km north of home, 5 mm/h: class 5
    assert rows[20 + 10][20] == "0"
    assert NORTH_10KM_CELL == (331, 418)


def test_cells_outside_the_grid_are_no_data() -> None:
    far_west = (LATITUDE, 0.05)  # inside the grid, but 40 km square reaches outside
    result = read_region(RadarFile(NAME, forecast_file()), far_west, 40)
    assert result.frames[0].rows[40][0] == "."


@pytest.mark.parametrize(
    "data",
    [
        forecast_file(images=24),
        forecast_file(parameter=b"REFLECTIVITY_[DBZ]"),
        forecast_file(gap_after=3),
        b"not an hdf5 file",
    ],
)
def test_unexpected_files_are_refused(data: bytes) -> None:
    with pytest.raises(RadarUnavailable) as error:
        region(data)
    assert error.value.reason == "unsupported-format"


def test_a_household_outside_the_grid_is_refused_without_a_request() -> None:
    assert knmi_radar.covers(HOME)
    assert not knmi_radar.covers((40.4, -3.7))
    with pytest.raises(RadarUnavailable, match="outside-coverage"):
        read_region(RadarFile(NAME, forecast_file()), (40.4, -3.7), 20)


def test_the_radius_is_bounded() -> None:
    with pytest.raises(ValueError):
        region(forecast_file(), radius=200)


def test_one_listing_one_link_one_download_and_the_key_stays_off_storage() -> None:
    data = forecast_file()
    opener = Opener(data)
    name, size = knmi_radar.latest_filename(KEY, opener=opener)
    file = knmi_radar.download(KEY, name, opener=opener)
    assert (name, size, file.data) == (NAME, len(data), data)
    assert opener.urls == [LISTING, LINK, STORAGE]
    headers = [dict(r.header_items()) for r in opener.requests]
    assert headers[0]["Authorization"] == KEY and headers[1]["Authorization"] == KEY
    assert "Authorization" not in headers[2]
    assert all("habiwise" in h["User-agent"] for h in headers)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (401, "credentials-rejected"),
        (403, "credentials-rejected"),
        (429, "rate-limited"),
        (302, "redirect"),
        (503, "server-error"),
        (404, "http-404"),
        (TimeoutError(), "timeout"),
        (ConnectionResetError(), "network"),
        (b"[]", "malformed"),
        (b"not json", "malformed"),
        (b'{"files": [{"filename": "../etc/passwd"}]}', "malformed"),
        (b'{"files": []}', "malformed"),
    ],
)
def test_failures_are_classified_and_never_retried(answer: object, reason: str) -> None:
    opener = Opener()
    opener.answers[LISTING] = answer
    with pytest.raises(RadarUnavailable) as error:
        knmi_radar.latest_filename(KEY, opener=opener)
    assert error.value.reason == reason
    assert len(opener.requests) == 1


def test_rate_limit_keeps_the_retry_after_delay() -> None:
    def refuse(request: object, timeout: float) -> None:
        raise HTTPError("u", 429, "x", {"Retry-After": "120"}, None)  # type: ignore[arg-type]

    with pytest.raises(RadarUnavailable) as error:
        knmi_radar.latest_filename(KEY, opener=refuse)
    assert error.value.retry_after == timedelta(seconds=120)


def test_download_link_must_be_https_and_the_file_size_is_capped() -> None:
    opener = Opener(b"x")
    opener.answers[LINK] = b'{"temporaryDownloadUrl": "http://plain.example.org/f"}'
    with pytest.raises(RadarUnavailable, match="malformed"):
        knmi_radar.download(KEY, NAME, opener=opener)
    big = Opener(b"x" * (knmi_radar.MAX_FILE_BYTES + 1))
    with pytest.raises(RadarUnavailable, match="too-large"):
        knmi_radar.download(KEY, NAME, opener=big)


def test_reading_a_file_makes_no_network_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("network"))
    region(forecast_file())
