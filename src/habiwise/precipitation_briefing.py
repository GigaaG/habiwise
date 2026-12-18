"""The precipitation block of the Morning Studio snapshot.

Turns one radar nowcast into display-neutral data: a five-minute series with units
and an observation or prediction label per step, the rain advice as codes (clients
write the words) and a regional map as rows of intensity classes with a clipped
base map. All positions are kilometres east and north of the household, so the
snapshot contains no coordinates or address.

The stored record is derived from one provider file. It is shown as real for 15
minutes after the radar observation it starts from, as stale until the last
forecast step has passed, and then dropped. Nothing is requested while a block is
built; see `refresh` for the one bounded request set.
"""

from __future__ import annotations

import hashlib
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from habiwise import knmi_radar, pdok_brt, precipitation
from habiwise.basemap import Label, Viewport
from habiwise.geometry import Point
from habiwise.precipitation import Kind, Nowcast, Step, advise

FRESH = timedelta(minutes=15)
"""Real this long after the latest radar observation the forecast starts from."""
ADVICE_VALID = timedelta(minutes=10)
"""Advice names absolute times; clients stop showing it this long after the block."""
MIN_REFRESH_INTERVAL = timedelta(minutes=5)
"""KNMI publishes every five minutes, so no request set within five minutes of the last."""
DEFAULT_RADIUS_KM = 40
SUPPORTED_PROVIDERS = ("knmi",)

type Block = dict[str, Any]


@dataclass(frozen=True)
class NamedPlace:
    name: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class RadarConfig:
    provider: str
    radius_km: int
    places: tuple[NamedPlace, ...]


DEFAULT_CONFIG = RadarConfig("knmi", DEFAULT_RADIUS_KM, ())


def load_config(path: Path) -> RadarConfig:
    """Read the optional private radar file. Error messages never contain its values."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ValueError("The radar file cannot be read as TOML.") from None
    provider = data.get("provider", "knmi")
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"provider must be one of: {', '.join(SUPPORTED_PROVIDERS)}.")
    radius = data.get("radius_km", DEFAULT_RADIUS_KM)
    if (
        isinstance(radius, bool)
        or not isinstance(radius, int)
        or not 10 <= radius <= 60
    ):
        raise ValueError("radius_km must be a whole number from 10 to 60.")
    raw = data.get("places", [])
    if not isinstance(raw, list) or len(raw) > 30:
        raise ValueError("places must be a list of at most 30 entries.")
    places = []
    for entry in raw:
        try:
            name = entry["name"]
            lat, lon = float(entry["latitude"]), float(entry["longitude"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Each place needs name, latitude and longitude.") from None
        if (
            not isinstance(name, str)
            or not 0 < len(name.strip()) <= 40
            or not (-90 <= lat <= 90 and -180 <= lon <= 180)
        ):
            raise ValueError("A place has an invalid name or coordinate.")
        places.append(NamedPlace(name.strip(), lat, lon))
    return RadarConfig(provider, radius, tuple(places))


def unavailable(reason: str) -> Block:
    return {"provenance": "unavailable", "reason": reason}


# -- building the stored record --------------------------------------------------


def _iso(moment: datetime, timezone: tzinfo) -> str:
    return moment.astimezone(timezone).isoformat()


def build_record(
    region: knmi_radar.RadarRegion,
    home: Point,
    config: RadarConfig,
    retrieved_at: datetime,
    filename: str,
    timezone: tzinfo,
    base: Mapping[str, Any] | None = None,
) -> Block:
    """The stored, provenance-free record of one provider file."""
    nowcast = region.nowcast
    source = nowcast.source
    return {
        "retrievedAt": _iso(retrieved_at, timezone),
        "analysisAt": _iso(nowcast.analysis_at, timezone),
        "file": filename,
        "source": {
            "provider": source.provider,
            "dataset": f"{source.dataset} {source.version}",
            "licence": source.licence,
            "attribution": source.attribution,
        },
        "coverage": {
            "gridKm": 1,
            "radiusKm": region.radius_km,
            "household": "inside-grid",
            "seriesCell": "grid cell that contains the household",
        },
        "unit": "mm/h",
        "intervalMinutes": 5,
        "series": [
            {
                "validAt": _iso(step.valid_at, timezone),
                "kind": step.kind.value,
                "intensityMmPerHour": step.intensity_mm_per_hour,
            }
            for step in nowcast.steps
        ],
        "radar": {
            "size": 2 * region.radius_km + 1,
            "levelsMmPerHour": list(knmi_radar.LEVELS),
            "frames": [
                {
                    "validAt": _iso(frame.valid_at, timezone),
                    "kind": frame.kind.value,
                    "rows": list(frame.rows),
                }
                for frame in region.frames
            ],
            "map": base,
        },
    }


def _nowcast(record: Mapping[str, Any]) -> Nowcast:
    steps = tuple(
        Step(
            datetime.fromisoformat(item["validAt"]),
            Kind(item["kind"]),
            item["intensityMmPerHour"],
        )
        for item in record["series"]
    )
    s = record["source"]
    dataset, _, version = s["dataset"].rpartition(" ")
    return Nowcast(
        steps,
        datetime.fromisoformat(record["analysisAt"]),
        precipitation.Source(
            s["provider"], dataset, version, s["licence"], s["attribution"]
        ),
    )


def validate_record(record: Mapping[str, Any]) -> None:
    """Raise ValueError, KeyError or TypeError for a damaged stored record."""
    datetime.fromisoformat(record["retrievedAt"])
    nowcast = _nowcast(record)
    if not nowcast.steps or record["unit"] != "mm/h":
        raise ValueError("empty")
    frames = record["radar"]["frames"]
    size = record["radar"]["size"]
    if len(frames) != len(nowcast.steps) or any(
        len(f["rows"]) != size or any(len(r) != size for r in f["rows"]) for f in frames
    ):
        raise ValueError("inconsistent")


def evaluate(
    record: Mapping[str, Any] | None,
    now: datetime,
    timezone: tzinfo,
    *,
    missing: str,
) -> Block:
    """Label a stored record real, stale or unavailable at `now`; never extend it."""
    if record is None:
        return unavailable(missing)
    nowcast = _nowcast(record)
    retrieved = datetime.fromisoformat(record["retrievedAt"])
    if retrieved - now > timedelta(minutes=2):
        return unavailable("clock")  # retrieved in the future: not trustworthy
    last = nowcast.steps[-1].valid_at
    if now >= last:
        return unavailable("expired")
    fresh = now - nowcast.analysis_at <= FRESH
    block = dict(record)
    block["provenance"] = "real" if fresh else "stale"
    block["freshUntil"] = (nowcast.analysis_at + FRESH).isoformat()
    block["validUntil"] = last.isoformat()
    if fresh:
        advice = advise(nowcast, now)
        block["advice"] = _advice(advice, now, timezone)
    return block


def _advice(advice: precipitation.RainAdvice, now: datetime, zone: tzinfo) -> Block:
    def at(moment: datetime | None) -> str | None:
        return None if moment is None else moment.astimezone(zone).isoformat()

    out: Block = {
        "code": advice.code,
        "computedAt": at(now),
        "validUntil": at(now + ADVICE_VALID),
    }
    for key, value in (
        ("until", advice.until),
        ("startsAt", advice.starts_at),
        ("endsAt", advice.ends_at),
        ("knownUntil", advice.known_until),
    ):
        if value is not None:
            out[key] = at(value)
    if advice.state is not None:
        out["state"] = advice.state
    if advice.peak_mm_per_hour is not None:
        out["peakMmPerHour"] = round(advice.peak_mm_per_hour, 1)
        out["intensity"] = advice.intensity
    return out


# -- the one bounded request set -------------------------------------------------


@dataclass(frozen=True)
class Refreshed:
    record: Mapping[str, Any] | None
    problem: str | None
    requests: int
    map_requests: int = 0
    map_problem: str | None = None


def refresh(
    home: Point,
    config: RadarConfig,
    key: str,
    stored: Mapping[str, Any] | None,
    same_view: bool,
    now: datetime,
    timezone: tzinfo,
    *,
    opener: Callable[..., Any] | None = None,
    tiles: pdok_brt.TileStore | None = None,
) -> Refreshed:
    """List the newest file; download it only when it is not the stored one.

    `same_view` says the stored record was made for this household and settings.

    At most three requests, no retries. A failure keeps the stored record.
    """
    if not knmi_radar.covers(home):
        return Refreshed(stored, "outside-coverage", 0)
    requests = 0
    try:
        requests += 1
        name, _ = knmi_radar.latest_filename(key, opener=opener)
        unchanged = stored is not None and same_view and stored.get("file") == name
        region = None
        if not unchanged:
            requests += 2
            file = knmi_radar.download(key, name, opener=opener)
            region = knmi_radar.read_region(file, home, config.radius_km)
    except knmi_radar.RadarUnavailable as error:
        return Refreshed(stored, error.reason, requests)
    base = _stored_base(stored) if same_view else None
    problem: str | None = None
    if not pdok_brt.reusable(base, now) and tiles is not None:
        try:
            base = _base(home, config, tiles, now, timezone)
        except pdok_brt.BasemapUnavailable as error:
            problem = error.reason  # keep an older map, or none: the radar stays valid
    if region is None:
        record = _with_base(stored, base) if stored is not None else None
    else:
        record = build_record(region, home, config, now, name, timezone, base)
    return Refreshed(record, None, requests, tiles.requests if tiles else 0, problem)


def _with_base(
    stored: Mapping[str, Any], base: Mapping[str, Any] | None
) -> Mapping[str, Any]:
    radar = stored.get("radar")
    if base is None or not isinstance(radar, Mapping):
        return stored
    return {**stored, "radar": {**radar, "map": base}}


def _stored_base(stored: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    radar = stored.get("radar") if stored else None
    base = radar.get("map") if isinstance(radar, Mapping) else None
    return base if isinstance(base, Mapping) else None


def _base(
    home: Point,
    config: RadarConfig,
    tiles: pdok_brt.TileStore,
    now: datetime,
    timezone: tzinfo,
) -> Block:
    """The base map of the radar square (the cells run from -radius-0.5 to +radius+0.5 km)."""
    half = config.radius_km + 0.5
    extra = [
        Label("place", p.name, (p.latitude, p.longitude), 50.0) for p in config.places
    ]
    return pdok_brt.view(
        tiles,
        Viewport.around(home, half, half),
        _iso(now, timezone),
        extra_places=extra,
    )


def view_key(home: Point, config: RadarConfig) -> str:
    """Identify the household and settings a record was made for (kept locally only)."""
    text = repr(
        (
            home,
            config.radius_km,
            [(p.name, p.latitude, p.longitude) for p in config.places],
        )
    )
    return hashlib.sha256(text.encode()).hexdigest()
