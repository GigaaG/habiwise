"""Departure advisor: a deterministic recommendation from a commute estimate.

It compares the user's route now with alternative routes and later departures by
*estimated arrival time*, not by journey length alone: leaving later only helps if
you still arrive sooner, or if you accept a later arrival to avoid a bad drive.
Provider independent: it only uses `commute` types. The thresholds are pragmatic
choices, documented here and in docs/commute.md, not provider facts.

Never invents a cause. Reported situations on the route are listed as reported;
only some kinds count as *possible* causes; otherwise the cause is unknown.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from habiwise.commute import (
    CommuteEstimate,
    EventsOnRoute,
    Route,
    RouteSituation,
)

Action = Literal[
    "leave_now", "take_alternative", "leave_later", "expect_delays", "no_advice"
]

SIGNIFICANT_DELAY_SECONDS = (
    15 * 60
)  # slower than typical (else free-flow) by this much,
SIGNIFICANT_DELAY_SHARE = 0.20  # and by this share of that reference
MIN_ARRIVAL_SAVING_SECONDS = (
    5 * 60
)  # an alternative or later start must arrive this much sooner
MIN_TRAVEL_SAVING_SECONDS = (
    15 * 60
)  # leaving later only to avoid a bad drive saves this much
MIN_TRAVEL_SAVING_SHARE = 0.25  # and this share of the drive
IN_LINE_SECONDS = 2 * 60  # closer than this to the reference reads as "in line"
DEADLINE_MARGIN_SECONDS = 5 * 60  # spare time kept before a latest arrival when waiting

# Situation kinds that can plausibly slow traffic. Speed limits are reported only.
_POSSIBLE_CAUSES = {
    "jam",
    "accident",
    "obstruction",
    "closure",
    "lane_restriction",
    "roadwork",
}


@dataclass(frozen=True)
class Option:
    label: str
    route: Route

    @property
    def leaves(self) -> datetime:
        return self.route.departure

    @property
    def arrives(self) -> datetime:
        return self.route.arrival


@dataclass(frozen=True)
class Advice:
    action: Action
    chosen: Option | None  # what to do: the route and departure to use
    options: tuple[Option, ...]  # everything compared, your route first
    reasons: tuple[str, ...]
    cause: tuple[str, ...]  # reported situations, possible causes, or unknown
    late_by_seconds: (
        int | None
    )  # chosen arrival after the latest arrival; None if no deadline


def _minutes(seconds: float) -> str:
    return f"{round(abs(seconds) / 60)} min"


def _clock(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def _delay(route: Route) -> tuple[int | None, int | None]:
    """Seconds slower than the reference (typical, else free-flow) and that reference."""
    reference = route.typical_seconds
    if reference is None:
        reference = route.free_flow_seconds
    return (None, None) if reference is None else (route.seconds - reference, reference)


def _is_significant(route: Route) -> bool:
    delay, reference = _delay(route)
    return (
        delay is not None
        and reference is not None
        and delay >= SIGNIFICANT_DELAY_SECONDS
        and delay >= SIGNIFICANT_DELAY_SHARE * reference
    )


def _plural(counter: Counter[str]) -> str:
    return ", ".join(
        f"{n} {kind.replace('_', ' ')}" for kind, n in sorted(counter.items())
    )


def _kinds(items: Iterable[RouteSituation]) -> Counter[str]:
    return Counter(kind for item in items for kind in item.kinds)


@dataclass(frozen=True)
class Cause:
    """What is known about why the route is slower. Never a proven cause.

    `status`: `none` (no meaningful delay to explain), `events_unavailable`,
    `possible` (reported situations that could slow traffic), or `unknown`.
    """

    status: Literal["none", "events_unavailable", "possible", "unknown"]
    reported: tuple[tuple[str, int], ...] = ()  # kind and count, your direction
    possible: tuple[tuple[str, int], ...] = ()
    unconfirmed: int = 0  # unknown-direction situations, never counted as causes


def cause_of(route: Route, events: EventsOnRoute | None) -> Cause:
    delay, _ = _delay(route)
    if delay is None or delay < MIN_ARRIVAL_SAVING_SECONDS:
        return Cause("none")
    if events is None:
        return Cause("events_unavailable")
    reported = _kinds(events.confirmed)
    possible = Counter({k: n for k, n in reported.items() if k in _POSSIBLE_CAUSES})
    return Cause(
        "possible" if possible else "unknown",
        tuple(sorted(reported.items())),
        tuple(sorted(possible.items())),
        len(events.unconfirmed),
    )


def _cause_lines(route: Route, events: EventsOnRoute | None) -> tuple[str, ...]:
    cause = cause_of(route, events)
    if cause.status == "none":
        return ()  # nothing to explain
    if cause.status == "events_unavailable":
        return (
            "Traffic events are unavailable, so the cause of the delay is unknown.",
        )
    lines: list[str] = []
    if cause.reported:
        lines.append(
            "Reported on your route in your direction: "
            f"{_plural(Counter(dict(cause.reported)))}."
        )
    if cause.possible:
        lines.append(
            "Possible cause (reported nearby, not proven): "
            f"{_plural(Counter(dict(cause.possible)))}."
        )
    else:
        lines.append(
            "No reported event on your route explains the delay: cause unknown."
        )
    if cause.unconfirmed:
        lines.append(
            f"{cause.unconfirmed} more situation(s) on the route have an unknown "
            "direction and are not counted as causes."
        )
    return tuple(lines)


def advise(
    estimate: CommuteEstimate,
    *,
    events: EventsOnRoute | None = None,
    latest_arrival: datetime | None = None,
) -> Advice:
    """Recommend leaving now, another route, a later start, or expecting delays."""
    base = estimate.pinned
    if base is None:
        return Advice(
            "no_advice",
            None,
            (),
            ("The route estimate is unavailable, so there is nothing to compare.",),
            (),
            None,
        )
    mine = Option(
        "Your route, leaving now"
        if estimate.preferred
        else "Fastest route, leaving now",
        base,
    )
    others = [
        r
        for r in (estimate.fastest, *estimate.alternatives)
        if r is not None and r is not base
    ]
    alternatives = [
        Option(
            f"Alternative route, leaving now ({' '.join(r.road_numbers) or r.kind})", r
        )
        for r in others
    ]
    later = [
        Option(_later_label(item.minutes_ahead, item.route, base), item.route)
        for item in estimate.later
        if item.route is not None
    ]
    options = (mine, *alternatives, *later)
    significant = _is_significant(base)
    reasons: list[str] = []

    delay, reference = _delay(base)
    if delay is None:
        reasons.append(
            "There is no typical or free-flow duration, so the delay cannot be judged."
        )
    else:
        word = "typical" if base.typical_seconds is not None else "free-flow"
        if abs(delay) < IN_LINE_SECONDS:
            versus = f"in line with {word}"
        else:
            versus = (
                f"{_minutes(delay)} {'slower' if delay > 0 else 'faster'} than {word}"
            )
        reasons.append(
            f"Leaving now takes {_minutes(base.seconds)} ({versus}) "
            f"and arrives at {_clock(base.arrival)}."
        )
    if estimate.problems:
        reasons.append(
            f"{len(estimate.problems)} estimate(s) were unavailable and are not compared."
        )

    better_routes = [
        o
        for o in alternatives
        if base.arrival - o.arrives >= _seconds(MIN_ARRIVAL_SAVING_SECONDS)
    ]
    best_route = min(better_routes, key=lambda o: o.arrives, default=None)

    def waits(option: Option) -> bool:
        earlier = base.arrival - option.arrives >= _seconds(MIN_ARRIVAL_SAVING_SECONDS)
        saving = base.seconds - option.route.seconds
        accepted = (
            significant
            and saving
            >= max(MIN_TRAVEL_SAVING_SECONDS, MIN_TRAVEL_SAVING_SHARE * base.seconds)
            and (
                latest_arrival is None
                or option.arrives + _seconds(DEADLINE_MARGIN_SECONDS) <= latest_arrival
            )
        )
        return earlier or accepted

    best_later = min(
        (o for o in later if waits(o)), key=lambda o: o.arrives, default=None
    )

    action: Action
    chosen: Option
    if best_route and (best_later is None or best_route.arrives <= best_later.arrives):
        action, chosen = "take_alternative", best_route
        reasons.append(
            f"{chosen.label} arrives at {_clock(chosen.arrives)}, "
            f"{_minutes((base.arrival - chosen.arrives).total_seconds())} sooner."
        )
    elif best_later:
        action, chosen = "leave_later", best_later
        gain = (base.arrival - chosen.arrives).total_seconds()
        saved = base.seconds - chosen.route.seconds
        if gain >= MIN_ARRIVAL_SAVING_SECONDS:
            reasons.append(
                f"Leaving later arrives at {_clock(chosen.arrives)}, {_minutes(gain)} sooner."
            )
        else:
            reasons.append(
                f"Leaving at {_clock(chosen.leaves)} cuts the drive by {_minutes(saved)} "
                f"but you arrive at {_clock(chosen.arrives)}, {_minutes(-gain)} later than "
                "leaving now: a shorter drive, not an earlier arrival."
            )
    else:
        chosen = mine
        misses = latest_arrival is not None and base.arrival > latest_arrival
        action = "expect_delays" if significant or misses else "leave_now"
        reasons.append(_no_better_reason(base, alternatives, later))
    if latest_arrival is None:
        late = None
    else:
        late = int((chosen.arrives - latest_arrival).total_seconds())
        reasons.append(
            f"That arrives {_minutes(late)} after your latest arrival of {_clock(latest_arrival)}."
            if late > 0
            else f"That arrives {_minutes(late)} before your latest arrival of {_clock(latest_arrival)}."
        )
    return Advice(
        action, chosen, options, tuple(reasons), _cause_lines(base, events), late
    )


def _later_label(minutes: int, route: Route, base: Route) -> str:
    """A later departure is routed afresh, so say so when its roads differ."""
    if route.road_numbers == base.road_numbers and route.length_m == base.length_m:
        return f"Same roads, leaving in {minutes} min"
    return f"Leaving in {minutes} min (route may differ)"


def _seconds(value: int) -> timedelta:
    return timedelta(seconds=value)


def _no_better_reason(
    base: Route, alternatives: list[Option], later: list[Option]
) -> str:
    if not alternatives and not later:
        return "No alternative route or later departure was available to compare."
    parts = []
    if alternatives:
        parts.append("no alternative route arrives meaningfully sooner")
    if later:
        parts.append("no later departure arrives sooner or avoids a bad drive")
    return "Compared with the other options, " + " and ".join(parts) + "."


HEADLINES: dict[Action, str] = {
    "leave_now": "Leave now.",
    "take_alternative": "Take the alternative route.",
    "leave_later": "Work from home first and leave later.",
    "expect_delays": "Expect significant delays.",
    "no_advice": "No advice: the estimate is unavailable.",
}


def describe_advice(advice: Advice) -> list[str]:
    lines = [f"Advice: {HEADLINES[advice.action]}"]
    lines.extend(f"  {reason}" for reason in advice.reasons)
    lines.extend(f"  {line}" for line in advice.cause)
    if advice.options:
        lines.append("Compared (leave, drive, arrive):")
        for option in advice.options:
            marker = "*" if option is advice.chosen else " "
            lines.append(
                f"  {marker} {option.label}: {_clock(option.leaves)}, "
                f"{_minutes(option.route.seconds)}, {_clock(option.arrives)}"
            )
    return lines
