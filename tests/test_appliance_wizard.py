"""The appliance wizard's request handling and the file it writes; no sockets."""

import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from habiwise import appliance_wizard
from habiwise.home import Coordinates, HomeProfile
from habiwise.planning_settings import load_settings

TOKEN = "test-token"
PROFILE = HomeProfile(
    "NL", ZoneInfo("Europe/Amsterdam"), manual_coordinates=Coordinates(52.1, 5.2)
)
DRAFT: dict[str, Any] = {
    "fuse_amps": 20,
    "cooking": {"start": "17:45", "end": "19:15"},
    "appliances": {"washer": {"enabled": True, "finish_by": "20:00"}},
}


@pytest.fixture
def app(tmp_path: Path) -> appliance_wizard.WizardApp:
    return appliance_wizard.WizardApp(PROFILE, tmp_path / "planning.local.toml", TOKEN)


def call(
    app: appliance_wizard.WizardApp,
    method: str,
    path: str,
    body: object = None,
    token: str = TOKEN,
) -> tuple[int, Any]:
    status, _, data = app.handle(
        method, path, {"X-Habiwise-Token": token}, json.dumps(body).encode()
    )
    return status, json.loads(data)


def test_the_page_is_served_and_the_api_needs_the_token(
    app: appliance_wizard.WizardApp,
) -> None:
    assert app.handle("GET", "/", {}, b"")[0] == 200
    assert call(app, "GET", "/api/context", token="wrong")[0] == 403


@pytest.mark.parametrize(
    "path",
    [
        "/wizard.js",
        "/wizard.css",
        "/strings.js",
        "/tokens.css",
        "/controls.css",
        "/controls.js",
    ],
)
def test_the_page_and_the_shared_controls_are_served(
    app: appliance_wizard.WizardApp, path: str
) -> None:
    status, _, body = app.handle("GET", path, {}, b"")
    page = app.handle("GET", "/", {}, b"")[2].decode()
    assert status == 200 and body
    assert path.lstrip("/") in page or path == "/tokens.css"


def test_context_offers_the_defaults_when_there_is_no_file(
    app: appliance_wizard.WizardApp,
) -> None:
    status, context = call(app, "GET", "/api/context")

    assert status == 200 and context["base"] is None
    assert not any(item["enabled"] for item in context["draft"]["appliances"].values())
    assert context["draft"]["appliances"]["washer"]["default_energy_kwh"] == 1.4


def test_saving_needs_confirmation_then_writes_what_was_chosen(
    app: appliance_wizard.WizardApp,
) -> None:
    status, _ = call(app, "POST", "/api/save", {"draft": DRAFT, "base": None})
    assert status == 400 and not app.path.exists()

    status, saved = call(
        app, "POST", "/api/save", {"draft": DRAFT, "base": None, "confirm": True}
    )
    settings = load_settings(app.path)

    assert status == 200 and saved["saved"] == "planning.local.toml"
    assert settings.fuse_amps == 20
    assert [spec.id for spec in settings.enabled()] == ["washer"]
    # The next load carries the new base, so a second save is not a conflict.
    _, context = call(app, "GET", "/api/context")
    assert context["base"] == saved["base"]
    assert context["draft"]["appliances"]["washer"]["enabled"] is True
    assert context["draft"]["appliances"]["dishwasher"]["enabled"] is False


def test_a_stale_save_is_a_conflict_and_a_bad_draft_is_refused(
    app: appliance_wizard.WizardApp,
) -> None:
    app.path.write_text("[household]\nbase_load_w = 200\n", encoding="utf-8")

    stale = {"draft": DRAFT, "base": "0" * 16, "confirm": True}
    assert call(app, "POST", "/api/save", stale)[0] == 409
    bad = {"draft": {**DRAFT, "cooking": {"start": "x", "end": "y"}}}
    assert call(app, "POST", "/api/preview", bad)[0] == 400


def test_the_preview_says_where_its_prices_and_sun_come_from(
    app: appliance_wizard.WizardApp,
) -> None:
    status, body = call(app, "POST", "/api/preview", {"draft": DRAFT})

    assert status == 200 and body["preview"]["sources"] == {
        "prices": "illustration",
        "sun": "illustration",
    }
    assert [run["id"] for run in body["preview"]["runs"]] == ["washer"]
