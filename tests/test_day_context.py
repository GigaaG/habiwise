from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from habiwise import day_context
from habiwise.day_context import (
    Routines,
    build,
    commute_relevant,
    load_routines,
    phase_at,
)
from habiwise.startup import ConfigurationError

AMSTERDAM = ZoneInfo("Europe/Amsterdam")


def at(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=AMSTERDAM)


@pytest.mark.parametrize(
    ("hour", "minute", "phase"),
    [
        (0, 0, "night"),
        (4, 59, "night"),
        (5, 0, "morning"),
        (11, 59, "morning"),
        (12, 0, "midday"),
        (16, 59, "midday"),
        (17, 0, "dinner"),
        (19, 59, "dinner"),
        (20, 0, "evening"),
        (23, 59, "evening"),
    ],
)
def test_phase_follows_the_local_clock(hour: int, minute: int, phase: str) -> None:
    assert phase_at(at(14, hour, minute), AMSTERDAM) == phase


def test_phase_uses_the_household_timezone_not_utc() -> None:
    # 23:30 UTC on 14 December is 00:30 local on the 15th: still night, new day.
    moment = datetime(2026, 12, 14, 23, 30, tzinfo=UTC)
    assert phase_at(moment, AMSTERDAM) == "night"
    assert build(moment, AMSTERDAM)["date"] == "2026-12-15"


@pytest.mark.parametrize(
    ("day", "hour", "minute", "expected"),
    [
        (14, 7, 30, True),  # Monday morning
        (14, 9, 59, True),
        (14, 10, 0, False),  # the window has closed
        (14, 14, 0, False),  # Monday afternoon: no morning advice at 14:00
        (14, 4, 59, False),
        (19, 8, 0, False),  # Saturday
        (20, 8, 0, False),  # Sunday
    ],
)
def test_commute_is_relevant_only_in_the_window_on_workdays(
    day: int, hour: int, minute: int, expected: bool
) -> None:
    assert commute_relevant(at(day, hour, minute), AMSTERDAM) is expected


def test_block_lists_contiguous_phases_for_the_local_day() -> None:
    block = build(at(14, 14), AMSTERDAM)
    assert [p["id"] for p in block["phases"]] == list(day_context.PHASES)
    assert block["phases"][0]["from"] == "2026-12-14T00:00:00+01:00"
    assert block["phases"][-1]["until"] == "2026-12-15T00:00:00+01:00"
    for earlier, later in zip(block["phases"], block["phases"][1:], strict=False):
        assert earlier["until"] == later["from"]
    assert block["phase"] == "midday"
    assert block["commute"] == {
        "relevant": False,
        "window": {
            "relevantFrom": "2026-12-14T05:00:00+01:00",
            "relevantUntil": "2026-12-14T10:00:00+01:00",
        },
    }
    assert block["dayType"] == "workday" and block["weekday"] == "mon"
    assert block["validUntil"] == "2026-12-15T00:00:00+01:00"


def test_weekend_has_no_commute_window() -> None:
    block = build(at(19, 8), AMSTERDAM)
    assert block["dayType"] == "free"
    assert block["commute"] == {"relevant": False, "window": None}


@pytest.mark.parametrize(
    ("day", "month", "offset", "length_hours"),
    [(29, 3, "+01:00", 23), (25, 10, "+02:00", 25)],
)
def test_daylight_saving_days_keep_absolute_boundaries(
    day: int, month: int, offset: str, length_hours: int
) -> None:
    block = build(datetime(2026, month, day, 3, 30, tzinfo=UTC), AMSTERDAM)
    first, last = block["phases"][0], block["phases"][-1]
    start = datetime.fromisoformat(first["from"])
    end = datetime.fromisoformat(last["until"])
    assert (end - start).total_seconds() == length_hours * 3600
    assert first["from"].endswith(offset)


def test_routines_file_overrides_only_what_it_names(tmp_path: Path) -> None:
    path = tmp_path / "routines.local.toml"
    path.write_text(
        '[routines]\nworkdays = ["mon", "wed"]\ncommute_until = "09:00"\n',
        encoding="utf-8",
    )
    routines = load_routines(path)
    assert routines.workdays == (0, 2)
    assert routines.origins is not None
    assert routines.origins["commute_until"] == "filled"
    assert routines.origins["dinner_from"] == "standard"
    assert commute_relevant(at(14, 8, 30), AMSTERDAM, routines) is True
    assert commute_relevant(at(14, 9, 30), AMSTERDAM, routines) is False
    assert commute_relevant(at(15, 8, 30), AMSTERDAM, routines) is False  # Tuesday


@pytest.mark.parametrize(
    "body",
    [
        '[routines]\nmorning_from = "25:00"\n',
        '[routines]\nworkdays = ["monday"]\n',
        "[routines]\nworkdays = []\n",
        "[routines]\nsurprise = 1\n",
        '[routines]\nmidday_from = "04:00"\n',
        '[routines]\ncommute_from = "10:00"\ncommute_until = "09:00"\n',
        "[other]\nx = 1\n",
        "not toml [",
    ],
)
def test_invalid_routines_are_rejected(tmp_path: Path, body: str) -> None:
    path = tmp_path / "routines.local.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_routines(path)


def test_missing_routines_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_routines(tmp_path / "absent.toml")


def test_defaults_are_a_valid_routine() -> None:
    assert isinstance(day_context.DEFAULT_ROUTINES, Routines)


@pytest.mark.parametrize(
    ("year", "easter", "kings", "ascension", "whit_monday"),
    [
        (
            2025,
            date(2025, 4, 20),
            date(2025, 4, 26),
            date(2025, 5, 29),
            date(2025, 6, 9),
        ),
        (
            2026,
            date(2026, 4, 5),
            date(2026, 4, 27),
            date(2026, 5, 14),
            date(2026, 5, 25),
        ),
        (
            2027,
            date(2027, 3, 28),
            date(2027, 4, 27),
            date(2027, 5, 6),
            date(2027, 5, 17),
        ),
        (
            2038,
            date(2038, 4, 25),
            date(2038, 4, 27),
            date(2038, 6, 3),
            date(2038, 6, 14),
        ),
    ],
)
def test_dutch_holidays_are_calculated(
    year: int, easter: date, kings: date, ascension: date, whit_monday: date
) -> None:
    days = day_context.dutch_holidays(year)
    assert day_context.easter(year) == easter
    assert days[kings] == "kings-day" and days[ascension] == "ascension"
    assert days[whit_monday] == "whit-monday"
    assert (
        days[date(year, 12, 25)] == "christmas" and days[date(year, 1, 1)] == "new-year"
    )
    assert days[easter] == "easter"


def test_liberation_day_is_free_only_in_lustrum_years() -> None:
    assert date(2025, 5, 5) in day_context.dutch_holidays(2025)
    assert date(2026, 5, 5) not in day_context.dutch_holidays(2026)


def test_a_public_holiday_on_a_workday_has_no_commute_advice() -> None:
    kings = at(27, 8, month=4)  # Monday 27 April 2026, Koningsdag
    block = build(kings, AMSTERDAM)
    assert (block["dayType"], block["freeBecause"]) == ("free", "kings-day")
    assert block["commute"] == {"relevant": False, "window": None}
    assert block["tomorrow"]["dayType"] == "workday"
    assert build(at(24, 20), AMSTERDAM)["tomorrow"] == {
        "date": "2026-12-25",
        "weekday": "fri",
        "dayType": "free",
        "freeBecause": "christmas",
    }


def test_holidays_can_be_switched_off_and_single_days_added(tmp_path: Path) -> None:
    path = tmp_path / "routines.local.toml"
    path.write_text(
        '[routines]\nholidays = false\ndays_off = ["2026-12-15", 2026-12-16]\n'
    )
    routines = load_routines(path)
    assert day_context.day_kind(date(2026, 12, 15), routines) == ("free", "day-off")
    assert day_context.day_kind(date(2026, 12, 16), routines) == ("free", "day-off")
    assert day_context.day_kind(date(2026, 4, 27), routines) == ("workday", None)
    assert routines.origins is not None
    assert routines.origins["holidays"] == "filled"


@pytest.mark.parametrize(
    "body",
    [
        'holidays = "yes"',
        'days_off = "2026-12-15"',
        'days_off = ["15-12-2026"]',
        'days_off = ["2026-02-30"]',
        "days_off = [5]",
    ],
)
def test_invalid_holiday_settings_are_rejected(tmp_path: Path, body: str) -> None:
    path = tmp_path / "routines.local.toml"
    path.write_text(f"[routines]\n{body}\n")
    with pytest.raises(ConfigurationError):
        load_routines(path)


def _card(kind: str, tone: str = "info") -> dict[str, str]:
    return {"id": kind, "kind": kind, "tone": tone}


EVERYTHING = [
    _card("commute-leave-now", "good"),
    _card("frost", "caution"),
    _card("umbrella", "caution"),
    _card("clothing"),
    _card("dishwasher-solar", "good"),
    _card("washer-postpone"),
    _card("dryer-today"),
]


@pytest.mark.parametrize(
    ("phase", "kinds"),
    [
        # leaving the house: the commute first, then dress for it
        ("morning", ["commute-leave-now", "frost", "umbrella"]),
        # the afternoon plans machines and watches the weather; no commute, no clothing
        ("midday", ["frost", "umbrella", "dishwasher-solar"]),
        ("dinner", ["frost", "umbrella", "dishwasher-solar"]),
        # evening and night: only what matters tonight, no clothing for the moment
        ("evening", ["frost", "dishwasher-solar", "washer-postpone"]),
        ("night", ["frost"]),
    ],
)
def test_each_part_of_the_day_shows_at_most_three_fitting_cards(
    phase: str, kinds: list[str]
) -> None:
    chosen = day_context.select_cards(phase, EVERYTHING)
    assert [c["kind"] for c in chosen] == kinds
    assert len(chosen) <= day_context.MAX_CARDS


@pytest.mark.parametrize("phase", ["midday", "dinner", "evening", "night"])
def test_clothing_and_commute_never_appear_after_the_morning(phase: str) -> None:
    kinds = {c["kind"] for c in day_context.select_cards(phase, EVERYTHING)}
    assert not kinds & {"clothing", "commute-leave-now"}


@pytest.mark.parametrize(
    ("phase", "shown"),
    [
        ("night", False),  # nobody puts a bin out at three o'clock
        ("morning", True),  # the morning of the collection
        ("midday", False),  # too late to advise; nothing is said about what happened
        ("dinner", True),  # the evening before starts at dinner
        ("evening", True),
    ],
)
def test_the_bin_card_belongs_to_the_morning_and_the_evening_before(
    phase: str, shown: bool
) -> None:
    chosen = day_context.select_cards(phase, [_card("waste-out", "caution")])
    assert bool(chosen) is shown


def test_cards_that_are_not_offered_are_not_invented() -> None:
    assert day_context.select_cards("evening", [_card("clothing")]) == []
    assert day_context.select_cards("morning", []) == []


@pytest.mark.parametrize(
    ("kind", "tone", "group"),
    [
        ("commute-delays", "alert", "commute"),
        ("washer-today", "good", "appliance"),
        ("robot-vacuum-today", "info", "appliance"),
        ("frost", "caution", "weather-alert"),
        ("storm", "alert", "weather-alert"),
        ("raincoat", "caution", "weather"),
        ("clothing", "info", "clothing"),
    ],
)
def test_advice_kinds_fall_into_groups(kind: str, tone: str, group: str) -> None:
    assert day_context.card_group(kind, tone) == group


def test_snapshot_publishes_the_card_policy_it_applies() -> None:
    policy = build(at(14, 14), AMSTERDAM)["cards"]
    assert policy["max"] == 3
    assert policy["phases"]["evening"] == ["weather-alert", "waste", "appliance"]
    assert set(policy["phases"]) == set(day_context.PHASES)
    assert set(policy["groups"]) == set(day_context.CARD_GROUPS)
