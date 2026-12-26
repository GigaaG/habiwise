"""Editing the household's private files from the phone keeps everything else in them."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from habiwise import config_edit, day_context, home_jobs, setup_config
from habiwise.home import Coordinates, DutchAddress, ResolvedAddress
from habiwise.news import load_sources
from habiwise.startup import load_home_profile


def resolved(address: DutchAddress) -> ResolvedAddress:
    return ResolvedAddress(
        "test",
        datetime(2026, 12, 26, tzinfo=UTC),
        canonical_address="Voorbeeldstraat 5, 1234AB Voorbeeldstad",
        locality="Voorbeeldstad",
        coordinates=Coordinates(52.5, 4.6),
    )


ADDRESS = {"postal_code": "1234 AB", "house_number": "5"}
HOUSEHOLD = home_jobs.HOUSEHOLD


# -- config_edit --------------------------------------------------------------


def test_set_keys_changes_only_what_it_is_told_to() -> None:
    text = '# mine\n[routines]\nworkdays = ["mon"]  # old\nmorning_from = "06:00"\n\n[other]\nx = 1\n'
    edited = config_edit.set_keys(
        text, "routines", {"workdays": ["mon", "tue"], "commute_from": "06:30"}
    )
    assert (
        "# mine" in edited and 'morning_from = "06:00"' in edited and "x = 1" in edited
    )
    assert 'workdays = ["mon", "tue"]' in edited
    assert edited.index("commute_from") < edited.index("[other]")


def test_set_keys_creates_the_table_and_edits_the_top_of_a_file() -> None:
    assert '[routines]\nworkdays = ["mon"]' in config_edit.set_keys(
        "", "routines", {"workdays": ["mon"]}
    )
    top = config_edit.set_keys("via = []\n[x]\na = 1\n", None, {"origin": "1,2"})
    assert top.index("origin") < top.index("[x]") and "via = []" in top


def test_remove_table_takes_the_children_and_nothing_else() -> None:
    text = "[integrations]\na = 1\n[home]\nb = 2\n[home.address]\nc = 3\n[homestead]\nd = 4\n"
    kept = config_edit.remove_table(text, "home")
    assert "[home]" not in kept and "[home.address]" not in kept
    assert "[integrations]" in kept and "[homestead]" in kept


def test_a_refused_edit_leaves_the_file_and_the_backup_alone(tmp_path: Path) -> None:
    path = tmp_path / "x.local.toml"
    path.write_text("a = 1\n")

    def refuse(_: Path) -> None:
        raise ValueError

    with pytest.raises(config_edit.EditRefused):
        config_edit.write_checked(
            path, "broken", refuse, tmp_path / "x.previous.local.toml"
        )
    assert path.read_text() == "a = 1\n"
    assert not (tmp_path / "x.previous.local.toml").exists()
    config_edit.write_checked(
        path, "a = 2\n", lambda _: None, tmp_path / "x.previous.local.toml"
    )
    assert (tmp_path / "x.previous.local.toml").read_text() == "a = 1\n"


# -- the settings ---------------------------------------------------------------


def test_the_home_address_is_set_checked_and_cached(tmp_path: Path) -> None:
    path = tmp_path / HOUSEHOLD
    path.write_text(
        '# my file\n[integrations]\n\n[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n[home.coordinates]\nlatitude = 1.0\nlongitude = 2.0\n'
    )
    shown = setup_config.save_home(tmp_path, ADDRESS, resolved)
    assert shown["place"] == "Voorbeeldstad"
    text = path.read_text()
    assert (
        "# my file" in text
        and "[integrations]" in text
        and "[home.coordinates]" not in text
    )
    profile = load_home_profile(path)
    assert profile and profile.address == DutchAddress.parse("1234AB", 5, None, None)
    assert profile.coordinates == Coordinates(52.5, 4.6)  # from the cached lookup
    assert (tmp_path / "household.previous.local.toml").is_file()


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"postal_code": "12", "house_number": "5"}, "address"),
        ({"postal_code": "1234AB", "house_number": "x"}, "address"),
    ],
)
def test_a_bad_address_is_refused_before_any_lookup(
    tmp_path: Path, fields: dict[str, str], code: str
) -> None:
    def never(_: DutchAddress) -> ResolvedAddress:
        raise AssertionError

    with pytest.raises(setup_config.Problem) as problem:
        setup_config.save_home(tmp_path, fields, never)
    assert problem.value.code == code and not (tmp_path / HOUSEHOLD).exists()


def test_lookup_failures_are_told_apart(tmp_path: Path) -> None:
    from habiwise.pdok import ResolutionError, ServiceUnavailable

    def missing(_: DutchAddress) -> ResolvedAddress:
        raise ResolutionError

    def down(_: DutchAddress) -> ResolvedAddress:
        raise ServiceUnavailable

    with pytest.raises(setup_config.Problem) as one:
        setup_config.save_home(tmp_path, ADDRESS, missing)
    with pytest.raises(setup_config.Problem) as two:
        setup_config.save_home(tmp_path, ADDRESS, down)
    assert (one.value.code, two.value.code) == ("not-found", "lookup")
    assert not (tmp_path / HOUSEHOLD).exists()


def test_the_work_address_needs_a_home_and_keeps_other_commute_settings(
    tmp_path: Path,
) -> None:
    with pytest.raises(setup_config.Problem) as problem:
        setup_config.save_work(tmp_path, ADDRESS, resolved)
    assert problem.value.code == "no-home"
    setup_config.save_home(tmp_path, ADDRESS, resolved)
    (tmp_path / home_jobs.COMMUTE).write_text(
        'origin = "1,1"\ndestination = "2,2"\nvia = ["3,3"]\nbase_map = false\n'
    )
    setup_config.save_work(
        tmp_path, {"postal_code": "5678CD", "house_number": "9"}, resolved
    )
    text = (tmp_path / home_jobs.COMMUTE).read_text()
    assert 'via = ["3,3"]' in text and "base_map = false" in text
    assert 'origin = "52.5,4.6"' in text and 'address = "5678CD 9"' in text
    assert setup_config.read(tmp_path)["work"] == {
        "label": "Voorbeeldstraat 5, 1234AB Voorbeeldstad",
        "postal_code": "5678CD",
        "house_number": 9,
        "house_letter": "",
        "house_number_addition": "",
    }


def test_a_preview_shows_the_found_address_and_writes_nothing(tmp_path: Path) -> None:
    assert (
        setup_config.preview_address(ADDRESS, resolved)["address"]
        == "Voorbeeldstraat 5, 1234AB Voorbeeldstad"
    )
    assert not any(tmp_path.iterdir())


def test_routines_are_validated_and_day_parts_stay(tmp_path: Path) -> None:
    path = tmp_path / home_jobs.ROUTINES
    path.write_text('[routines]\nmorning_from = "06:00"\nevening_from = "21:00"\n')
    setup_config.save_routines(
        tmp_path,
        {
            "workdays": ["mon", "wed"],
            "commute_from": "06:00",
            "commute_until": "09:30",
            "days_off": ["2027-01-04"],
        },
    )
    routines = day_context.load_routines(path)
    assert routines.workdays == (0, 2) and routines.evening_from.hour == 21
    before = path.read_text()
    with pytest.raises(setup_config.Problem) as problem:
        setup_config.save_routines(
            tmp_path,
            {"workdays": ["mon"], "commute_from": "10:00", "commute_until": "09:00"},
        )
    assert problem.value.code == "refused" and path.read_text() == before


def test_known_feeds_switch_and_custom_feeds_are_left_alone(tmp_path: Path) -> None:
    path = tmp_path / home_jobs.NEWS
    path.write_text(
        '# mine\n[[sources]]\nid = "own"\nname = "Own"\nurl = "https://feeds.example.org/a.xml"\n'
    )
    setup_config.set_feed(tmp_path, "nos", True)
    assert {s.id: s.enabled for s in load_sources(path)} == {"own": True, "nos": True}
    setup_config.set_feed(tmp_path, "nos", False)
    assert {s.id: s.enabled for s in load_sources(path)} == {"own": True, "nos": False}
    assert "# mine" in path.read_text()
    shown = {f["id"]: f for f in setup_config.read(tmp_path)["feeds"]}  # type: ignore[attr-defined]
    assert shown["nos"]["enabled"] is False and shown["own"]["custom"] is True
    with pytest.raises(setup_config.Problem):
        setup_config.set_feed(tmp_path, "../x", True)


def test_switching_off_a_feed_that_was_never_on_writes_nothing(tmp_path: Path) -> None:
    setup_config.set_feed(tmp_path, "nos", False)
    assert not (tmp_path / home_jobs.NEWS).exists()
