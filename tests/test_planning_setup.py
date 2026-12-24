"""The appliance wizard's draft: what it writes, keeps and refuses."""

from pathlib import Path

import pytest

from habiwise import planning_setup
from habiwise.planning_settings import load_settings, parse_settings
from habiwise.startup import ConfigurationError


def draft(**appliances: dict[str, object]) -> dict[str, object]:
    return {
        "fuse_amps": None,
        "cooking": {"start": "18:00", "end": "20:00"},
        "appliances": {
            name: {"enabled": True, **values} for name, values in appliances.items()
        },
    }


def test_saving_writes_a_file_the_planner_reads_and_keeps_unasked_values(
    tmp_path: Path,
) -> None:
    path = tmp_path / "planning.local.toml"
    path.write_text(
        "[household]\nbase_load_w = 250\nmain_fuse_amps = 35\n"
        "[appliances.washer]\nphases = [{ minutes = 30, watts = 2000 }]\n",
        encoding="utf-8",
    )
    base = planning_setup.fingerprint(path)

    planning_setup.save(
        path,
        draft(washer={"finish_by": "21:00"}, dryer={"start_after": "09:00"}),
        base,
    )
    settings = load_settings(path)
    by_id = {spec.id: spec for spec in settings.appliances}

    assert settings.base_load_w == 250
    assert settings.fuse_amps == 25  # "I don't know" removed the old value
    assert (settings.cooking.start.hour, settings.cooking.end.hour) == (18, 20)  # type: ignore[union-attr]
    assert [spec.id for spec in settings.enabled()] == ["washer", "dryer"]
    assert by_id["washer"].phases == ((30, 2000.0),)  # untouched estimate kept
    assert by_id["dryer"].start_after.hour == 9  # type: ignore[union-attr]
    assert path.with_name("planning.previous.local.toml").exists()


def test_a_new_estimate_replaces_the_old_profile(tmp_path: Path) -> None:
    path = tmp_path / "planning.local.toml"
    path.write_text(
        "[appliances.washer]\nphases = [{ minutes = 30, watts = 2000 }]\n",
        encoding="utf-8",
    )
    planning_setup.save(
        path,
        draft(washer={"energy_kwh": 1.0, "duration_minutes": 90}),
        planning_setup.fingerprint(path),
    )
    washer = next(s for s in load_settings(path).appliances if s.id == "washer")

    assert washer.duration.total_seconds() == 90 * 60
    assert washer.energy_kwh == pytest.approx(1.0)


def test_unchosen_default_appliances_are_switched_off_and_no_cooking_is_kept() -> None:
    table = planning_setup.build_table(
        {"fuse_amps": 16, "cooking": None, "appliances": {}}, None
    )
    settings = parse_settings(table)

    assert settings.enabled() == ()
    assert settings.cooking is None
    assert settings.fuse_amps == 16
    with pytest.raises(ConfigurationError, match="at least one"):
        planning_setup.validate({"cooking": None, "appliances": {}}, None)


def test_a_changed_file_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "planning.local.toml"
    path.write_text("[household]\nbase_load_w = 200\n", encoding="utf-8")
    stale = planning_setup.fingerprint(path)
    path.write_text("[household]\nbase_load_w = 400\n", encoding="utf-8")

    with pytest.raises(planning_setup.Conflict):
        planning_setup.save(path, draft(washer={}), stale)
    assert "400" in path.read_text(encoding="utf-8")


def test_bad_values_are_rejected_before_anything_is_written(tmp_path: Path) -> None:
    path = tmp_path / "planning.local.toml"

    with pytest.raises(ConfigurationError):
        planning_setup.save(path, draft(washer={"finish_by": "25:00"}), None)
    assert not path.exists()


def test_untouched_defaults_are_not_written_as_if_the_household_chose_them() -> None:
    table = planning_setup.build_table(
        {
            "cooking": {"start": "17:30", "end": "19:30"},
            "appliances": {"washer": {"enabled": True, "finish_by": "22:00"}},
        },
        None,
    )

    assert "cooking" not in table
    assert table["appliances"]["washer"] == {}  # type: ignore[index]


def test_a_habit_is_recognised_from_the_saved_times(tmp_path: Path) -> None:
    path = tmp_path / "planning.local.toml"
    saved = draft(
        dishwasher={
            "start_after": "21:00",
            "finish_by": "07:00",
            "finish_next_day": True,
        },
        washer={"finish_by": "21:15"},
    )
    planning_setup.save(path, saved, None)
    appliances = planning_setup.draft_of(path)["appliances"]

    assert appliances["dishwasher"]["habit"] == "night"  # type: ignore[index]
    assert appliances["washer"]["habit"] == "custom"  # type: ignore[index]
    assert load_settings(path).appliances[0].finish_next_day is True


def test_every_habit_is_a_valid_set_of_times() -> None:
    for name, habits in planning_setup.HABITS.items():
        for start, finish, next_day in habits.values():
            parse_settings(
                {
                    "appliances": {
                        name: {
                            "finish_by": finish,
                            "finish_next_day": next_day,
                            **({} if start is None else {"start_after": start}),
                        }
                    }
                }
            )


def test_the_draft_offers_each_habit_with_its_times(tmp_path: Path) -> None:
    habits = planning_setup.draft_of(tmp_path / "none.local.toml")["habits"]

    assert habits["dishwasher"]["night"] == ["21:00", "07:00", True]  # type: ignore[index]
    assert habits["robot-vacuum"]["any"] == [None, "17:00", False]  # type: ignore[index]


def test_an_appliance_the_household_only_timed_still_shows_estimates(
    tmp_path: Path,
) -> None:
    path = tmp_path / "planning.local.toml"
    path.write_text('[appliances.washer]\nfinish_by = "21:00"\n', encoding="utf-8")
    washer = planning_setup.draft_of(path)["appliances"]["washer"]  # type: ignore[index]

    assert washer["energy_kwh"] is None and washer["duration_minutes"] is None
