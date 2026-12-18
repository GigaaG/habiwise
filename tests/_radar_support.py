"""Fictional KNMI radar files and a fake opener for the radar tests.

The files copy the structure of a real `radar_forecast` 2.0 file (checked on
2026-12-17): 25 `PRECIP_[MM]` images of 765 x 700 uint16 cells, 0.01 mm per 5
minutes, 65534 for missing data, one `image_datetime_valid` per image.
"""

import io
import json
import os
import platform
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError

import numpy as np

from habiwise.knmi_radar import API


def _import_h5py() -> Any:
    """Import h5py without its platform probe spawning `uname`.

    h5py reads `platform.uname()`, whose lazy processor field runs `uname -p` in a
    child process on Linux. The network-isolation harness allows only Python
    children, so the import supplies the five fields from `os.uname()` instead.
    """
    original = platform.uname
    if sys.platform != "win32":
        five = tuple(getattr(os, "uname")()[:5])  # noqa: B009
        setattr(platform, "uname", lambda: five)  # noqa: B010
    try:
        import h5py
    finally:
        setattr(platform, "uname", original)  # noqa: B010
    return h5py


h5py = _import_h5py()

NOW = datetime(2026, 12, 17, 8, 3, tzinfo=UTC)
BASE = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
NAME = "RAD_NL25_RAC_FM_202612170800.h5"
LATITUDE, LONGITUDE = 52.123456, 4.654321
HOME_CELL = (332, 428)  # column, row; pinned with an independent pyproj calculation
NORTH_10KM_CELL = (331, 418)
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
PROJ4 = (
    "+proj=stere +lat_0=90 +lon_0=0 +lat_ts=60 +a=6378137 +b=6356752 "
    "+x_0=0 +y_0=0 +units=km"
)
MISSING = 65534
LISTING = f"{API}/datasets/radar_forecast/versions/2.0/files?maxKeys=1&sorting=desc&orderBy=lastModified"
LINK = f"{API}/datasets/radar_forecast/versions/2.0/files/{NAME}/url"
STORAGE = "https://storage.example.org/radar/file.h5"


def stamp(moment: datetime) -> bytes:
    return (
        f"{moment.day:02d}-{MONTHS[moment.month - 1]}-{moment.year};"
        f"{moment:%H:%M:%S}.000"
    ).encode()


def forecast_file(
    home_mm_per_hour: Sequence[float | None] | float = 0.0,
    *,
    base: datetime = BASE,
    images: int = 25,
    parameter: bytes = b"PRECIP_[MM]",
    gap_after: int | None = None,
) -> bytes:
    """A file whose household cell follows `home_mm_per_hour` (one value per step)."""
    series: Sequence[float | None] = (
        [home_mm_per_hour] * images
        if isinstance(home_mm_per_hour, float | int)
        else home_mm_per_hour
    )
    out = io.BytesIO()
    with h5py.File(out, "w") as f:
        f.create_group("overview").attrs["number_image_groups"] = np.array(
            [images], dtype=np.int32
        )
        geo = f.create_group("geographic")
        for key, value in {
            "geo_number_columns": 700,
            "geo_number_rows": 765,
            "geo_column_offset": 0.0,
            "geo_row_offset": 3650.0,
            "geo_pixel_size_x": 1.0,
            "geo_pixel_size_y": -1.0,
        }.items():
            geo.attrs[key] = np.array([value])
        geo.attrs["geo_pixel_def"] = np.bytes_(b"LU")
        geo.attrs["geo_dim_pixel"] = np.bytes_(b"KM,KM")
        geo.create_group("map_projection").attrs["projection_proj4_params"] = np.bytes_(
            PROJ4.encode()
        )
        for index in range(images):
            step = index + (1 if gap_after is not None and index > gap_after else 0)
            group = f.create_group(f"image{index + 1}")
            group.attrs["image_datetime_valid"] = np.bytes_(
                stamp(base + timedelta(minutes=5 * step))
            )
            group.attrs["image_geo_parameter"] = np.bytes_(parameter)
            calibration = group.create_group("calibration")
            calibration.attrs["calibration_formulas"] = np.bytes_(
                b"GEO=0.010000*PV+0.000000"
            )
            calibration.attrs["calibration_missing_data"] = np.array([65534])
            calibration.attrs["calibration_out_of_image"] = np.array([65535])
            grid = np.zeros((765, 700), dtype=np.uint16)
            grid[416:420, 330:333] = 42  # 5.04 mm/h about 10 km north of home
            home = series[index]
            col, row = HOME_CELL
            grid[row, col] = MISSING if home is None else round(home / 12 / 0.01)
            group.create_dataset("image_data", data=grid, compression="gzip")
    return out.getvalue()


class _Response:
    def __init__(self, data: bytes) -> None:
        self.status = 200
        self._data = data

    def read(self, limit: int = -1) -> bytes:
        return self._data[: limit if limit >= 0 else None]

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class Opener:
    """Answers per URL with bytes, a status code or an exception; records requests."""

    def __init__(self, data: bytes | None = None, name: str = NAME) -> None:
        listing = {"files": [{"filename": name, "size": len(data or b"")}]}
        self.answers: dict[str, Any] = {
            LISTING: json.dumps(listing).encode(),
            LINK.replace(NAME, name): json.dumps(
                {"temporaryDownloadUrl": STORAGE}
            ).encode(),
        }
        if data is not None:
            self.answers[STORAGE] = data
        self.requests: list[Any] = []

    def __call__(self, request: Any, timeout: float) -> _Response:
        self.requests.append(request)
        answer = self.answers[request.full_url]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            raise HTTPError(request.full_url, answer, "x", {}, None)  # type: ignore[arg-type]
        return _Response(answer)

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]
