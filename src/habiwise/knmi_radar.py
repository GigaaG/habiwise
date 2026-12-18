"""KNMI two-hour radar nowcast: one HDF5 file through the Open Data API.

Dataset `radar_forecast` 2.0 (CC BY 4.0) holds a deterministic pySTEPS forecast on
the 700 x 765 km KNMI grid (1 km cells, polar stereographic), updated every five
minutes. One file holds 25 images, five-minute precipitation sums for +0 to +120
minutes, initialised from the KNMI real-time radar/gauge accumulation (RTCOR-5m).
KNMI calls all 25 steps forecast. Image 1 (+0) is initialised from RTCOR-5m, so it
is treated as the latest radar-derived analysis (labelled `observed` in the model,
"analyse" in the studio, never a gauge or point measurement); the rest is predicted. One download gives the local series and every map frame, so a refresh
costs one file listing, one download link and one download.

The Open Data API needs its own API key (`HABIWISE_KNMI_OPEN_DATA_API_KEY`); the
EDR and Notification keys do not authorize it. The file layout was checked
against a real file (see docs/integrations/knmi-radar.md). Nothing here retries.
"""

from __future__ import annotations

import io
import json
import math
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener

from habiwise import local_credentials
from habiwise._provider_http import NoRedirects, retry_after_value
from habiwise.geometry import Point, offset
from habiwise.precipitation import (
    MAX_PLAUSIBLE_MM_PER_HOUR,
    STEP,
    Kind,
    Nowcast,
    Source,
    Step,
)

API_KEY_ENV = "HABIWISE_KNMI_OPEN_DATA_API_KEY"
MISSING_KEY_MESSAGE = (
    "The rain radar needs a KNMI Open Data API key: set "
    "HABIWISE_KNMI_OPEN_DATA_API_KEY in the environment or the credential file. "
    "The KNMI EDR and Notification keys do not work for this API."
)
DATASET = "radar_forecast"
VERSION = "2.0"
API = "https://api.dataplatform.knmi.nl/open-data/v1"
USER_AGENT = "habiwise-radar/0.1 (personal household display)"
SOURCE = Source(
    "KNMI",
    DATASET,
    VERSION,
    "CC BY 4.0",
    "Bron: KNMI, 5-minuten neerslagverwachting (radar_forecast 2.0)",
)
IMAGES = 25
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_JSON_BYTES = 64 * 1024
TIMEOUT = 20
LEVELS = (0.1, 0.5, 1.0, 2.5, 5.0, 7.5, 10.0, 20.0, 50.0)
"""Lower limits in mm/h of the map classes 1 to 9; class 0 is dry, `.` is no data."""
MAX_RADIUS_KM = 80
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.h5")
_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
_CALIBRATION = re.compile(r"GEO=([-+0-9.eE]+)\*PV\+([-+0-9.eE]+)")


class RadarUnavailable(Exception):
    """The radar data cannot be used. `reason` is a short code, never a message."""

    def __init__(self, reason: str, retry_after: timedelta | datetime | None = None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


def load_api_key(credentials: Path | None = None) -> str:
    """Return the Open Data API key from the environment or credential file, or ''."""
    local_credentials.load_environment([API_KEY_ENV], credentials)
    return os.environ.get(API_KEY_ENV, "")


# -- requests -------------------------------------------------------------------


@dataclass(frozen=True)
class RadarFile:
    filename: str
    data: bytes


def _get(
    url: str,
    headers: dict[str, str],
    limit: int,
    opener: Callable[..., Any] | None,
) -> bytes:
    open_url = opener or build_opener(NoRedirects()).open
    try:
        with open_url(Request(url, headers=headers), timeout=TIMEOUT) as response:
            if response.status != 200:
                raise RadarUnavailable(f"http-{response.status}")
            data: bytes = response.read(limit + 1)
    except HTTPError as error:
        code = error.code
        wait = retry_after_value(error.headers.get("Retry-After"))
        error.close()
        if code in (401, 403):
            raise RadarUnavailable("credentials-rejected") from None
        if code == 429:
            raise RadarUnavailable("rate-limited", wait) from None
        if 300 <= code < 400:
            raise RadarUnavailable("redirect") from None
        raise RadarUnavailable(
            "server-error" if code >= 500 else f"http-{code}"
        ) from None
    except TimeoutError:
        raise RadarUnavailable("timeout") from None
    except (OSError, HTTPException):
        raise RadarUnavailable("network") from None
    if len(data) > limit:
        raise RadarUnavailable("too-large")
    return data


def _json(data: bytes) -> dict[str, Any]:
    try:
        document = json.loads(data)
    except ValueError:
        raise RadarUnavailable("malformed") from None
    if not isinstance(document, dict):
        raise RadarUnavailable("malformed")
    return document


def latest_filename(
    key: str, *, opener: Callable[..., Any] | None = None
) -> tuple[str, int | None]:
    """Request 1: the newest file of the dataset and its size, if reported."""
    query = urlencode({"maxKeys": 1, "sorting": "desc", "orderBy": "lastModified"})
    url = f"{API}/datasets/{DATASET}/versions/{VERSION}/files?{query}"
    document = _json(
        _get(
            url,
            {"Authorization": key, "User-Agent": USER_AGENT},
            MAX_JSON_BYTES,
            opener,
        )
    )
    files = document.get("files")
    if not isinstance(files, list) or not files or not isinstance(files[0], dict):
        raise RadarUnavailable("malformed")
    name = files[0].get("filename")
    size = files[0].get("size")
    if not isinstance(name, str) or _FILENAME.fullmatch(name) is None:
        raise RadarUnavailable("malformed")
    return name, size if isinstance(size, int) and size >= 0 else None


def download(
    key: str, filename: str, *, opener: Callable[..., Any] | None = None
) -> RadarFile:
    """Requests 2 and 3: a temporary download link, then the file itself.

    The link points at storage that needs no credentials; the key is not sent there.
    """
    if _FILENAME.fullmatch(filename) is None:
        raise RadarUnavailable("malformed")
    url = f"{API}/datasets/{DATASET}/versions/{VERSION}/files/{quote(filename)}/url"
    document = _json(
        _get(
            url,
            {"Authorization": key, "User-Agent": USER_AGENT},
            MAX_JSON_BYTES,
            opener,
        )
    )
    link = document.get("temporaryDownloadUrl")
    if not isinstance(link, str) or urlsplit(link).scheme != "https":
        raise RadarUnavailable("malformed")
    data = _get(link, {"User-Agent": USER_AGENT}, MAX_FILE_BYTES, opener)
    return RadarFile(filename, data)


# -- the grid --------------------------------------------------------------------


@dataclass(frozen=True)
class Projection:
    """Polar stereographic projection of the KNMI grid (north pole, true scale at lat_ts)."""

    a_km: float
    b_km: float
    lat_ts: float
    lon_0: float

    @classmethod
    def from_proj4(cls, text: str) -> Projection:
        values = dict(re.findall(r"\+(\w+)=(\S+)", text))
        try:
            if values.get("proj") != "stere" or float(values["lat_0"]) != 90.0:
                raise ValueError
            a, b = float(values["a"]), float(values["b"])
            if a > 100_000:  # metres, as in the forecast file; the grid is in km
                a, b = a / 1000.0, b / 1000.0
            return cls(a, b, float(values["lat_ts"]), float(values.get("lon_0", 0)))
        except (KeyError, ValueError):
            raise RadarUnavailable("unsupported-format") from None

    def forward(self, lat: Any, lon: Any) -> tuple[Any, Any]:
        """Grid x, y in km for latitude and longitude in degrees (numpy arrays)."""
        import numpy as np

        e2 = 1.0 - (self.b_km / self.a_km) ** 2
        e = math.sqrt(e2)

        def t(phi: Any) -> Any:
            s = np.sin(phi)
            return np.tan(np.pi / 4 - phi / 2) / (
                ((1 - e * s) / (1 + e * s)) ** (e / 2)
            )

        phi_c = math.radians(self.lat_ts)
        m_c = math.cos(phi_c) / math.sqrt(1 - e2 * math.sin(phi_c) ** 2)
        rho = self.a_km * m_c * t(np.radians(lat)) / t(np.float64(phi_c))
        lam = np.radians(lon - self.lon_0)
        return rho * np.sin(lam), -rho * np.cos(lam)


@dataclass(frozen=True)
class Grid:
    columns: int
    rows: int
    pixel_x: float
    pixel_y: float
    column_offset: float
    row_offset: float
    projection: Projection

    def cell(self, lat: Any, lon: Any) -> tuple[Any, Any]:
        """Column and row (floats) of latitude and longitude in this grid."""
        x, y = self.projection.forward(lat, lon)
        return (x + self.column_offset) / self.pixel_x, (
            y + self.row_offset
        ) / self.pixel_y


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii", "replace").split("\x00")[0]
    return str(value)


def _scalar(value: Any) -> float:
    return float(
        value[0]
        if hasattr(value, "__len__") and not isinstance(value, (str, bytes))
        else value
    )


def _valid_time(text: str) -> datetime:
    """Parse '17-DEC-2026;20:15:00.000' (UTC)."""
    match = re.fullmatch(
        r"(\d\d)-([A-Z]{3})-(\d{4});(\d\d):(\d\d):(\d\d)(?:\.\d+)?", text
    )
    if match is None or match.group(2) not in _MONTHS:
        raise RadarUnavailable("unsupported-format")
    day, month, year, hour, minute, second = match.groups()
    try:
        return datetime(
            int(year),
            _MONTHS.index(month) + 1,
            int(day),
            int(hour),
            int(minute),
            int(second),
            tzinfo=UTC,
        )
    except ValueError:
        raise RadarUnavailable("unsupported-format") from None


def covers(home: Point) -> bool:
    """Whether `home` lies inside the documented KNMI grid (checked before a request)."""
    import numpy as np

    projection = Projection(6378.137, 6356.752, 60.0, 0.0)
    x, y = projection.forward(np.float64(home[0]), np.float64(home[1]))
    return bool(0.0 <= x < 700.0 and -4415.0 <= y < -3650.0)


# -- reading a file --------------------------------------------------------------


@dataclass(frozen=True)
class Frame:
    """One map image: rows of class characters, north up (see `LEVELS`)."""

    valid_at: datetime
    kind: Kind
    rows: tuple[str, ...]


@dataclass(frozen=True)
class RadarRegion:
    nowcast: Nowcast
    frames: tuple[Frame, ...]
    radius_km: int
    home_cell: tuple[int, int]
    """Column and row of the grid cell that holds the household, for diagnostics only."""


def read_region(file: RadarFile, home: Point, radius_km: int) -> RadarRegion:
    """Extract the household's series and a (2r+1) km square map from one file."""
    if not 5 <= radius_km <= MAX_RADIUS_KM:
        raise ValueError(f"radius must be 5 to {MAX_RADIUS_KM} km.")
    import h5py
    import numpy as np

    try:
        with h5py.File(io.BytesIO(file.data), "r") as h5:
            return _read(h5, home, radius_km, np)
    except RadarUnavailable:
        raise
    except (OSError, KeyError, ValueError, TypeError, IndexError):
        raise RadarUnavailable("unsupported-format") from None


def _read(h5: Any, home: Point, radius_km: int, np: Any) -> RadarRegion:
    geo = h5["geographic"]
    grid = Grid(
        int(_scalar(geo.attrs["geo_number_columns"])),
        int(_scalar(geo.attrs["geo_number_rows"])),
        _scalar(geo.attrs["geo_pixel_size_x"]),
        _scalar(geo.attrs["geo_pixel_size_y"]),
        _scalar(geo.attrs["geo_column_offset"]),
        _scalar(geo.attrs["geo_row_offset"]),
        Projection.from_proj4(
            _text(geo["map_projection"].attrs["projection_proj4_params"])
        ),
    )
    if (
        _text(geo.attrs["geo_pixel_def"]) != "LU"
        or _text(geo.attrs["geo_dim_pixel"]) != "KM,KM"
        or abs(abs(grid.pixel_x) - 1.0) > 0.01
        or abs(abs(grid.pixel_y) - 1.0) > 0.01
    ):
        raise RadarUnavailable("unsupported-format")
    names = sorted(
        (name for name in h5 if re.fullmatch(r"image\d+", name)),
        key=lambda n: int(n[5:]),
    )
    if [int(n[5:]) for n in names] != list(range(1, IMAGES + 1)):
        raise RadarUnavailable("unsupported-format")

    # Output cells: 1 km squares centred on whole kilometres around home, north up.
    side = 2 * radius_km + 1
    east = np.arange(-radius_km, radius_km + 1, dtype=np.float64)
    north = np.arange(radius_km, -radius_km - 1, -1, dtype=np.float64)
    lats = np.empty((side, side))
    lons = np.empty((side, side))
    for j, n in enumerate(north):
        for i, e in enumerate(east):
            lats[j, i], lons[j, i] = offset(home, e * 1000.0, n * 1000.0)
    col_f, row_f = grid.cell(lats, lons)
    cols = np.floor(col_f).astype(int)
    rows = np.floor(row_f).astype(int)
    inside = (cols >= 0) & (cols < grid.columns) & (rows >= 0) & (rows < grid.rows)
    home_col, home_row = grid.cell(np.float64(home[0]), np.float64(home[1]))
    hc, hr = int(math.floor(home_col)), int(math.floor(home_row))
    if not (0 <= hc < grid.columns and 0 <= hr < grid.rows):
        raise RadarUnavailable("outside-coverage")
    if not inside.any():
        raise RadarUnavailable("outside-coverage")
    c0, c1 = int(cols[inside].min()), int(cols[inside].max())
    r0, r1 = int(rows[inside].min()), int(rows[inside].max())
    safe_c = np.where(inside, cols - c0, 0)
    safe_r = np.where(inside, rows - r0, 0)

    steps: list[Step] = []
    frames: list[Frame] = []
    previous: datetime | None = None
    for index, name in enumerate(names):
        image = h5[name]
        valid = _valid_time(_text(image.attrs["image_datetime_valid"]))
        parameter = _text(image.attrs["image_geo_parameter"]).upper()
        if not parameter.startswith("PRECIP") or "MM" not in parameter:
            raise RadarUnavailable("unsupported-format")
        if previous is not None and valid - previous != STEP:
            raise RadarUnavailable("unsupported-format")
        previous = valid
        calibration = image["calibration"]
        formula = _CALIBRATION.fullmatch(
            _text(calibration.attrs["calibration_formulas"]).replace(" ", "")
        )
        if formula is None:
            raise RadarUnavailable("unsupported-format")
        gain, bias = float(formula.group(1)), float(formula.group(2))
        missing = {
            int(_scalar(calibration.attrs["calibration_missing_data"])),
            int(_scalar(calibration.attrs["calibration_out_of_image"])),
        }
        data = image["image_data"]
        if data.shape != (grid.rows, grid.columns):
            raise RadarUnavailable("unsupported-format")
        window = np.asarray(data[r0 : r1 + 1, c0 : c1 + 1]).astype(np.int64)
        raw = window[safe_r, safe_c]
        valid_cell = inside & ~np.isin(raw, list(missing))
        intensity = (gain * raw + bias) * 12.0  # mm per 5 minutes -> mm/h
        valid_cell &= (intensity >= 0.0) & (intensity <= MAX_PLAUSIBLE_MM_PER_HOUR)
        kind = Kind.OBSERVED if index == 0 else Kind.FORECAST
        local_col = hc - c0
        local_row = hr - r0
        home_raw = int(window[local_row, local_col])
        home_value = (gain * home_raw + bias) * 12.0
        home_ok = (
            home_raw not in missing and 0.0 <= home_value <= MAX_PLAUSIBLE_MM_PER_HOUR
        )
        steps.append(Step(valid, kind, round(home_value, 3) if home_ok else None))
        classes = np.searchsorted(np.array(LEVELS), intensity, side="right")
        frames.append(
            Frame(
                valid,
                kind,
                tuple(
                    "".join(
                        str(int(classes[j, i])) if valid_cell[j, i] else "."
                        for i in range(side)
                    )
                    for j in range(side)
                ),
            )
        )
    nowcast = Nowcast(tuple(steps), steps[0].valid_at, SOURCE)
    return RadarRegion(nowcast, tuple(frames), radius_km, (hc, hr))


def class_limits() -> Sequence[float]:
    return LEVELS
