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
                for h in range(24)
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
    run = result["runs"][0]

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

    assert result["day"] == "tomorrow"
    assert result["from_h"] == 0.0 and result["runs"]
    assert (
        planning_preview.preview(settings(washer={}), AMS, evening, snapshot())["day"]
        == "today"
    )
