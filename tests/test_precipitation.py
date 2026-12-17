"""Rain advice: complete numbers give practical statements, gaps never become dry."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from habiwise.precipitation import (
    Kind,
    Nowcast,
    Source,
    Step,
    advise,
    intensity_class,
)

T0 = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
SOURCE = Source("Fictional", "demo", "1", "CC0", "Demo")


def nowcast(values: Sequence[float | None]) -> Nowcast:
    steps = tuple(
        Step(
            T0 + timedelta(minutes=5 * i), Kind.OBSERVED if i == 0 else Kind.FORECAST, v
        )
        for i, v in enumerate(values)
    )
    return Nowcast(steps, T0, SOURCE)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_a_dry_nowcast_is_dry_until_its_last_step() -> None:
    advice = advise(nowcast([0.0] * 25), at(3))
    assert (advice.code, advice.until) == ("dry", at(120))


def test_rain_ahead_names_when_it_starts_and_how_hard() -> None:
    values: Sequence[float | None] = [0.0] * 5 + [1.0, 3.0, 8.0] + [0.0] * 17
    advice = advise(nowcast(values), at(3))
    # Step 6 is valid at +25 and covers +20 to +25.
    assert advice.code == "rain-expected"
    assert (advice.starts_at, advice.ends_at) == (at(20), at(35))
    assert (advice.peak_mm_per_hour, advice.intensity) == (8.0, "heavy")


def test_rain_now_says_when_it_stops_or_that_it_continues() -> None:
    stops = advise(nowcast([0.5] * 4 + [0.0] * 21), at(3))
    assert (stops.code, stops.ends_at) == ("raining", at(15))
    goes_on = advise(nowcast([0.5] * 25), at(3))
    assert (goes_on.code, goes_on.ends_at, goes_on.until) == ("raining", None, at(120))


def test_a_missing_value_is_never_dry() -> None:
    values: list[float | None] = [0.0, 0.0, 0.0, None] + [0.0] * 21
    advice = advise(nowcast(values), at(3))
    assert (advice.code, advice.state, advice.known_until) == (
        "incomplete",
        "dry",
        at(10),
    )
    # A gap after the first rain step does not weaken the statement about the rain.
    values = [0.0, 0.0, 2.0, 2.0, None] + [0.0] * 20
    assert advise(nowcast(values), at(3)).code == "rain-expected"
    assert advise(nowcast([None] * 25), at(3)).code == "unavailable"


def test_past_steps_and_a_gap_before_the_window_give_no_advice() -> None:
    assert advise(nowcast([0.0] * 25), at(121)).code == "unavailable"
    # The first step ahead must be the current one, not one that starts much later.
    late = nowcast([0.0] * 25)
    shifted = Nowcast(late.steps[10:], T0, SOURCE)
    assert advise(shifted, at(3)).code == "unavailable"


def test_below_the_threshold_is_dry_and_limits_are_classified() -> None:
    assert advise(nowcast([0.05] * 25), at(3)).code == "dry"
    assert [intensity_class(v) for v in (None, 0.0, 0.1, 2.5, 7.5)] == [
        None,
        "dry",
        "light",
        "moderate",
        "heavy",
    ]


def test_implausible_values_are_rejected_not_clamped() -> None:
    with pytest.raises(ValueError):
        Step(T0, Kind.FORECAST, 9000.0)
    with pytest.raises(ValueError):
        Step(datetime(2026, 12, 17, 8, 0), Kind.FORECAST, 0.0)
