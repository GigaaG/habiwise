"""The wizard's example day: stored data when present, a seasonal example otherwise."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from habiwise import planning_preview
from habiwise.planning_settings import parse_settings

AMS = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 12, 24, 8, 0, tzinfo=AMS)


def settings(**appliances: dict[str, Any]) -> Any:
    return parse_settings({"cooking": {"enabled": False}, "appliances": appliances})


def snapshot(sun: bool = True, tomorrow: bool = False) -> dict[str, Any]:
    day = NOW.replace(hour=0)
    intervals = [
        {
            "start": (day + timedelta(hours=h)).isoformat(),
            "end": (day + timedelta(hours=h + 1)).isoformat(),
            "price": 0.10 if 11 <= h < 15 else 0.30,
        }
        for h in range(24)
    ]
    if tomorrow:
        later = [
            {
                "start": (day + timedelta(days=1, hours=h)).isoformat(),
                "end": (day + timedelta(days=1, hours=h + 1)).isoformat(),
                "price": 0.10 if 11 <= h < 15 else 0.30,
            }
            for h in range(24)
        ]
    else:
        later = []
    block: dict[str, Any] = {
        "household": {
            "provenance": "real",
            "tariffs": {
                "today": {"intervals": intervals},
                "tomorrow": {"intervals": later},
            },
        }
    }
    if sun:
        block["solarProduction"] = {
            "provenance": "real",
            "hourly": [
                {
                    "start": (day + timedelta(hours=h)).isoformat(),
                    "state": "estimated",
                    "slicesWh": [500.0 if 10 <= h < 15 else 0.0] * 6,
                }
                for h in range(24 * (2 if tomorrow else 1))
            ],
        }
    return block


def test_stored_prices_and_sun_place_the_run_in_the_cheap_sunny_hours() -> None:
    result = planning_preview.preview(
        settings(washer={"finish_by": "22:00"}), AMS, NOW, snapshot()
    )
    run = result["runs"][0]

    assert result["sources"] == {"prices": "stored", "sun": "stored"}
    assert 10 <= run["start_h"] and run["end_h"] <= 15.01
    assert run["why"] == "sun-full"


def test_without_a_snapshot_both_are_labelled_as_an_example() -> None:
    result = planning_preview.preview(settings(washer={}), AMS, NOW, None)

    assert result["sources"] == {"prices": "illustration", "sun": "illustration"}
    assert result["runs"]


def test_a_missing_sun_forecast_is_replaced_but_stored_prices_are_kept() -> None:
    result = planning_preview.preview(
        settings(washer={}), AMS, NOW, snapshot(sun=False)
    )

    assert result["sources"] == {"prices": "stored", "sun": "illustration"}


def test_the_example_sun_follows_the_season() -> None:
    winter = planning_preview.seasonal_sun_w(datetime(2026, 12, 21, tzinfo=UTC), AMS)
    summer = planning_preview.seasonal_sun_w(datetime(2026, 6, 21, tzinfo=UTC), AMS)

    assert winter["peak_w"] < 1000 < 2500 < summer["peak_w"]
    assert winter["half_day"] < 5 < 7 < summer["half_day"]


def test_a_night_habit_ends_the_next_morning_but_starts_today() -> None:
    night = settings(
        dishwasher={
            "start_after": "21:00",
            "finish_by": "07:00",
            "finish_next_day": True,
        }
    )
    result = planning_preview.preview(night, AMS, NOW, None)
    run = next(r for r in result["runs"] if r["id"] == "dishwasher")

    assert 21 <= run["start_h"] < 24
    assert run["end_h"] > 21


def test_unreadable_snapshots_are_ignored(tmp_path: Any) -> None:
    path = tmp_path / "live.local.json"
    path.write_text("{ not json", encoding="utf-8")

    assert planning_preview.read_snapshot(path) is None
    assert planning_preview.read_snapshot(tmp_path / "missing.json") is None


def test_in_the_evening_the_example_day_is_tomorrow_when_its_prices_are_known() -> None:
    evening = NOW.replace(hour=20)
    result = planning_preview.preview(
        settings(washer={"finish_by": "22:00"}), AMS, evening, snapshot(tomorrow=True)
    )

    assert result["day"] == "evening"
    assert result["runs"][0]["start_h"] >= 30  # a daytime run belongs to tomorrow
    assert (
        planning_preview.preview(settings(washer={}), AMS, evening, snapshot())["day"]
        == "today"
    )


NIGHT = {
    "dishwasher": {
        "start_after": "21:00",
        "finish_by": "07:00",
        "finish_next_day": True,
    }
}


def test_a_night_habit_waits_for_tomorrows_prices_instead_of_guessing() -> None:
    result = planning_preview.preview(settings(**NIGHT), AMS, NOW, snapshot())

    assert result["awaiting"] == ["dishwasher"]
    assert "dishwasher" not in {run["id"] for run in result["runs"]}


def test_a_night_run_may_start_after_midnight_when_tomorrow_is_known() -> None:
    evening = NOW.replace(hour=14)
    cheap_night = snapshot(tomorrow=True)
    for item in cheap_night["household"]["tariffs"]["tomorrow"]["intervals"]:
        hour = datetime.fromisoformat(item["start"]).hour
        item["price"] = 0.05 if 2 <= hour < 5 else 0.30
    result = planning_preview.preview(settings(**NIGHT), AMS, evening, cheap_night)
    run = next(r for r in result["runs"] if r["id"] == "dishwasher")

    assert result["awaiting"] == [] and 26 <= run["start_h"] and run["end_h"] <= 29.01


def test_in_the_evening_a_night_run_is_planned_for_tonight() -> None:
    evening = NOW.replace(hour=20)
    result = planning_preview.preview(
        settings(**NIGHT), AMS, evening, snapshot(tomorrow=True)
    )
    run = next(r for r in result["runs"] if r["id"] == "dishwasher")

    assert result["awaiting"] == [] and 21 <= run["start_h"] < 31


def test_runs_are_listed_in_time_order_with_a_real_reason() -> None:
    result = planning_preview.preview(
        settings(washer={"finish_by": "22:00"}, **{"robot-vacuum": {}}),
        AMS,
        NOW,
        snapshot(),
    )
    starts = [run["start_h"] for run in result["runs"]]

    assert starts == sorted(starts)
    assert {run["why"] for run in result["runs"]} <= {"sun-full", "sun-part"}


def test_equal_prices_without_sun_say_so() -> None:
    flat = snapshot()
    for item in flat["household"]["tariffs"]["today"]["intervals"]:
        item["price"] = 0.27
    for hour in flat["solarProduction"]["hourly"]:
        hour["slicesWh"] = [0.0] * 6  # a dark day
    result = planning_preview.preview(settings(washer={}), AMS, NOW, flat)
    washer = next(r for r in result["runs"] if r["id"] == "washer")

    assert washer["why"] == "flat"
