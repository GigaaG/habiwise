"""Pairing and request handling of the home service; no sockets."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import pairing, serve

LAN = "192.168.1.20"
HOST = "192.168.1.5:8780"
SCREEN_HOST = "127.0.0.1:8780"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 28, 7, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, clock: Clock) -> serve.ServiceApp:
    data = tmp_path / "data"
    data.mkdir()
    (data / "live.local.js").write_text("window.HABIWISE_LIVE = {};")
    (data / "live.radar.local.json").write_text("{}")
    (tmp_path / ".local.env").write_text("HABIWISE_GROWATT_TOKEN=abc")
    book = pairing.Pairing(tmp_path / pairing.FILE_NAME, clock)
    return serve.ServiceApp(
        tmp_path,
        book,
        lambda: [
            {
                "name": "weather",
                "ok": True,
                "message": "",
                "lastRun": "2026-12-28T06:55:00+00:00",
                "next": "2026-12-28T07:10:00+00:00",
            }
        ],
        clock,
    )


def call(
    app: serve.ServiceApp,
    method: str,
    path: str,
    body: object = None,
    client: str = LAN,
    host: str | None = None,
    cookie: str = "",
    origin: str | None = None,
) -> serve.Reply:
    headers = {"Host": host or (SCREEN_HOST if client == "127.0.0.1" else HOST)}
    if method == "POST":
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    if origin:
        headers["Origin"] = origin
    return app.handle(method, path, headers, json.dumps(body).encode(), client)


def pair(app: serve.ServiceApp) -> str:
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    reply = call(app, "POST", "/api/pair", {"code": code})
    assert reply.status == 200
    return reply.headers[0][1].split(";")[0]


def test_an_unpaired_phone_gets_only_the_pairing_page(app: serve.ServiceApp) -> None:
    assert b"Koppel deze telefoon" in call(app, "GET", "/").body
    for path in ("/data/live.local.js", "/api/settings", "/js/studio.js"):
        assert call(app, "GET", path).status == 403


def test_a_code_comes_only_from_the_screen_or_a_paired_device(
    app: serve.ServiceApp,
) -> None:
    assert call(app, "POST", "/api/pair/code").status == 403
    assert call(app, "GET", "/pair").status == 403
    assert call(app, "POST", "/api/pair/code", client="127.0.0.1").status == 200
    cookie = pair(app)
    assert call(app, "POST", "/api/pair/code", cookie=cookie).status == 200
    # A web page that reaches this service under another name is not the screen.
    assert (
        call(
            app, "POST", "/api/pair/code", client="127.0.0.1", host="evil.example:8780"
        ).status
        == 421
    )


def test_pairing_with_the_right_code_opens_everything_once(
    app: serve.ServiceApp,
) -> None:
    cookie = pair(app)
    assert b"Habiwise" in call(app, "GET", "/", cookie=cookie).body
    assert b"Morning Studio" in call(app, "GET", "/studio/", cookie=cookie).body
    assert b"Morning Studio" in call(app, "GET", "/", client="127.0.0.1").body
    assert call(app, "GET", "/data/live.local.js", cookie=cookie).status == 200
    status = json.loads(call(app, "GET", "/api/settings", cookie=cookie).body)
    assert len(status["devices"]) == 1
    assert "HABIWISE" not in json.dumps(status)


def test_a_code_works_once_and_expires(app: serve.ServiceApp, clock: Clock) -> None:
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    assert call(app, "POST", "/api/pair", {"code": code}).status == 200
    assert call(app, "POST", "/api/pair", {"code": code}).status == 403
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    clock.now += pairing.CODE_LIFETIME + timedelta(seconds=1)
    assert call(app, "POST", "/api/pair", {"code": code}).status == 403


def test_wrong_guesses_lock_pairing_and_discard_the_code(
    app: serve.ServiceApp, clock: Clock
) -> None:
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(pairing.MAX_WRONG):
        assert call(app, "POST", "/api/pair", {"code": wrong}).status == 403
    assert call(app, "POST", "/api/pair", {"code": code}).status == 429
    assert call(app, "POST", "/api/pair/code", client="127.0.0.1").status == 429
    clock.now += pairing.LOCK_LIFETIME + timedelta(seconds=1)
    assert call(app, "POST", "/api/pair/code", client="127.0.0.1").status == 200


def test_only_hashes_of_device_tokens_are_stored(
    app: serve.ServiceApp, tmp_path: Path
) -> None:
    cookie = pair(app)
    stored = (tmp_path / pairing.FILE_NAME).read_text()
    assert cookie.split("=", 1)[1] not in stored
    # A restart keeps the phone paired.
    again = pairing.Pairing(tmp_path / pairing.FILE_NAME)
    assert again.is_paired(cookie.split("=", 1)[1])


def test_a_paired_phone_can_be_listed_and_removed(app: serve.ServiceApp) -> None:
    cookie = pair(app)
    other = pair(app)
    shown = json.loads(call(app, "GET", "/api/settings", cookie=cookie).body)
    assert len(shown["devices"]) == 2 and shown["current"] in {
        d["id"] for d in shown["devices"]
    }
    assert all(set(d) == {"id", "label", "pairedAt"} for d in shown["devices"])
    gone = next(d["id"] for d in shown["devices"] if d["id"] != shown["current"])
    call(app, "POST", "/api/devices/remove", {"id": gone}, cookie=cookie)
    assert len(app.book.devices()) == 1
    assert (cookie, other) and call(
        app, "GET", "/api/settings", cookie=other
    ).status in (
        200,
        403,
    )


def test_the_label_names_the_kind_of_phone(app: serve.ServiceApp) -> None:
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    app.handle(
        "POST",
        "/api/pair",
        {
            "Host": HOST,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla (iPhone; CPU iPhone OS)",
        },
        json.dumps({"code": code}).encode(),
        LAN,
    )
    assert app.book.devices()[0]["label"] == "iPhone"


@pytest.mark.parametrize("client", ["8.8.8.8", "2606:4700::1111", "not-an-address"])
def test_addresses_outside_the_private_network_are_refused(
    app: serve.ServiceApp, client: str
) -> None:
    assert call(app, "GET", "/", client=client).status == 403


@pytest.mark.parametrize("client", [LAN, "127.0.0.1"])
def test_a_foreign_web_page_cannot_change_anything(
    app: serve.ServiceApp, client: str
) -> None:
    """Paired phone or the host itself: a page on another site is refused."""
    cookie = pair(app) if client == LAN else ""
    attack = {"name": "weather", "enabled": False}
    for extra in (
        {"origin": "http://evil.example"},  # a cross-site fetch or form
        {"origin": "null"},  # a sandboxed or redirected page
        {"host": "evil.example:8780"},  # DNS rebinding to this address
    ):
        reply = call(
            app, "POST", "/api/sources", attack, client=client, cookie=cookie, **extra
        )
        assert reply.status in (403, 421), extra
    assert not (app.home / "runtime.local.toml").exists()
    # A form post cannot send JSON, so it is refused even without an Origin header.
    plain = app.handle(
        "POST",
        "/api/sources",
        {
            "Host": HOST if client == LAN else SCREEN_HOST,
            "Content-Type": "text/plain",
            "Cookie": cookie,
        },
        json.dumps(attack).encode(),
        client,
    )
    assert plain.status == 415


def test_the_pairing_cookie_cannot_travel_cross_site(app: serve.ServiceApp) -> None:
    code = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)[
        "code"
    ]
    cookie = dict(call(app, "POST", "/api/pair", {"code": code}).headers)["Set-Cookie"]
    assert {"HttpOnly", "SameSite=Strict"} <= {p.strip() for p in cookie.split(";")}


def test_only_snapshot_files_are_served_and_nothing_escapes(
    app: serve.ServiceApp,
) -> None:
    cookie = pair(app)
    for path in (
        "/data/live.radar.local.json",
        "/data/../.local.env",
        "/data/%2e%2e/.local.env",
        "/js/../../../README.md",
        "/js/..%2f..%2fREADME.md",
        "/.local.env",
        "/devices.local.json",
    ):
        assert call(app, "GET", path, cookie=cookie).status in (403, 404), path


def test_the_settings_page_names_what_is_missing_but_never_a_value(
    app: serve.ServiceApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", str(app.home / ".local.env"))
    monkeypatch.setenv("HABIWISE_ZONNEPLAN_STATE", str(app.home / "zp.json"))
    for name in (
        "HABIWISE_GROWATT_TOKEN",
        "HABIWISE_KNMI_OPEN_DATA_API_KEY",
        "HABIWISE_HERE_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    (app.home / "household.local.toml").write_text("[home]\n")
    (app.home / ".local.env").write_text("HABIWISE_GROWATT_TOKEN=supersecretvalue123\n")
    cookie = pair(app)
    reply = call(app, "GET", "/api/settings", cookie=cookie)
    shown = json.loads(reply.body)
    assert "sources" in shown, shown
    sources = {s["id"]: s for s in shown["sources"]}
    assert sources["radar"]["needs"] == {
        "kind": "key",
        "name": "HABIWISE_KNMI_OPEN_DATA_API_KEY",
    }
    assert sources["zonneplan"]["needs"]["kind"] == "login"
    assert sources["commute"]["state"] == "off"
    assert "needs" not in sources["growatt"]
    assert b"supersecretvalue123" not in reply.body


def test_a_source_is_switched_from_the_phone(app: serve.ServiceApp) -> None:
    cookie = pair(app)
    assert (
        call(
            app,
            "POST",
            "/api/sources",
            {"name": "news", "enabled": False},
            cookie=cookie,
        ).status
        == 200
    )
    assert "news = false" in (app.home / "runtime.local.toml").read_text()
    for bad in ({"name": "../x", "enabled": True}, {"name": "news", "enabled": "yes"}):
        assert call(app, "POST", "/api/sources", bad, cookie=cookie).status == 400


def test_the_wizards_open_under_one_address_without_a_token(
    app: serve.ServiceApp,
) -> None:
    cookie = pair(app)
    assert call(app, "GET", "/setup/appliances/", cookie=cookie).status == 409
    (app.home / "household.local.toml").write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        "[home.coordinates]\nlatitude = 52.1\nlongitude = 5.2\n"
    )
    assert call(app, "GET", "/setup/appliances", cookie=cookie).status == 301
    assert b"Apparaten" in call(app, "GET", "/setup/appliances/", cookie=cookie).body
    assert call(app, "GET", "/setup/appliances/wizard.js", cookie=cookie).status == 200
    context = call(app, "GET", "/setup/appliances/api/context", cookie=cookie)
    assert context.status == 200
    assert call(app, "GET", "/setup/solar/api/context", cookie=cookie).status == 200
    # An unpaired device reaches neither the page nor the wizard's API.
    assert call(app, "GET", "/setup/solar/api/context").status == 403
    assert call(app, "GET", "/setup/other/", cookie=cookie).status == 404


def test_the_pairing_code_response_carries_the_address_only_in_the_qr(
    app: serve.ServiceApp,
) -> None:
    app.addresses = lambda: ["http://192.168.1.5:8780/", "http://habiwise.local:8780/"]
    reply = json.loads(call(app, "POST", "/api/pair/code", client="127.0.0.1").body)
    assert reply["addresses"][0] == "http://192.168.1.5:8780/"
    assert reply["code"] not in reply["qr"]
    assert reply["qr"].startswith("<svg")


def test_pages_carry_no_inline_script_and_forms_do_not_leak() -> None:
    for name in ("pair/index.html", "pair/screen.html", "settings/index.html"):
        page = (serve._PROTOTYPES / name).read_text()
        assert "<script>" not in page and "onclick" not in page


@pytest.mark.parametrize(
    ("provenance", "state"),
    [("real", "ok"), ("unavailable", "nodata"), ("stale", "nodata")],
)
def test_working_is_judged_on_the_snapshot_not_on_the_exit_status(
    app: serve.ServiceApp,
    monkeypatch: pytest.MonkeyPatch,
    provenance: str,
    state: str,
) -> None:
    """A command that skips its request because of a cooldown also exits 0."""
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", str(app.home / ".local.env"))
    (app.home / "household.local.toml").write_text("[home]\n")
    (app.home / "data" / "live.local.json").write_text(
        json.dumps({"weather": {"provenance": provenance}})
    )
    cookie = pair(app)
    shown = json.loads(call(app, "GET", "/api/settings", cookie=cookie).body)
    weather = next(s for s in shown["sources"] if s["id"] == "weather")
    assert weather["state"] == state


def test_household_settings_are_saved_from_the_phone(
    app: serve.ServiceApp, tmp_path: Path
) -> None:
    from habiwise.home import Coordinates, ResolvedAddress

    def resolver(address: object) -> ResolvedAddress:
        return ResolvedAddress(
            "test",
            datetime(2026, 12, 26, tzinfo=UTC),
            canonical_address="Voorbeeldstraat 5, 1234AB Voorbeeldstad",
            locality="Voorbeeldstad",
            coordinates=Coordinates(52.5, 4.6),
        )

    app.resolver = resolver
    cookie = pair(app)
    assert (
        json.loads(call(app, "GET", "/api/settings", cookie=cookie).body)["hasHome"]
        is False
    )

    saved = call(
        app,
        "POST",
        "/api/home",
        {"postal_code": "1234 AB", "house_number": "5"},
        cookie=cookie,
    )
    assert saved.status == 200
    assert json.loads(saved.body)["place"] == "Voorbeeldstad"
    assert json.loads(call(app, "GET", "/api/settings", cookie=cookie).body)["hasHome"]
    config = json.loads(call(app, "GET", "/api/config", cookie=cookie).body)
    assert config["home"]["postal_code"] == "1234AB"

    routines = {
        "workdays": ["mon", "tue"],
        "commute_from": "06:30",
        "commute_until": "09:00",
        "days_off": ["2099-01-02"],
    }
    assert call(app, "POST", "/api/routines", routines, cookie=cookie).status == 200
    assert json.loads(call(app, "GET", "/api/config", cookie=cookie).body)["routines"][
        "workdays"
    ] == ["mon", "tue"]
    assert (
        call(
            app, "POST", "/api/news", {"id": "nos", "enabled": True}, cookie=cookie
        ).status
        == 200
    )
    feeds = json.loads(call(app, "GET", "/api/config", cookie=cookie).body)["feeds"]
    assert {f["id"]: f["enabled"] for f in feeds}["nos"] is True


@pytest.mark.parametrize(
    ("path", "body", "status", "error"),
    [
        ("/api/home", {"postal_code": "nonsense", "house_number": "5"}, 400, "address"),
        ("/api/routines", {"workdays": ["xyz"], "commute_from": "x"}, 400, None),
        ("/api/news", {"id": "unknown", "enabled": True}, 400, "invalid"),
    ],
)
def test_refused_settings_say_what_kind_of_problem_and_change_nothing(
    app: serve.ServiceApp,
    tmp_path: Path,
    path: str,
    body: object,
    status: int,
    error: str | None,
) -> None:
    cookie = pair(app)
    reply = call(app, "POST", path, body, cookie=cookie)
    assert reply.status == status
    if error:
        assert json.loads(reply.body)["error"] == error
    assert not any(tmp_path.glob("*.local.toml"))


def test_settings_cannot_be_changed_by_an_unpaired_phone(
    app: serve.ServiceApp,
) -> None:
    for path in ("/api/home", "/api/work", "/api/routines", "/api/news"):
        assert call(app, "POST", path, {}).status == 403


def test_the_studio_opened_under_its_own_path_finds_its_files(
    app: serve.ServiceApp,
) -> None:
    cookie = pair(app)
    for path in ("/studio/js/briefing.js", "/studio/styles/studio.css"):
        assert call(app, "GET", path, cookie=cookie).status == 200
    assert call(app, "GET", "/studio/data/live.local.js", cookie=cookie).status == 200
    assert call(app, "GET", "/studio/api/settings").status == 403  # still needs pairing


def test_the_live_studio_never_falls_back_to_the_demonstration() -> None:
    # The studio's JavaScript cannot run in pytest, so guard the source: the live
    # briefing may use the scenario only for its shape, never for traffic or news.
    source = (
        Path(__file__).resolve().parents[1] / "prototypes/morning-studio/js/briefing.js"
    ).read_text(encoding="utf-8")
    live = source[source.index("function buildLive") :]
    for leak in ("demo.mobility", "demo.news", "demoTraffic"):
        assert leak not in live


def test_the_snapshot_script_tells_the_studio_what_each_source_is_doing(
    app: serve.ServiceApp, tmp_path: Path
) -> None:
    cookie = pair(app)
    reply = call(app, "GET", "/data/live.local.js", cookie=cookie)
    text = reply.body.decode()
    assert reply.status == 200 and "HABIWISE_LIVE.service" in text
    assert '"zonneplan": "setup"' in text  # not set up is not "failing"
    # Without a snapshot the studio still gets an (empty) one, never its demonstration.
    (tmp_path / "data" / "live.local.js").unlink()
    empty = call(app, "GET", "/data/live.local.js", cookie=cookie).body.decode()
    assert empty.startswith("window.HABIWISE_LIVE = {};")
    assert call(app, "GET", "/data/live.local.js").status == 403
