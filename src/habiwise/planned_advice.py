"""Advice records from the joint appliance plan.

Turns the planner's result into the snapshot's advice records. The price-only
advice built by `energy_briefing` is the baseline: without a fresh production
forecast nothing here runs, so homes without usable solar keep exactly that
advice. A planned window replaces the baseline window of the dishwasher and the
washing machine (never a postponed wash); the dryer and the robot vacuum get
advice only through the plan. Nothing is controlled and no saving is claimed:
the feed-in price is an assumption until the provider confirms it.
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo

from habiwise.appliance_planner import STEP, Environment, Job, Placement, plan
from habiwise.planning_settings import (
    NOISY_APPLIANCES,
    QUIET_START,
    ApplianceSpec,
    PlanningSettings,
)
from habiwise.solar_advice import BASIS

type Record = dict[str, object]

DISHWASHER_SAVING_EUR = 0.05
COVERS_SHARE = 0.5
"""The card may mention solar power only when at least this share of the run is covered."""


def apply_plan(
    base: list[Record],
    *,
    buy: Mapping[datetime, float],
    market: Mapping[datetime, float] | None,
    now: datetime,
    earliest: datetime,
    timezone: tzinfo,
    production_w: Mapping[datetime, float],
    settings: PlanningSettings,
) -> tuple[list[Record], Record]:
    """The baseline advice with planned windows, and a summary of the plan."""
    local = now.astimezone(timezone)
    records = {str(item["id"]): dict(item) for item in base}
    midnight = datetime.combine(
        local.date() + timedelta(days=1), datetime.min.time(), timezone
    )
    jobs: list[Job] = []
    open_windows: dict[str, tuple[datetime, datetime]] = {}
    awaiting: list[str] = []
    specs: dict[str, ApplianceSpec] = {}
    for spec in settings.enabled():
        record = records.get(spec.id)
        if spec.id in ("dishwasher", "washer") and (
            # A postponed wash stays postponed. Without a price-only baseline (its
            # fixed deadline has passed) only a habit that reaches into tomorrow, such
            # as "at night, ready for breakfast", still has something to plan.
            (record is not None and record["kind"] == "washer-postpone")
            or (record is None and not spec.finish_next_day)
        ):
            continue
        if record is not None and not _known(record, production_w, spec):
            # The price-only window has no production forecast to compare against:
            # keep it rather than silently preferring windows whose sun is known.
            continue
        finish_day = local.date() + timedelta(days=1 if spec.finish_next_day else 0)
        finish = datetime.combine(finish_day, spec.finish_by, timezone)
        current = record["params"] if record is not None else None
        if isinstance(current, dict) and current.get("beforeDinner") is False:
            finish = max(finish, midnight)
        start = earliest
        quiet = spec.start_after
        if quiet is None and spec.id in NOISY_APPLIANCES:
            quiet = QUIET_START  # no start named: not while people sleep
        if quiet is not None:
            start = max(start, datetime.combine(local.date(), quiet, timezone))
        if spec.finish_next_day and not _covers(buy, production_w, midnight, finish):
            # Tomorrow's prices or sun are not known yet: say nothing about the best
            # moment rather than plan on what is known only until midnight.
            awaiting.append(spec.id)
            continue
        specs[spec.id] = spec
        if spec.start_after is None and spec.id in NOISY_APPLIANCES:
            open_windows[spec.id] = (earliest, finish)
        jobs.append(Job(spec.id, spec.profile_w, finish, start))

    feed_in = (
        {q: settings.feed_in.value(m) for q, m in market.items()} if market else None
    )
    cooking = settings.cooking

    def fixed_w(quarter: datetime) -> float:
        watts = settings.base_load_w
        if cooking is not None and cooking.covers(quarter.astimezone(timezone).time()):
            watts += cooking.average_w
        return watts

    result = plan(
        jobs,
        Environment(buy, production_w, fixed_w, settings.limit_w, feed_in),
    )
    for job_id, placement in result.placements.items():
        spec = specs[job_id]
        if job_id in ("dishwasher", "washer") and job_id in records:
            records[job_id] = _baseline(
                records[job_id],
                placement,
                spec,
                buy,
                earliest,
                timezone,
                result.feed_in_known,
                settings,
                local.date(),
            )
        else:
            records[job_id] = _fresh(
                placement,
                spec,
                timezone,
                result.feed_in_known,
                settings,
                buy,
                local.date(),
            )
    for job_id, (begin, end) in open_windows.items():
        quiet_run = result.placements.get(job_id)
        if quiet_run is None:
            continue
        # Quiet hours kept this run out of the night: say so when the night was cheaper.
        chosen = _grid_cost(specs[job_id], buy, quiet_run.start)
        free = _cheapest_grid_cost(specs[job_id], buy, begin, end)
        if chosen is not None and free is not None and free < chosen - 0.005:
            params = records[job_id]["params"]
            assert isinstance(params, dict)
            params["daytimeOnly"] = True
    # "Cheapest" may only be said for the whole shown period when nothing cheaper exists in
    # it; a run held inside the household's habit window is the cheapest moment of that window.
    horizon = max(buy, default=None)
    for job_id, placement in result.placements.items():
        if job_id not in records or horizon is None:
            continue
        chosen = _grid_cost(specs[job_id], buy, placement.start)
        free = _cheapest_grid_cost(specs[job_id], buy, earliest, horizon + STEP)
        if chosen is not None and free is not None and free < chosen - 0.005:
            params = records[job_id]["params"]
            assert isinstance(params, dict)
            params["windowLimited"] = True
    order = [*(str(item["id"]) for item in base)]
    order += [job for job in specs if job not in order and job in records]
    summary: Record = {
        "engine": "joint-cost",
        "feedInKnown": result.feed_in_known,
        "order": list(result.order),
        "unplaced": list(result.unplaced),
        "awaitingTomorrow": awaiting,
        "settings": settings.listing(),
    }
    return [records[key] for key in order if key in records], summary


def _covers(
    buy: Mapping[datetime, float],
    production_w: Mapping[datetime, float],
    begin: datetime,
    end: datetime,
) -> bool:
    """Whether every quarter hour from `begin` to `end` has a price and a production."""
    quarter = begin.astimezone(UTC)
    while quarter < end.astimezone(UTC):
        if quarter not in buy or quarter not in production_w:
            return False
        quarter += STEP
    return True


def _known(
    record: Record, production_w: Mapping[datetime, float], spec: ApplianceSpec
) -> bool:
    params = record["params"]
    if not isinstance(params, dict) or "startAt" not in params:
        return False
    start = datetime.fromisoformat(str(params["startAt"]))
    return all(
        (start + index * STEP).astimezone(UTC) in production_w
        for index in range(len(spec.profile_w))
    )


def _baseline(
    record: Record,
    placement: Placement,
    spec: ApplianceSpec,
    buy: Mapping[datetime, float],
    earliest: datetime,
    timezone: tzinfo,
    feed_in_known: bool,
    settings: PlanningSettings,
    today: date,
) -> Record:
    params = dict(record["params"])  # type: ignore[call-overload]
    changed = params["startAt"] != _instant(placement.start, timezone) or params[
        "finishAt"
    ] != _instant(placement.end, timezone)
    params["startAt"] = _instant(placement.start, timezone)
    params["finishAt"] = _instant(placement.end, timezone)
    params["startDay"] = _day(placement.start, timezone, today)
    params["finishDay"] = _day(placement.end, timezone, today)
    params["solar"] = _solar(placement, spec, settings)
    kind = str(record["kind"])
    if spec.id == "dishwasher":
        now_cost = _grid_cost(spec, buy, earliest)
        cost = _grid_cost(spec, buy, placement.start)
        params["costEur"] = None if cost is None else round(cost, 2)
        savings = 0.0 if now_cost is None or cost is None else max(now_cost - cost, 0.0)
        params["savingsEur"] = round(savings, 2)
        params["energyKwh"] = round(spec.energy_kwh, 3)
        ready = spec.finish_by.strftime("%H:%M")
        if params.get("readyBefore") != ready:
            # The household's own habit (for example a night run) replaces the price-only
            # "ready before dinner" assumption of the baseline; do not keep its deadline.
            params["readyBefore"] = ready
            params["beforeDinner"] = False
            if spec.finish_next_day:
                params["readyBeforeDay"] = "tomorrow"
        if changed:
            # "kan nu aan" is only true when the run starts now; a run the household's habit
            # (or the planner) moved to later is a planned run, not an "anytime" one.
            kind = (
                "dishwasher-delay"
                if savings >= DISHWASHER_SAVING_EUR
                else "dishwasher-planned"
            )
    if changed and params["solar"]["covers"]:
        kind = f"{spec.id}-solar"
    reason = record["reason"]
    if changed:
        reason = {"kind": "planned-cost", "params": {"feedInKnown": feed_in_known}}
    return record | {"kind": kind, "params": params, "reason": reason}


def _fresh(
    placement: Placement,
    spec: ApplianceSpec,
    timezone: tzinfo,
    feed_in_known: bool,
    settings: PlanningSettings,
    buy: Mapping[datetime, float],
    today: date,
) -> Record:
    cost = _grid_cost(spec, buy, placement.start)
    return {
        "id": spec.id,
        # A dishwasher or washer planned without a price-only baseline is `-planned`;
        # `washer-today` keeps its meaning of a baseline with a tomorrow comparison.
        "kind": f"{spec.id}-{'planned' if spec.id in ('dishwasher', 'washer') else 'today'}",
        "tone": "good",
        "certainty": "known",
        "params": {
            "startAt": _instant(placement.start, timezone),
            "finishAt": _instant(placement.end, timezone),
            "startDay": _day(placement.start, timezone, today),
            "finishDay": _day(placement.end, timezone, today),
            "readyBefore": spec.finish_by.strftime("%H:%M"),
            "costEur": None if cost is None else round(cost, 2),
            "energyKwh": round(spec.energy_kwh, 3),
            "solar": _solar(placement, spec, settings),
        },
        "reason": {"kind": "planned-cost", "params": {"feedInKnown": feed_in_known}},
    }


def _solar(
    placement: Placement, spec: ApplianceSpec, settings: PlanningSettings
) -> Record:
    return {
        "basis": BASIS,
        "baseLoadW": settings.base_load_w,
        "covers": placement.sun_wh >= COVERS_SHARE * spec.energy_kwh * 1000,
    }


def _grid_cost(
    spec: ApplianceSpec, buy: Mapping[datetime, float], start: datetime
) -> float | None:
    """The cost of a run at purchase prices only (nothing from the sun)."""
    total = 0.0
    for index, watts in enumerate(spec.profile_w):
        price = buy.get((start + index * STEP).astimezone(UTC))
        if price is None:
            return None
        total += watts * price * STEP.total_seconds() / 3600 / 1000
    return total


def _cheapest_grid_cost(
    spec: ApplianceSpec, buy: Mapping[datetime, float], begin: datetime, end: datetime
) -> float | None:
    """The lowest purchase-price cost of a run that starts at or after `begin` and ends by `end`."""
    best: float | None = None
    start = begin.astimezone(UTC)
    while start + len(spec.profile_w) * STEP <= end.astimezone(UTC):
        cost = _grid_cost(spec, buy, start)
        if cost is not None and (best is None or cost < best):
            best = cost
        start += STEP
    return best


def _day(value: datetime, timezone: tzinfo, today: date) -> str:
    return "today" if value.astimezone(timezone).date() <= today else "tomorrow"


def _instant(value: datetime, timezone: tzinfo) -> str:
    return value.astimezone(timezone).isoformat()
