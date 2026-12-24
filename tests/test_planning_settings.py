"""Planning settings: documented defaults, origins and strict validation."""

from datetime import time
from pathlib import Path

import pytest

from habiwise.planning_settings import (
    FILLED,
    STANDARD,
    default_settings,
    load_settings,
    parse_settings,
)
from habiwise.startup import ConfigurationError


def origin(settings: object, key: str) -> str:
    rows = settings.listing()  # type: ignore[attr-defined]
    return next(str(row["origin"]) for row in rows if row["key"] == key)


def test_defaults_are_labelled_assumptions() -> None:
    settings = default_settings()

    assert settings.base_load_w == 300.0
    assert settings.limit_w == 25 * 230
    assert settings.cooking is not None
    assert (settings.cooking.start, settings.cooking.end) == (
        time(17, 30),
        time(19, 30),
    )
    assert [spec.id for spec in settings.enabled()] == ["dishwasher", "washer"]
    assert {row["origin"] for row in settings.listing()} == {STANDARD}


def test_a_file_enables_appliances_and_marks_what_the_household_filled_in() -> None:
    settings = parse_settings(
        {
            "household": {"base_load_w": 250, "main_fuse_amps": 35},
            "cooking": {"enabled": False},
            "appliances": {
                "dryer": {
                    "power_w": 2000,
                    "duration_minutes": 90,
                    "finish_by": "21:30",
                },
                "robot-vacuum": {},
                "washer": {
                    "phases": [
                        {"minutes": 30, "watts": 2000},
                        {"minutes": 90, "watts": 200},
                    ]
                },
            },
        }
    )
    by_id = {spec.id: spec for spec in settings.appliances}

    assert settings.cooking is None
    assert origin(settings, "base_load_w") == FILLED
    assert origin(settings, "mains_voltage") == STANDARD
    assert settings.limit_w == 35 * 230
    assert by_id["dryer"].enabled and by_id["robot-vacuum"].enabled
    assert by_id["dryer"].profile_w == (2000.0,) * 6
    assert by_id["dryer"].finish_by == time(21, 30)
    assert by_id["washer"].profile_w == (2000.0, 2000.0, *([200.0] * 6))
    assert by_id["washer"].energy_kwh == pytest.approx(1.0 + 0.3)
    assert origin(settings, "appliances.dryer.energy_kwh") == FILLED
    assert origin(settings, "appliances.robot-vacuum.energy_kwh") == STANDARD


def test_feed_in_value_follows_the_market_price_with_a_surcharge() -> None:
    feed = default_settings().feed_in

    assert feed.value(0.10) == pytest.approx(0.10 + 0.02 + 0.01)
    assert feed.value(-0.05) == pytest.approx(
        -0.05 + 0.02
    )  # no share of a negative price


@pytest.mark.parametrize(
    "table",
    [
        {"unknown": 1},
        {"household": {"main_fuse_amps": 1}},
        {"cooking": {"start": "7pm"}},
        {"appliances": {"toaster": {}}},
        {"appliances": {"dryer": {"duration_minutes": 20}}},
        {"appliances": {"dryer": {"power_w": 1, "energy_kwh": 1}}},
        {"appliances": {"dryer": {"phases": []}}},
    ],
)
def test_invalid_settings_are_rejected(table: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError):
        parse_settings(table)


def test_a_file_is_read_from_disk_and_a_missing_one_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "planning.local.toml"
    path.write_text(
        "[household]\nbase_load_w = 200\n[appliances.dryer]\npower_w = 2500\n"
    )

    assert load_settings(path).base_load_w == 200.0
    with pytest.raises(ConfigurationError):
        load_settings(tmp_path / "missing.toml")


def test_start_after_is_read_labelled_and_must_be_a_quarter_hour() -> None:
    settings = parse_settings({"appliances": {"washer": {"start_after": "07:15"}}})
    washer = next(spec for spec in settings.appliances if spec.id == "washer")

    assert washer.start_after == time(7, 15)
    assert origin(settings, "appliances.washer.start_after") == FILLED
    with pytest.raises(ConfigurationError, match="quarter hour"):
        parse_settings({"appliances": {"washer": {"start_after": "07:10"}}})
