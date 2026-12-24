"""Plan the household's appliances on a day, for the appliance wizard.

The day uses what Habiwise already holds locally and asks no one: the purchase
prices and the modelled solar production of the stored snapshot
(`live.local.json`, written by Morning Studio). Whichever of the two is missing,
stale or unreadable is replaced by an invented curve that fits the season, and
the result says which is which. Nothing here is a forecast of its own.
"""

import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from habiwise.appliance_planner import STEP, Environment, Job, plan
from habiwise.planning_settings import PlanningSettings
from habiwise.solar_advice import production_w_from_block

ILLUSTRATION_HOURS = 36
NEAR_FULL = 0.95
FLAT_EUR = 0.005
"""Prices closer together than this count as equal."""
EVENING_FROM = 15
"""From this local hour the example day is tomorrow, when its prices are known."""
type Record = dict[str, Any]


def read_snapshot(path: Path) -> Mapping[str, object] | None:
    """The stored snapshot, or None when it is missing or unreadable."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def real_prices(
    snapshot: Mapping[str, object] | None, now: datetime
) -> dict[datetime, float]:
    """Purchase price per future quarter hour from the stored price intervals."""
    prices: dict[datetime, float] = {}
    try:
        household = snapshot["household"]  # type: ignore[index]
        if household["provenance"] not in ("real", "stale"):  # type: ignore[index]
            return {}
        for day in ("today", "tomorrow"):
            for item in household["tariffs"][day]["intervals"]:  # type: ignore[index]
                start = datetime.fromisoformat(item["start"]).astimezone(UTC)
                end = datetime.fromisoformat(item["end"]).astimezone(UTC)
                price = float(item["price"])
                if not math.isfinite(price):
                    return {}
                while start < end:
                    if start >= now:
                        prices[start] = price
                    start += STEP
    except (KeyError, TypeError, ValueError):
        return {}
    return prices


def seasonal_sun_w(day: datetime, timezone: tzinfo, latitude: float = 52.0) -> Record:
    """Peak watts and daylight hours for an invented 4 kWp-class installation."""
    ordinal = day.astimezone(timezone).timetuple().tm_yday
    declination = math.radians(23.44) * math.sin(2 * math.pi * (ordinal - 81) / 365)
    phi = math.radians(latitude)
    cos_h = -math.tan(phi) * math.tan(declination)
    half_day = (
        12.0
        if cos_h <= -1
        else 0.0
        if cos_h >= 1
        else math.degrees(math.acos(cos_h)) / 15
    )
    noon_elevation = math.pi / 2 - abs(phi - declination)
    return {"half_day": half_day, "peak_w": 3400 * math.sin(noon_elevation)}


def _sun(quarter: datetime, timezone: tzinfo, season: Record) -> float:
    local = quarter.astimezone(timezone)
    hour = local.hour + local.minute / 60 + 0.125 - 12.0
    half = float(season["half_day"])
    if abs(hour) >= half or half == 0:
        return 0.0
    return round(float(season["peak_w"]) * math.cos(math.pi / 2 * hour / half))


def _price(quarter: datetime, timezone: tzinfo) -> float:
    hour = quarter.astimezone(timezone).hour
    return 0.40 if 17 <= hour < 21 else 0.12 if 11 <= hour < 15 else 0.28


def preview(
    settings: PlanningSettings,
    timezone: tzinfo,
    now: datetime,
    snapshot: Mapping[str, object] | None = None,
) -> Record:
    """Plan the enabled appliances; says which inputs are stored data."""
    now = now.astimezone(UTC)
    prices = real_prices(snapshot, now)
    local_now = now.astimezone(timezone)
    day_name = "today"
    tomorrow_start = datetime.combine(
        local_now.date() + timedelta(days=1), time(), timezone
    ).astimezone(UTC)
    if local_now.hour >= EVENING_FROM and any(q >= tomorrow_start for q in prices):
        # Late in the day: tonight's night runs and tomorrow's day runs, both known.
        day_name = "evening"
    real_sun = production_w_from_block(
        snapshot.get("solarProduction") if snapshot else None  # type: ignore[arg-type]
    )
    if prices:
        first = min(prices)
        quarters = sorted(prices)
    else:
        midnight = datetime.combine(now.astimezone(timezone).date(), time(), timezone)
        first = midnight.astimezone(UTC)
        quarters = [first + index * STEP for index in range(ILLUSTRATION_HOURS * 4)]
        prices = {q: _price(q, timezone) for q in quarters}
    season = seasonal_sun_w(first, timezone)
    available = real_sun or {}
    production = {q: available[q] for q in quarters if q in available}
    sun_source = "stored"
    if not production:
        # Nothing stored for this day: an example sun that fits the season.
        production = {q: _sun(q, timezone, season) for q in quarters}
        sun_source = "illustration"
    cooking = settings.cooking

    def fixed(quarter: datetime) -> float:
        watts = settings.base_load_w
        if cooking and cooking.covers(quarter.astimezone(timezone).time()):
            watts += cooking.average_w
        return watts

    local_first = first.astimezone(timezone)
    day0 = local_first.date()
    jobs: list[Job] = []
    awaiting: list[str] = []
    for spec in settings.enabled():
        # In the evening a daytime habit belongs to tomorrow, a night habit to tonight.
        run_day = day0 + timedelta(
            days=1 if day_name == "evening" and not spec.finish_next_day else 0
        )
        earliest = max(first, datetime.combine(run_day, time(6), timezone))
        if spec.start_after is not None:
            earliest = max(
                earliest, datetime.combine(run_day, spec.start_after, timezone)
            )
        finish_day = run_day + timedelta(days=1 if spec.finish_next_day else 0)
        finish = datetime.combine(finish_day, spec.finish_by, timezone)
        after_midnight = datetime.combine(run_day + timedelta(days=1), time(), timezone)
        if spec.finish_next_day and not _covers(
            prices, production, after_midnight, finish
        ):
            awaiting.append(spec.id)  # tomorrow's prices or sun are not known yet
            continue
        jobs.append(Job(spec.id, spec.profile_w, finish, earliest))
    result = plan(jobs, Environment(prices, production, fixed, settings.limit_w, None))

    origin = first.astimezone(timezone).replace(hour=0, minute=0)

    def hours(moment: datetime) -> float:
        return (moment.astimezone(timezone) - origin).total_seconds() / 3600

    median = sorted(prices.values())[len(prices) // 2]
    by_id = {job.id: job for job in jobs}
    runs = []
    for job_id, placed in result.placements.items():
        total = placed.sun_wh + placed.grid_wh
        share = placed.sun_wh / total if total else 0.0
        job = by_id[job_id]
        average = _average_price(prices, placed.start, len(job.profile_w))
        if share >= NEAR_FULL:
            why = "sun-full"
        elif share >= 0.5:
            why = "sun-part"
        elif _flat(prices, job.earliest, job.finish_by):
            why = "flat"
        elif average is not None and average < median:
            local_start = placed.start.astimezone(timezone)
            why = (
                "cheap-night"
                if local_start.hour >= 22 or local_start.hour < 6
                else "cheap"
            )
        else:
            why = "cheap"
        runs.append(
            {
                "id": job_id,
                "start": placed.start.astimezone(timezone).strftime("%H:%M"),
                "end": placed.end.astimezone(timezone).strftime("%H:%M"),
                "start_h": round(hours(placed.start), 2),
                "end_h": round(hours(placed.end), 2),
                "sun_share": round(share, 2),
                "why": why,
            }
        )
    last = max(quarters) + STEP
    return {
        "sources": {
            "prices": "stored"
            if snapshot and real_prices(snapshot, now)
            else "illustration",
            "sun": sun_source,
        },
        "day": day_name,
        "from_h": round(hours(first), 2),
        "to_h": round(hours(last), 2),
        "curve": [
            {
                "h": round(hours(q), 2),
                "buy": prices[q],
                "sun_w": round(production.get(q, 0.0)),
                "known": q in production,
            }
            for q in quarters
        ],
        "median_buy": median,
        "runs": sorted(runs, key=lambda run: run["start_h"]),
        "unplaced": list(result.unplaced),
        "awaiting": awaiting,
    }


def _covers(
    prices: Mapping[datetime, float],
    production: Mapping[datetime, float],
    begin: datetime,
    end: datetime,
) -> bool:
    quarter = begin.astimezone(UTC)
    while quarter < end.astimezone(UTC):
        if quarter not in prices or quarter not in production:
            return False
        quarter += STEP
    return True


def _flat(prices: Mapping[datetime, float], begin: datetime, end: datetime) -> bool:
    """Whether the price is the same in every known quarter of the allowed window."""
    values = [
        price
        for quarter, price in prices.items()
        if begin.astimezone(UTC) <= quarter < end.astimezone(UTC)
    ]
    return bool(values) and max(values) - min(values) < FLAT_EUR


def _average_price(
    prices: Mapping[datetime, float], start: datetime, count: int
) -> float | None:
    values = [prices.get((start + i * STEP).astimezone(UTC)) for i in range(count)]
    if any(v is None for v in values):
        return None
    return sum(v for v in values if v is not None) / count
