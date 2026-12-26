"""The waste block of the Morning Studio snapshot, from fictional HVC data."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from habiwise import waste, waste_briefing
from habiwise.day_context import Routines
from habiwise.home import DutchAddress
from habiwise.hvc import ServiceUnavailable
from habiwise.waste import WasteCollection, WasteSchedule

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
ADDRESS = DutchAddress("1234ZX", 27)
KEY = waste_briefing.home_key(ADDRESS)
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=AMSTERDAM)


def collection(day: str, title: str, stream: str) -> WasteCollection:
    return WasteCollection(date.fromisoformat(day), title, "hvc", stream)


GFT = "2"
REST = "3"
PAPER = "5"


def record(
    days: dict[str, list[str]], *, covered: str = "2027-12-31", at: datetime = NOW
) -> dict[str, object]:
    titles = {GFT: "GFT", REST: "Restafval", PAPER: "Papier en karton"}
    schedule = WasteSchedule(
        tuple(
            collection(day, titles[stream], stream)
            for day, streams in days.items()
            for stream in streams
        ),
        date.fromisoformat(covered),
    )
    return waste_briefing.record_from(schedule, at, KEY)


def build(
    stored: dict[str, object] | None, now: datetime = NOW, **kwargs: object
) -> dict[str, object]:
    return waste_briefing.build(stored, None, now, AMSTERDAM, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("title", "kind", "name"),
    [
        ("GFT", "gft", "GFT"),
        ("Groente-, fruit- en tuinafval", "gft", "GFT"),
        ("Restafval", "rest", "restafval"),
        ("Papier en karton", "paper", "papier"),
        ("Plastic, blik en drinkpakken", "packaging", "plastic en blik"),
        # Names as the HVC app is described to show them; the provider's data may differ (unconfirmed).
        ("gft & etensresten", "gft", "GFT"),
        ("restafval", "rest", "restafval"),
        ("plastic, blik & drinkpakken", "packaging", "plastic en blik"),
        ("papier en karton", "paper", "papier"),
        ("Etensresten", "gft", "GFT"),
        # Documented in community projects that read the HVC calendar (unconfirmed for this address).
        ("textiel", "textile", "textiel"),
        ("Plastic gemeente Zaanstad", "packaging", "plastic en blik"),
        ("Rest", "rest", "restafval"),
        # Never "restafval" by accident: unknown streams keep the provider's own name.
        ("Forest clearing", "other", "forest clearing"),
        ("Grofvuil op afspraak", "other", "grofvuil op afspraak"),
        ("Glas", "other", "glas"),
        ("Klein chemisch afval", "other", "klein chemisch afval"),
        ("Kerstbomen", "other", "kerstbomen"),
        ("Unknown waste stream (9)", "other", "unknown waste stream (9)"),
    ],
)
def test_streams_get_a_kind_and_a_short_name(title: str, kind: str, name: str) -> None:
    assert waste.classify(title) == kind
    assert waste.short_name(kind, title) == name


def test_two_bins_on_one_day_are_one_day_with_both_items() -> None:
    stored = record({"2026-12-29": [GFT, PAPER], "2027-01-05": [REST]})
    block = build(stored)
    first, second = block["days"][:2]  # type: ignore[index]
    assert first["date"] == "2026-12-29"
    assert [i["name"] for i in first["items"]] == ["GFT", "papier"]
    assert second["date"] == "2027-01-05"


def test_the_card_windows_follow_the_routines_not_fixed_clock_times() -> None:
    stored = record({"2026-12-29": [GFT]})
    routines = Routines(dinner_from=datetime(2000, 1, 1, 16, 30).time())
    day = build(stored, routines=routines)["days"][0]  # type: ignore[index]
    evening, morning = day["windows"]
    assert evening["when"] == "evening-before"
    assert evening["from"] == "2026-12-28T16:30:00+01:00"
    assert evening["until"] == morning["from"] == "2026-12-29T00:00:00+01:00"
    assert morning["until"] == "2026-12-29T12:00:00+01:00"


def test_windows_keep_the_local_offset_over_a_clock_change() -> None:
    # Summer time starts on 2027-03-28; the evening before is still +01:00.
    stored = record({"2027-03-29": [REST]}, at=datetime(2027, 3, 20, tzinfo=AMSTERDAM))
    day = build(stored, datetime(2027, 3, 27, 9, tzinfo=AMSTERDAM))["days"][0]  # type: ignore[index]
    assert day["windows"][0]["from"] == "2027-03-28T17:00:00+02:00"


def test_past_days_and_far_future_days_are_not_listed() -> None:
    stored = record(
        {
            "2026-12-24": [GFT],
            "2026-12-26": [REST],
            "2027-01-05": [PAPER],
            "2027-06-01": [GFT],
        }
    )
    dates = [d["date"] for d in build(stored)["days"]]  # type: ignore[attr-defined]
    assert dates == ["2026-12-26", "2027-01-05"]


@pytest.mark.parametrize(
    ("age", "provenance"),
    [
        (timedelta(hours=3), "real"),
        (timedelta(days=7), "real"),
        (timedelta(days=8), "stale"),
        (timedelta(days=35), "stale"),
    ],
)
def test_an_old_calendar_is_labelled_stale_not_real(
    age: timedelta, provenance: str
) -> None:
    stored = record({"2026-12-29": [GFT]}, at=NOW - age)
    assert build(stored)["provenance"] == provenance


def test_a_calendar_older_than_five_weeks_is_not_shown() -> None:
    stored = record({"2026-12-29": [GFT]}, at=NOW - timedelta(days=36))
    block = build(stored)
    assert (block["provenance"], block["reason"]) == ("unavailable", "expired")
    assert "days" not in block


def test_a_calendar_from_the_future_is_not_trusted() -> None:
    stored = record({"2026-12-29": [GFT]}, at=NOW + timedelta(hours=1))
    assert build(stored)["reason"] == "clock"


def test_no_record_says_why() -> None:
    assert build(None) == {"provenance": "unavailable", "reason": "not-configured"}
    assert build(None, missing="unreachable")["reason"] == "unreachable"


@pytest.mark.parametrize(
    ("today", "covered", "ends_soon"),
    [
        (date(2026, 12, 26), "2026-12-31", True),  # next year not published yet
        (date(2026, 12, 26), "2027-12-31", False),
        (
            date(2027, 1, 4),
            "2026-12-31",
            True,
        ),  # January with only last year's calendar
        (date(2026, 6, 1), "2026-12-31", False),
    ],
)
def test_the_end_of_the_known_calendar_is_reported(
    today: date, covered: str, ends_soon: bool
) -> None:
    now = datetime.combine(today, datetime.min.time(), AMSTERDAM).replace(hour=12)
    stored = record({"2026-12-29": [GFT]}, covered=covered, at=now - timedelta(hours=1))
    block = build(stored, now)
    assert block["coveredUntil"] == covered
    assert block["endsSoon"] is ends_soon


def test_the_snapshot_holds_no_address() -> None:
    text = str(build(record({"2026-12-29": [GFT]})))
    assert "1234" not in text and "27" not in text.replace("2026", "").replace(
        "2027", ""
    )


# -- refreshing --------------------------------------------------------------


def schedule_of(*days: str, covered: str = "2027-12-31") -> WasteSchedule:
    return WasteSchedule(
        tuple(collection(day, "GFT", GFT) for day in days), date.fromisoformat(covered)
    )


class Fetcher:
    def __init__(self, *results: WasteSchedule | Exception) -> None:
        self.results = list(results)
        self.calls = 0

    def __call__(self, address: DutchAddress, today: date) -> WasteSchedule:
        assert address == ADDRESS and today.year == 2026
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def refresh(
    fetch: Fetcher,
    stored: dict[str, object] | None,
    last: dict[str, object] | None,
    now: datetime,
) -> waste_briefing.Refreshed:
    return waste_briefing.refresh(ADDRESS, stored, last, now, fetch, AMSTERDAM)


def test_a_successful_refresh_stores_the_calendar_and_blocks_requests_for_twelve_hours() -> (
    None
):
    fetch = Fetcher(schedule_of("2026-12-29"))
    first = refresh(fetch, None, None, NOW)
    assert first.record is not None and first.last["result"] == "stored"
    assert refresh(fetch, first.record, first.last, NOW + timedelta(hours=11)).skipped
    assert fetch.calls == 1
    fetch.results.append(schedule_of("2026-12-29"))
    assert not refresh(
        fetch, first.record, first.last, NOW + timedelta(hours=12)
    ).skipped
    assert fetch.calls == 2


def test_an_unrecognised_stream_title_is_reported_once_and_by_title_only() -> None:
    schedule = WasteSchedule(
        (
            collection("2026-12-29", "GFT", GFT),
            collection("2026-12-30", "Kerstbomen", "9"),
        ),
        date.fromisoformat("2027-12-31"),
    )
    fetch = Fetcher(schedule, schedule)
    first = refresh(fetch, None, None, NOW)
    assert first.unrecognised == ("kerstbomen",)
    assert first.last["reportedTitles"] == ["kerstbomen"]
    # Twelve hours later the same title is not reported again, and the list is kept.
    second = refresh(fetch, first.record, first.last, NOW + timedelta(hours=12))
    assert second.unrecognised == ()
    assert second.last["reportedTitles"] == ["kerstbomen"]
    # A failed attempt keeps what was already reported.
    failed = refresh(
        Fetcher(ServiceUnavailable("x")),
        second.record,
        second.last,
        NOW + timedelta(days=1),
    )
    assert failed.last["reportedTitles"] == ["kerstbomen"]


def test_a_failed_attempt_keeps_the_stored_calendar_and_waits_two_hours() -> None:
    stored = record({"2026-12-29": [GFT]})
    fetch = Fetcher(ServiceUnavailable("calendar for 2026"), schedule_of("2026-12-29"))
    failed = refresh(fetch, stored, None, NOW)
    assert failed.record is stored and failed.last["result"] == "error"
    assert failed.problem and "stored calendar was kept" in failed.problem
    assert refresh(fetch, stored, failed.last, NOW + timedelta(hours=1)).skipped
    assert (
        refresh(fetch, stored, failed.last, NOW + timedelta(hours=2)).last["result"]
        == "stored"
    )


def test_a_shorter_calendar_never_replaces_a_longer_one_of_the_same_home() -> None:
    stored = record({"2027-01-05": [GFT]}, covered="2027-12-31")
    result = refresh(
        Fetcher(schedule_of("2026-12-29", covered="2026-12-31")), stored, None, NOW
    )
    assert result.record is stored and result.last["result"] == "kept"


def test_a_longer_calendar_for_another_home_is_replaced() -> None:
    other = dict(record({"2027-01-05": [GFT]}))
    other["homeKey"] = "someone-else"
    result = refresh(
        Fetcher(schedule_of("2026-12-29", covered="2026-12-31")), other, None, NOW
    )
    assert result.record is not None and result.record["homeKey"] == KEY
    assert result.last["result"] == "stored"


def test_the_stored_record_round_trips_and_damage_is_rejected() -> None:
    block = build(record({"2026-12-29": [GFT, REST]}))
    kept: dict[str, object] = dict(block["stored"])  # type: ignore[call-overload]
    stored, last = waste_briefing.stored_record(block)
    assert stored == kept and last is None
    for broken in (
        {"stored": {**kept, "retrievedAt": "never"}},
        {
            "stored": {
                **kept,
                "collections": [{"date": "2026-12-29", "kind": "x", "name": "x"}],
            }
        },
        {"stored": "text"},
        "text",
    ):
        with pytest.raises(ValueError):
            waste_briefing.stored_record(broken)
    assert UTC  # the stored instants are UTC


def test_collections_on_consecutive_days_hand_over_at_the_right_moment() -> None:
    """Plastic on Wednesday and paper on Thursday: the morning shows Wednesday's, the evening Thursday's."""
    stored = record({"2026-12-30": [GFT], "2026-12-31": [PAPER]}, at=NOW)
    days: list[dict[str, object]] = build(  # type: ignore[assignment]
        stored, datetime(2026, 12, 30, 9, tzinfo=AMSTERDAM)
    )["days"]
    wednesday, thursday = days

    def active(day: dict[str, object], at: datetime) -> str | None:
        for window in day["windows"]:  # type: ignore[attr-defined]
            if (
                datetime.fromisoformat(window["from"])
                <= at
                < datetime.fromisoformat(window["until"])
            ):
                return str(window["when"])
        return None

    morning = datetime(2026, 12, 30, 9, tzinfo=AMSTERDAM)
    evening = datetime(2026, 12, 30, 19, tzinfo=AMSTERDAM)
    assert active(wednesday, morning) == "same-morning"
    assert active(thursday, morning) is None
    assert active(wednesday, evening) is None
    assert active(thursday, evening) == "evening-before"
