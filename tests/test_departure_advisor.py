"""The departure advisor: deterministic, honest about arrival and cause."""

from datetime import timedelta

import pytest
from _here_support import NOW

from habiwise.commute import (
    CommuteEstimate,
    EventsOnRoute,
    LaterDeparture,
    Route,
    RouteSituation,
)
from habiwise.departure_advisor import Advice, advise, describe_advice

MIN = 60


def route(
    seconds: int,
    typical: int | None = None,
    free_flow: int | None = None,
    *,
    ahead: int = 0,
    kind: str = "fastest",
    roads: tuple[str, ...] = ("A99",),
) -> Route:
    return Route(
        kind,  # type: ignore[arg-type]
        NOW + timedelta(minutes=ahead),
        seconds,
        typical,
        free_flow,
        20000,
        roads,
        (),
    )


def estimate(
    fastest: Route | None,
    *,
    alternatives: tuple[Route, ...] = (),
    preferred: Route | None = None,
    later: dict[int, Route | None] | None = None,
    problems: tuple[str, ...] = (),
) -> CommuteEstimate:
    return CommuteEstimate(
        fastest,
        alternatives,
        preferred,
        tuple(LaterDeparture(m, r) for m, r in (later or {}).items()),
        problems,
        1,
    )


def situation(*kinds: str) -> RouteSituation:
    return RouteSituation("s", tuple(kinds), 5.0, None, None, None, None)  # type: ignore[arg-type]


def events(
    confirmed: tuple[RouteSituation, ...] = (),
    unconfirmed: tuple[RouteSituation, ...] = (),
) -> EventsOnRoute:
    return EventsOnRoute(confirmed, unconfirmed, 0, 0, 0)


def text(advice: Advice) -> str:
    return "\n".join(describe_advice(advice))


def test_the_verified_smoke_test_says_leave_now() -> None:
    # Maintainer's live run, 2026-12-17: now 2873 s, typical 2901 s, free-flow 2539 s.
    now = route(2873, 2901, 2539)
    found = advise(
        estimate(
            now,
            alternatives=(route(2933, 2901, 2539), route(3502, 3400, 3000)),
            later={
                30: route(2883, 2901, 2539, ahead=30),
                60: route(2890, None, None, ahead=60),
            },
        ),
        events=events(confirmed=(situation("lane_restriction"),) * 9),
    )
    assert found.action == "leave_now" and found.chosen is not None
    assert found.chosen.route is now and len(found.options) == 5
    assert (
        found.cause == ()
    )  # faster than typical: nothing to explain, nothing invented
    assert "in line with typical" in text(found) and "Leave now." in text(found)


@pytest.mark.parametrize(
    ("alternative_seconds", "action"),
    [(2000, "take_alternative"), (2750, "leave_now"), (2700, "take_alternative")],
)
def test_an_alternative_must_arrive_at_least_five_minutes_sooner(
    alternative_seconds: int, action: str
) -> None:
    base = route(3000, 3000, 2800)
    found = advise(
        estimate(base, alternatives=(route(alternative_seconds, kind="alternative"),))
    )
    assert found.action == action


def test_the_preferred_route_is_the_baseline_and_the_fastest_becomes_the_alternative() -> (
    None
):
    preferred = route(3000, 3000, 2800, kind="preferred", roads=("N99",))
    fastest = route(2000, 2000, 1900)
    found = advise(estimate(fastest, preferred=preferred))
    assert found.action == "take_alternative" and found.chosen is not None
    assert found.chosen.route is fastest and found.options[0].route is preferred
    assert "Your route" in found.options[0].label


@pytest.mark.parametrize(
    ("later_seconds", "action", "wording"),
    [
        (
            1200,
            "leave_later",
            "sooner",
        ),  # leaves in 30, drives 20: arrives 10 min earlier
        (
            1800,
            "leave_later",
            "a shorter drive, not an earlier arrival",
        ),  # same arrival
        (2800, "expect_delays", ""),  # saves 13 min: below 15 min and 25% of the drive
        (3000, "expect_delays", ""),  # saves 10 min: negligible
    ],
)
def test_waiting_helps_only_when_the_drive_is_bad_and_the_saving_is_real(
    later_seconds: int, action: str, wording: str
) -> None:
    base = route(3600, 1800, 1700)  # 30 min slower than typical: significant
    later = route(later_seconds, 1800, 1700, ahead=30)
    found = advise(estimate(base, later={30: later}))
    assert found.action == action and wording in text(found)


def test_a_shorter_predicted_drive_is_not_an_earlier_arrival() -> None:
    base = route(3600, 1800, 1700)
    later = route(1800, 1800, 1700, ahead=45)  # 30 min shorter, arrives 15 min later
    found = advise(estimate(base, later={45: later}))
    assert found.action == "leave_later" and found.chosen is not None
    assert found.chosen.arrives == base.arrival + timedelta(minutes=15)
    assert "later than leaving now" in text(found)


def test_negligible_savings_never_postpone_a_normal_drive() -> None:
    base = route(2100, 1800, 1700)  # only 5 min slower than typical
    found = advise(estimate(base, later={30: route(1500, 1800, 1700, ahead=30)}))
    assert found.action == "leave_now"


def test_the_latest_arrival_blocks_a_wait_that_would_make_you_late() -> None:
    base = route(3600, 1800, 1700)
    later = route(1800, 1800, 1700, ahead=45)
    on_time = base.arrival + timedelta(minutes=30)
    tight = base.arrival + timedelta(
        minutes=17
    )  # later arrival fits only without the margin
    assert (
        advise(estimate(base, later={45: later}), latest_arrival=on_time).action
        == "leave_later"
    )
    refused = advise(estimate(base, later={45: later}), latest_arrival=tight)
    assert refused.action == "expect_delays" and (refused.late_by_seconds or 0) <= 0


def test_a_missed_deadline_means_expect_delays_even_for_a_normal_drive() -> None:
    base = route(2000, 1900, 1800)
    found = advise(estimate(base), latest_arrival=base.arrival - timedelta(minutes=10))
    assert found.action == "expect_delays" and found.late_by_seconds == 10 * MIN
    assert "10 min after your latest arrival" in text(found)
    ok = advise(estimate(base), latest_arrival=base.arrival + timedelta(minutes=10))
    assert ok.action == "leave_now" and ok.late_by_seconds == -10 * MIN


@pytest.mark.parametrize(
    ("found", "expected", "unexpected"),
    [
        (None, "unavailable, so the cause of the delay is unknown", "Possible cause"),
        (events(), "cause unknown", "Possible cause"),
        (
            events(confirmed=(situation("speed_limit"),)),
            "cause unknown",
            "Possible cause",
        ),
        (
            events(
                confirmed=(
                    situation("accident"),
                    situation("lane_restriction", "speed_limit"),
                )
            ),
            "Possible cause (reported nearby, not proven): 1 accident, 1 lane restriction",
            "cause unknown",
        ),
        (
            events(unconfirmed=(situation("accident"),)),
            "unknown direction and are not counted as causes",
            "Possible cause",
        ),
    ],
)
def test_the_cause_is_reported_possible_or_unknown_never_invented(
    found: EventsOnRoute | None, expected: str, unexpected: str
) -> None:
    advice = advise(estimate(route(3600, 1800, 1700)), events=found)
    assert expected in "\n".join(advice.cause)
    assert unexpected not in "\n".join(advice.cause)


def test_unavailable_data_degrades_to_honest_statements() -> None:
    assert advise(estimate(None)).action == "no_advice"
    bare = advise(
        estimate(
            route(2000), later={30: None}, problems=("leaving in 30 min: HTTP 429",)
        )
    )
    assert bare.action == "leave_now"
    assert "cannot be judged" in text(
        bare
    ) and "1 estimate(s) were unavailable" in text(bare)
    assert len(bare.options) == 1  # the missing departure is not compared
    assert "Expect" not in text(bare)


def test_the_comparison_marks_the_chosen_option_and_shows_clock_times() -> None:
    shown = text(advise(estimate(route(3600, 1800, 1700))))
    assert "* Fastest route, leaving now: 08:00, 60 min, 09:00" in shown
    assert "Expect significant delays." in shown


def test_a_later_departure_is_not_called_the_same_route_unless_the_roads_match() -> (
    None
):
    now = route(2000, 1800, 1700, roads=("A99",))
    same = route(1900, 1800, 1700, ahead=30, roads=("A99",))
    other = route(1900, 1800, 1700, ahead=60, roads=("N99",))
    options = advise(estimate(now, later={30: same, 60: other})).options
    labels = [option.label for option in options]
    assert "Same roads, leaving in 30 min" in labels
    assert "Leaving in 60 min (route may differ)" in labels
    assert not any("Same route" in label for label in labels)
