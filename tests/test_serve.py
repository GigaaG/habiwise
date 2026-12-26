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
        lambda: [{"name": "weather", "ok": True, "message": ""}],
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
    for path in ("/data/live.local.js", "/api/status", "/js/studio.js"):
        assert call(app, "GET", path).status == 403


def test_the_code_is_only_for_the_hosts_own_screen(app: serve.ServiceApp) -> None:
    assert call(app, "POST", "/api/pair/code").status == 403
    assert call(app, "GET", "/pair").status == 403
    assert call(app, "POST", "/api/pair/code", client="127.0.0.1").status == 200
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
    assert b"Morning Studio" in call(app, "GET", "/", cookie=cookie).body
    assert call(app, "GET", "/data/live.local.js", cookie=cookie).status == 200
    status = json.loads(call(app, "GET", "/api/status", cookie=cookie).body)
    assert status["devices"] == 1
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


def test_the_host_can_forget_every_phone(app: serve.ServiceApp) -> None:
    cookie = pair(app)
    assert call(app, "POST", "/api/unpair", cookie=cookie).status == 403
    assert call(app, "POST", "/api/unpair", client="127.0.0.1").status == 200
    assert call(app, "GET", "/api/status", cookie=cookie).status == 403


@pytest.mark.parametrize("client", ["8.8.8.8", "2606:4700::1111", "not-an-address"])
def test_addresses_outside_the_private_network_are_refused(
    app: serve.ServiceApp, client: str
) -> None:
    assert call(app, "GET", "/", client=client).status == 403


def test_cross_site_posts_are_refused(app: serve.ServiceApp) -> None:
    reply = call(app, "POST", "/api/pair", {"code": "1"}, origin="http://evil.example")
    assert reply.status == 403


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


def test_pages_carry_no_inline_script_and_forms_do_not_leak() -> None:
    for name in ("index.html", "screen.html"):
        page = (serve._PROTOTYPES / "pair" / name).read_text()
        assert "<script>" not in page and "onclick" not in page
