"""The wizard's request handling and the file it writes; no sockets."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from habiwise import solar_setup, solar_wizard
from habiwise.home import Coordinates, HomeProfile, ResolvedAddress
from habiwise.solar_installation import Provenance, Shade, load_installation
from habiwise.solar_roof import RoofSurface

TOKEN = "test-token"
PROFILE = HomeProfile(
    "NL", ZoneInfo("Europe/Amsterdam"), manual_coordinates=Coordinates(52.1, 5.2)
)


def quantity(value: float, source: str = "confirmed", **extra: str) -> dict[str, Any]:
    return {"value": value, "source": source, **extra}


def draft(
    azimuth: float = 90, name: str = "East roof", shade: str = "some"
) -> dict[str, Any]:
    return {
        "inverters": [{"id": "inverter-1", "ac_rating_w": quantity(3680)}],
        "arrays": [
            {
                "id": "array-1",
                "name": name,
                "inverter": "inverter-1",
                "mounting": "close_mount",
                "capacity_wp": quantity(3000, basis="8 x 375 Wp"),
                "azimuth_deg": quantity(azimuth, "derived"),
                "tilt_deg": quantity(35, "estimated", basis="not measured"),
                "shade": shade,
            }
        ],
    }


@pytest.fixture
def app(tmp_path: Path) -> solar_wizard.WizardApp:
    roof = RoofSurface(
        "r", ((52.0, 5.1), (52.0, 5.3), (52.2, 5.3), (52.2, 5.1)), 123, 40
    )
    return solar_wizard.WizardApp(
        PROFILE,
        tmp_path / "solar.local.toml",
        TOKEN,
        aerial=lambda lat, lon, span: b"\xff\xd8\xff",
        roofs=lambda lat, lon: (roof,),
        parcel=lambda lat, lon: ((52.0, 5.1), (52.0, 5.3), (52.2, 5.3)),
    )


def call(
    app: solar_wizard.WizardApp,
    path: str,
    body: object = None,
    token: str = TOKEN,
) -> tuple[int, Any]:
    status, kind, content = app.handle(
        "GET" if body is None else "POST",
        path,
        {solar_wizard.TOKEN_HEADER: token},
        b"" if body is None else json.dumps(body).encode(),
    )
    return status, json.loads(content) if kind == "application/json" else content


@pytest.mark.parametrize("token", ["", "wrong", "tést"])
@pytest.mark.parametrize("path", ["/api/context", "/api/roofs?lat=52.1&lon=5.2"])
def test_data_needs_the_token(
    app: solar_wizard.WizardApp, path: str, token: str
) -> None:
    assert call(app, path, token=token)[0] == 403


def test_pages_hold_no_private_data_and_other_paths_do_not_exist(
    app: solar_wizard.WizardApp,
) -> None:
    for path in (
        "/",
        "/wizard.js",
        "/strings.js",
        "/panels.js",
        "/wizard.css",
        "/tokens.css",
        "/controls.css",
        "/controls.js",
    ):
        status, _, body = app.handle("GET", path, {}, b"")
        assert status == 200 and b"52.1" not in body
    assert app.handle("GET", "/../pyproject.toml", {}, b"")[0] == 404


def test_context_offers_imagery_only_in_the_netherlands(
    app: solar_wizard.WizardApp, tmp_path: Path
) -> None:
    status, context = call(app, "/api/context")
    assert (status, context["imagery"], context["draft"]) == (200, True, None)
    abroad = solar_wizard.WizardApp(
        HomeProfile("GB", ZoneInfo("Europe/London")), tmp_path / "s.local.toml", TOKEN
    )
    assert call(abroad, "/api/context")[1]["imagery"] is False
    assert call(abroad, "/api/imagery?lat=52.1&lon=5.2&span=50")[0] == 502


def test_the_map_gets_roof_faces_and_the_parcel(app: solar_wizard.WizardApp) -> None:
    status, roofs = call(app, "/api/roofs?lat=52.1&lon=5.2")
    assert (status, roofs["surfaces"][0]["azimuth_deg"]) == (200, 123)
    status, parcel = call(app, "/api/parcel?lat=52.1&lon=5.2")
    assert (status, len(parcel["outline"])) == (200, 3)


def test_saving_needs_confirmation_and_round_trips(
    app: solar_wizard.WizardApp,
) -> None:
    body = {"draft": draft(), "base": None}
    assert call(app, "/api/save", body)[0] == 400
    assert not app.solar_path.exists()
    status, result = call(app, "/api/save", body | {"confirm": True})
    assert status == 200
    saved = load_installation(app.solar_path)
    (array,) = saved.arrays
    assert saved.fingerprint == result["base"] and saved.revision == 1
    assert array.azimuth_deg.source is Provenance.DERIVED
    assert array.tilt_deg.source is Provenance.ESTIMATED
    assert array.capacity_wp.basis == "8 x 375 Wp"
    assert array.shade is Shade.SOME
    context = call(app, "/api/context")[1]
    assert context["draft"]["arrays"][0]["azimuth_deg"] == quantity(90, "derived")


def test_editing_keeps_hidden_settings_and_the_previous_file(
    app: solar_wizard.WizardApp,
) -> None:
    original = (
        "revision = 4\n[site]\nalbedo = 0.35\n"
        '[[inverters]]\nid = "inverter-1"\nac_rating_w = 3680\nefficiency = 0.97\n'
        '[[arrays]]\nid = "array-1"\ninverter = "inverter-1"\ncapacity_wp = 3000\n'
        "azimuth_deg = 90\ntilt_deg = 35\nsystem_loss_fraction = 0.1\n"
    )
    app.solar_path.write_text(original, encoding="utf-8")
    base = call(app, "/api/context")[1]["base"]
    assert (
        call(app, "/api/save", {"draft": draft(100), "base": base, "confirm": True})[0]
        == 200
    )
    saved = load_installation(app.solar_path)
    assert (saved.revision, saved.site.albedo.value) == (5, 0.35)
    assert saved.inverters[0].efficiency.value == 0.97
    assert saved.arrays[0].system_loss.value == 0.1
    previous = app.solar_path.with_name("solar.previous.local.toml")
    assert previous.read_text(encoding="utf-8") == original


def test_a_file_changed_elsewhere_is_not_overwritten(
    app: solar_wizard.WizardApp,
) -> None:
    body = {"draft": draft(), "base": None, "confirm": True}
    assert call(app, "/api/save", body)[0] == 200
    text = app.solar_path.read_text(encoding="utf-8")
    assert call(app, "/api/save", body)[0] == 409
    assert app.solar_path.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "broken",
    [
        {"azimuth_deg": quantity(360)},
        {"azimuth_deg": None},
        {"tilt_deg": 35},
        {"capacity_wp": quantity(0)},
        {"name": ""},
        {"shade": "lots"},
        {"roof_ref": "Kerkstraat 1"},
        {"inverter": "missing"},
    ],
)
def test_invalid_drafts_are_refused_and_nothing_is_written(
    app: solar_wizard.WizardApp, broken: dict[str, object]
) -> None:
    value = draft()
    value["arrays"][0] |= broken
    assert call(app, "/api/save", {"draft": value, "confirm": True})[0] == 400
    assert not app.solar_path.exists()


def test_quotes_and_accents_survive_the_file(tmp_path: Path) -> None:
    path = tmp_path / "solar.local.toml"
    name = 'Dak "zuïd" \\ \x7f\n[x]'
    solar_setup.save(path, draft(name=name), None)
    assert load_installation(path).arrays[0].name == name


@pytest.mark.parametrize("day", ["2026-06-21", "2026-12-21"])
def test_preview_shows_that_an_east_roof_peaks_before_noon(
    app: solar_wizard.WizardApp, day: str
) -> None:
    status, result = call(app, "/api/preview", {"draft": draft(), "date": day})
    preview = result["preview"]
    assert status == 200
    peak = preview["hours"][preview["total_w"].index(max(preview["total_w"]))]
    assert peak < 12
    assert preview["total_kwh"] == pytest.approx(preview["arrays"][0]["kwh"])
    assert not app.solar_path.exists()


def test_preview_without_coordinates_is_absent(tmp_path: Path) -> None:
    app = solar_wizard.WizardApp(
        HomeProfile("NL", ZoneInfo("Europe/Amsterdam")),
        tmp_path / "s.local.toml",
        TOKEN,
    )
    body = {"draft": draft(), "date": "2026-06-21"}
    assert call(app, "/api/preview", body) == (200, {"preview": None})


def test_the_solar_file_must_be_ignored_by_git(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "home.local.toml"
    config.write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n',
        encoding="utf-8",
    )
    assert solar_wizard.main([str(config), "--solar", str(tmp_path / "s.toml")]) == 2
    assert "*.local.toml" in capsys.readouterr().err


def test_the_context_names_the_resolved_address(tmp_path: Path) -> None:
    """Without an aerial photo the household confirms its home by address."""
    place = Coordinates(52.1, 5.2)
    resolved = ResolvedAddress(
        "Fictional register",
        datetime(2026, 1, 1, tzinfo=UTC),
        "Examplestreet 1, 1234AB Exampleton",
        coordinates=place,
    )
    profile = HomeProfile("NL", ZoneInfo("Europe/Amsterdam"), resolution=resolved)
    with_address = solar_wizard.WizardApp(profile, tmp_path / "s.local.toml", TOKEN)
    assert (
        call(with_address, "/api/context")[1]["address"] == resolved.canonical_address
    )

    manual = solar_wizard.WizardApp(PROFILE, tmp_path / "s.local.toml", TOKEN)
    assert call(manual, "/api/context")[1]["address"] is None


@pytest.mark.parametrize("shade", ["unknown", "none", "some"])
def test_reopening_keeps_the_shade_answer(
    app: solar_wizard.WizardApp, shade: str
) -> None:
    body = {"draft": draft(shade=shade), "base": None, "confirm": True}
    assert call(app, "/api/save", body)[0] == 200
    reopened = call(app, "/api/context")[1]["draft"]
    assert reopened["arrays"][0]["shade"] == shade


@pytest.mark.parametrize(
    "mounting",
    ["", 'mounting = { value = "close_mount", source = "derived" }\n'],
)
def test_resaving_an_untouched_mounting_keeps_its_source(
    app: solar_wizard.WizardApp, mounting: str
) -> None:
    app.solar_path.write_text(
        '[[inverters]]\nid = "inverter-1"\nac_rating_w = 3000\n'
        '[[arrays]]\nid = "array-1"\ninverter = "inverter-1"\ncapacity_wp = 3000\n'
        "azimuth_deg = 90\ntilt_deg = 35\n" + mounting,
        encoding="utf-8",
    )
    before = load_installation(app.solar_path).arrays[0].mounting_source
    base = call(app, "/api/context")[1]["base"]
    body = {"draft": draft(), "base": base, "confirm": True}
    assert call(app, "/api/save", body)[0] == 200
    assert load_installation(app.solar_path).arrays[0].mounting_source is before


def test_reopening_keeps_a_second_inverter_and_its_roof(
    app: solar_wizard.WizardApp,
) -> None:
    value = draft()
    value["inverters"].append({"id": "inverter-2", "ac_rating_w": quantity(1500)})
    value["arrays"].append(
        value["arrays"][0] | {"id": "array-2", "name": "Shed", "inverter": "inverter-2"}
    )
    assert call(app, "/api/save", {"draft": value, "confirm": True})[0] == 200
    reopened = call(app, "/api/context")[1]["draft"]
    assert [i["id"] for i in reopened["inverters"]] == ["inverter-1", "inverter-2"]
    assert [(a["name"], a["inverter"]) for a in reopened["arrays"]][1] == (
        "Shed",
        "inverter-2",
    )


def test_reopening_keeps_which_face_a_flat_roof_was(
    app: solar_wizard.WizardApp,
) -> None:
    value = draft()
    value["arrays"][0] |= {"mounting": "open_rack", "roof_ref": "0a1b2c3d"}
    assert call(app, "/api/save", {"draft": value, "confirm": True})[0] == 200
    context = call(app, "/api/context")[1]
    assert context["draft"]["arrays"][0]["roof_ref"] == "0a1b2c3d"
    body = {"draft": context["draft"], "base": context["base"], "confirm": True}
    assert call(app, "/api/save", body)[0] == 200
    assert load_installation(app.solar_path).arrays[0].roof_ref == "0a1b2c3d"


def test_a_roof_added_by_hand_has_no_face(app: solar_wizard.WizardApp) -> None:
    value = draft()
    value["arrays"][0]["roof_ref"] = None
    assert call(app, "/api/save", {"draft": value, "confirm": True})[0] == 200
    assert "roof_ref" not in app.solar_path.read_text(encoding="utf-8")
    assert call(app, "/api/context")[1]["draft"]["arrays"][0]["roof_ref"] is None
