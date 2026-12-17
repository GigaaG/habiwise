from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from habiwise.weather_briefing import (
    advice,
    beaufort,
    condition,
    demonstration_forecast,
    forecast_record,
    weather_block,
)

NOW = datetime(2026, 12, 15, 6, 30, tzinfo=UTC)
AMSTERDAM = ZoneInfo("Europe/Amsterdam")


def _hours(*precipitation: float, temperature: float = 5.0) -> list[dict[str, object]]:
    first = NOW.replace(minute=0)
    return [
        {
            "validAt": (first + timedelta(hours=i + 1)).isoformat(),
            "temperatureC": temperature,
            "precipitationMm": mm,
        }
        for i, mm in enumerate(precipitation)
    ]


def _kinds(items: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    return {str(item["kind"]): item for item in items}


@pytest.mark.parametrize(
    ("speed", "force"),
    [
        (None, None),
        (0.0, 0),
        (2.0, 1),
        (19.0, 3),
        (38.0, 5),
        (39.0, 6),
        (49.9, 6),
        (130.0, 12),
    ],
)
def test_beaufort_follows_the_wmo_scale(speed: float | None, force: int | None) -> None:
    assert beaufort(speed) == force


@pytest.mark.parametrize(
    ("feels", "wind", "level", "extras"),
    [
        (16.0, 2, "none", []),
        (10.0, 5, "light", ["scarf"]),
        (3.0, 2, "warm", ["gloves"]),
        (0.0, 2, "winter", ["gloves", "hat"]),
        (-6.0, 2, "arctic", ["gloves", "hat", "scarf"]),
    ],
)
def test_clothing_follows_the_feels_like_temperature(
    feels: float, wind: int, level: str, extras: list[str]
) -> None:
    current = {"apparentTemperatureC": feels, "windBeaufort": wind}
    clothing = _kinds(advice(current, _hours(0.0), NOW))["clothing"]
    assert clothing["params"] == {
        "level": level,
        "extras": extras,
        "feelsLikeC": feels,
        "windBft": wind,
    }


def test_rain_within_ten_hours_needs_an_umbrella_or_a_raincoat_in_wind() -> None:
    hourly = _hours(0.0, 0.2, 0.4, 1.5, 0.0)
    calm = _kinds(advice({"windBeaufort": 3}, hourly, NOW))
    assert calm["umbrella"]["params"] == {
        "from": "2026-12-15T08:00:00+00:00",
        "until": "2026-12-15T10:00:00+00:00",
        "maxMm": 1.5,
        "windBft": 3,
    }
    assert calm["umbrella"]["reason"] == {
        "kind": "rain-expected",
        "params": {"probability": "unavailable"},
    }
    assert "raincoat" in _kinds(advice({"windBeaufort": 6}, hourly, NOW))
    # Rain beyond ten hours, or below 0.3 mm per hour, gives no rain advice.
    later = _hours(*([0.0] * 10), 2.0) + _hours(0.29)
    assert not {"umbrella", "raincoat"} & _kinds(advice({}, later, NOW)).keys()


@pytest.mark.parametrize(("temperature", "frost"), [(0.0, True), (0.1, False)])
def test_frost_follows_the_coldest_hour(temperature: float, frost: bool) -> None:
    items = _kinds(advice({}, _hours(0.0, 0.0, temperature=temperature), NOW))
    assert ("frost" in items) is frost


def test_missing_values_give_no_advice_instead_of_guesses() -> None:
    hourly = [
        {"validAt": NOW.isoformat(), "temperatureC": None, "precipitationMm": None}
    ]
    assert advice({"apparentTemperatureC": None}, hourly, NOW) == []


def test_records_and_blocks_keep_only_presentation_neutral_values() -> None:
    record = forecast_record(demonstration_forecast(NOW), AMSTERDAM, simulated=True)
    assert "requested" not in str(record) and "grid" not in str(record)
    block = weather_block(record, NOW + timedelta(hours=1))
    assert block["provenance"] == "simulated"
    assert block["current"]["windBeaufort"] == 2  # type: ignore[index]
    outlook = block["outlook"]
    assert isinstance(outlook, dict) and outlook["hours"] == 12
    assert str(outlook["until"]).endswith("+01:00")
    assert weather_block(None, NOW, missing="missing-home") == {
        "provenance": "unavailable",
        "reason": "missing-home",
    }


@pytest.mark.parametrize(
    ("code", "rain", "expected"),
    [
        (None, None, None),
        (1, 0.0, "clear"),
        (2, 0.0, "partly-cloudy"),
        (3, 0.0, "cloudy"),
        (45, 0.0, "fog"),
        (61, 1.0, "rain"),
        (61, 4.0, "heavy-rain"),
        (82, 1.0, "heavy-rain"),
        (73, 0.5, "snow"),
        (123, 0.0, None),
    ],
)
def test_weather_codes_map_to_coarse_conditions(
    code: int | None, rain: float | None, expected: str | None
) -> None:
    assert condition(code, rain) == expected
