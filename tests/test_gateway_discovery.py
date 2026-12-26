"""Read-only gateway discovery, against imitated answers. Nothing here touches a network."""

import http.client
import json
from collections.abc import Mapping
from typing import Any

import pytest

from habiwise import gateway_discovery as discovery
from habiwise import liberty_gateway as gw
from habiwise.liberty_gateway import (
    ForbiddenPath,
    Gateway,
    Reply,
    Unreachable,
)

PASSWORD = "Sticker-Pass-123"
TOKEN = "tok-abcdef-0123456789"
PRIVATE = (  # values that must never reach the output
    "AA:BB:CC:DD:EE:FF",
    "SN1234567890",
    "MijnWifiNaam",
    "Woonkamer-TV",
    "192.168.178.23",
    "2001:db8::1",
    PASSWORD,
    TOKEN,
)


def good_routes() -> dict[tuple[str, str], Reply]:
    host = {
        "macAddress": PRIVATE[0],
        "config": {
            "hostname": PRIVATE[3],
            "deviceName": PRIVATE[3],
            "interface": "wifi",
            "connected": True,
            "ipv4": {"address": PRIVATE[4]},
            "ipv6": {"address": PRIVATE[5]},
            "wifi": {"band": "5g", "ssid": PRIVATE[2], "rssi": -50},
        },
    }
    down = [
        {
            "channelId": 1,
            "channelType": "sc_qam",
            "frequency": 1000,
            "power": 3.5,
            "snr": 38.1,
            "modulation": "256qam",
            "correctedErrors": 10,
            "uncorrectedErrors": 1,
            "lockStatus": True,
        },
        {
            "channelId": 2,
            "channelType": "ofdm",
            "frequency": 2000,
            "power": 5.0,
            "snr": 41.0,
            "modulation": "4096qam",
            "correctedErrors": 5,
            "uncorrectedErrors": 0,
            "lockStatus": True,
        },
    ]
    routes: dict[tuple[str, str], Reply] = {
        ("GET", "/system/localization"): Reply(
            200,
            {
                "localization": {
                    "skin": "ziggo",
                    "productName": "SmartWifi",
                    "modelName": "F3896LG-ZG",
                }
            },
        ),
        ("GET", "/user/login"): Reply(
            200, {"loginDetails": {"numberOfContiguousFailures": 0, "lockoutTime": 0}}
        ),
        ("POST", "/user/login"): Reply(201, {"created": {"token": TOKEN, "userId": 3}}),
        ("DELETE", f"/user/3/token/{TOKEN}"): Reply(204, None),
        ("GET", "/system/info"): Reply(
            200,
            {
                "info": {
                    "modelName": "F3896LG-ZG",
                    "softwareVersion": "LG-RDK_12.13.16",
                    "hardwareVersion": "1.0",
                    "serialNumber": PRIVATE[1],
                }
            },
        ),
        ("GET", "/cablemodem/state"): Reply(
            200,
            {
                "cablemodem": {
                    "status": "operational",
                    "docsisVersion": "3.1",
                    "upTime": 86400,
                    "macAddress": PRIVATE[0],
                    "serialNumber": PRIVATE[1],
                }
            },
        ),
        ("GET", "/cablemodem/downstream"): Reply(
            200, {"downstream": {"channels": down}}
        ),
        ("GET", "/cablemodem/upstream"): Reply(
            200,
            {
                "upstream": {
                    "channels": [
                        {
                            "channelId": 1,
                            "power": 40.0,
                            "modulation": "64qam",
                            "t3Timeout": 2,
                            "t4Timeout": 0,
                        }
                    ]
                }
            },
        ),
        ("GET", "/cablemodem/registration"): Reply(
            200,
            {"registration": {"registrationComplete": True, "downstreamLocked": True}},
        ),
        ("GET", "/cablemodem/eventlog"): Reply(
            200,
            {
                "eventlog": [
                    {"time": "x", "priority": 6, "message": f"CM-MAC={PRIVATE[0]}"}
                ]
            },
        ),
        ("GET", "/network/hosts?connectedOnly=true"): Reply(
            200, {"hosts": {"hosts": [host, host]}}
        ),
        ("GET", "/network/upnp"): Reply(200, {"upnp": {"enable": True}}),
        ("GET", "/network/ipv4/dmz"): Reply(200, {"dmz": {"enable": False}}),
        ("GET", "/network/portforwarding"): Reply(
            200, {"portforwarding": {"rules": []}}
        ),
        ("GET", "/network/ipv4/firewall"): Reply(200, {"firewall": {"enable": True}}),
        ("GET", "/system/modemmode"): Reply(200, {"modemmode": {"mode": "router"}}),
        ("GET", "/system/softwareupdate"): Reply(
            200, {"softwareupdate": {"available": False}}
        ),
    }
    return routes


class Fake:
    def __init__(self, routes: Mapping[tuple[str, str], Reply] | None = None) -> None:
        self.routes = dict(routes if routes is not None else good_routes())
        self.log: list[tuple[str, str]] = []
        self.fail_on: set[str] = set()

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Mapping[str, object] | None = None,
        timeout: float = 10.0,
    ) -> Reply:
        self.log.append((method, path))
        if path in self.fail_on:
            raise Unreachable("boom")
        return self.routes.get((method, path), Reply(404, None))

    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.log if m != "GET"]


def run_two(fake: Fake) -> dict[str, Any]:
    return discovery.step_two(Gateway(fake), PASSWORD, pause=0)


def test_step_one_needs_no_password_and_only_reads() -> None:
    fake = Fake(
        {
            ("GET", "/system/localization"): good_routes()[
                ("GET", "/system/localization")
            ],
            ("GET", "/user/login"): good_routes()[("GET", "/user/login")],
        }
    )
    one = discovery.step_one(Gateway(fake))
    assert one["model"]["modelName"] == "F3896LG-ZG"
    assert one["lockout"] == {"failedAttempts": 0, "lockedForSeconds": 0}
    assert one["statusWithoutPassword"] == {
        "/cablemodem/state": 404,
        "/cablemodem/downstream": 404,
        "/system/info": 404,
    }
    assert fake.writes() == []


def test_unreachable_gateway_is_reported_not_crashed() -> None:
    fake = Fake()
    fake.fail_on = {"/system/localization"}
    assert discovery.step_one(Gateway(fake)) == {"reachable": False}


def test_step_two_reads_the_fixed_list_once_and_logs_out() -> None:
    fake = Fake()
    result = run_two(fake)
    assert result["loggedOut"] is True
    assert fake.writes() == [
        ("POST", "/user/login"),
        ("DELETE", f"/user/3/token/{TOKEN}"),
    ]
    reads = {p for m, p in fake.log if m == "GET"} - {"/user/login"}
    assert reads == set(gw.READ_PATHS)
    assert fake.log[-1][0] == "DELETE"
    down = result["readings"]["/cablemodem/downstream"]
    assert down["channels"] == 2 and down["snrDbRange"] == [38.1, 41.0]
    assert down["correctedErrors"] == 15 and down["modulations"] == {
        "256qam": 1,
        "4096qam": 1,
    }
    assert result["readings"]["/network/hosts?connectedOnly=true"] == {
        "shape": result["readings"]["/network/hosts?connectedOnly=true"]["shape"],
        "devices": 2,
        "connected": 2,
        "byInterface": {"wifi": 2},
    }
    assert result["readings"]["/network/upnp"]["enabled"] is True
    assert result["readings"]["/system/info"]["softwareVersion"] == "LG-RDK_12.13.16"


def test_the_report_holds_nothing_private() -> None:
    fake = Fake()
    one = discovery.step_one(Gateway(fake))
    text = discovery.report("h", one, run_two(fake))
    for secret in PRIVATE:
        assert secret not in text, secret
    # Listed key names appear (structure), values never do.
    assert (
        "serialNumber" not in text
    )  # not a listed field name: shown as a hidden field
    assert discovery.HIDDEN_KEY in text
    assert '"liveConfirmed": false' in text


def test_a_refused_login_is_never_retried_and_nothing_else_is_sent() -> None:
    routes = good_routes()
    routes[("POST", "/user/login")] = Reply(401, {"error": {"errorCode": 1}})
    fake = Fake(routes)
    assert run_two(fake) == {"stopped": "refused"}
    assert fake.writes() == [("POST", "/user/login")]
    assert [m for m, p in fake.log if p not in ("/user/login",)] == []


@pytest.mark.parametrize(
    "reply", [Reply(503, None), Reply(401, {"error": {"errorCode": 65545}})]
)
def test_a_busy_gateway_stops_the_run(reply: Reply) -> None:
    routes = good_routes()
    routes[("POST", "/user/login")] = reply
    fake = Fake(routes)
    assert run_two(fake) == {"stopped": "busy"}
    assert len(fake.writes()) == 1


@pytest.mark.parametrize(
    "details",
    [
        {"numberOfContiguousFailures": 0, "lockoutTime": 30},
        {"numberOfContiguousFailures": 2, "lockoutTime": 0},
    ],
)
def test_no_login_is_tried_while_locked_or_close_to_it(details: dict[str, int]) -> None:
    routes = good_routes()
    routes[("GET", "/user/login")] = Reply(200, {"loginDetails": details})
    fake = Fake(routes)
    assert run_two(fake)["stopped"] == "locked"
    assert fake.writes() == []


def test_a_failing_read_still_ends_the_session() -> None:
    fake = Fake()
    fake.fail_on = {"/cablemodem/upstream"}
    result = run_two(fake)
    assert result["readings"]["/cablemodem/upstream"] == {"error": "Unreachable"}
    assert result["loggedOut"] is True
    assert fake.log[-1][0] == "DELETE"


def test_a_failed_logout_is_reported() -> None:
    routes = good_routes()
    routes[("DELETE", f"/user/3/token/{TOKEN}")] = Reply(500, None)
    assert run_two(Fake(routes))["loggedOut"] is False


def test_a_session_cannot_ask_for_anything_outside_the_list() -> None:
    fake = Fake()
    session = Gateway(fake).login(PASSWORD)
    for path in (
        "/system/reboot",
        "/network/upnp?x=1",
        "/network/ledlight",
        "/network/ipv4/info",
        "/system/gateway/provisioning",
        "/wifi/smartmode",
        "/user/3/token/x",
    ):
        with pytest.raises(ForbiddenPath):
            session.get(path)
    with pytest.raises(ForbiddenPath):
        Gateway(fake).probe("/system/reboot")
    assert fake.writes() == [("POST", "/user/login")]
    assert session.logout() is True and session.logout() is True
    assert [m for m, _ in fake.log].count("DELETE") == 1


def test_the_transport_interface_offers_no_way_to_change_the_gateway() -> None:
    public = {n for n in dir(Gateway) + dir(gw.Session) if not n.startswith("_")}
    assert public == {"probe", "localization", "lockout", "login", "get", "logout"}
    assert not any(
        "reboot" in p or "led" in p or "upnp" in p and p != "/network/upnp"
        for p in gw.READ_PATHS
    )


@pytest.mark.parametrize(
    "host", ["8.8.8.8", "example.com", "127.0.0.1", "::1", "0.0.0.0"]
)
def test_only_private_addresses_are_accepted(host: str) -> None:
    with pytest.raises(ValueError):
        gw.check_host(host)
    assert gw.check_host("192.168.178.1") == "192.168.178.1"
    assert gw.check_host("10.0.0.1") == "10.0.0.1"


def test_summaries_survive_unexpected_shapes() -> None:
    samples: list[object] = [
        None,
        [],
        "text",
        {"x": [1, {"a": 2}]},
        {"downstream": []},
        {"info": 5},
    ]
    for path in sorted(gw.READ_PATHS):
        for data in samples:
            out = discovery.summarise(path, data)
            assert "shape" in out
    assert (
        discovery.summarise(
            "/system/info", {"info": {"modelName": "bad\nname<script>"}}
        )["modelName"]
        is None
    )


def test_shape_hides_values_and_unknown_names() -> None:
    assert discovery.shape(
        {
            "status": "secret",
            "channels": [1, 2],
            "config": {"connected": True},
            "zzz": 1,
        }
    ) == {
        "status": "text",
        "channels": ["list", 2, "number"],
        "config": {"connected": "bool"},
        f"{discovery.HIDDEN_KEY} 1": "number",
    }


# -- the command ----------------------------------------------------------------


def test_login_flag_needs_the_password_and_confirmation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", str(tmp_path / ".local.env"))
    monkeypatch.delenv(discovery.PASSWORD_ENV, raising=False)
    fake = Fake()
    assert discovery.main(["--login"], transport=fake) == 2
    assert fake.log == []
    monkeypatch.setenv(discovery.PASSWORD_ENV, PASSWORD)
    assert (
        discovery.main(["--login"], transport=fake) == 2
    )  # stdin is not a terminal: no confirmation
    assert fake.log == [] and "Nothing was sent" in capsys.readouterr().err


def test_step_one_command_prints_and_never_logs_in(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv(discovery.PASSWORD_ENV, PASSWORD)
    fake = Fake()
    assert discovery.main([], transport=fake) == 0
    assert fake.writes() == []
    printed = json.loads(capsys.readouterr().out)
    assert printed["liveConfirmed"] is False and "step2" not in printed


def test_full_run_with_yes_and_output_file(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv(discovery.PASSWORD_ENV, PASSWORD)
    out = tmp_path / "result.json"
    assert (
        discovery.main(["--login", "--yes", "--output", str(out)], transport=Fake())
        == 0
    )
    assert json.loads(out.read_text())["step2"]["loggedOut"] is True
    assert PASSWORD not in capsys.readouterr().out + out.read_text()


def test_an_unreachable_modem_gives_status_3(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()
    fake.fail_on = {"/system/localization"}
    assert discovery.main([], transport=fake) == 3


def test_a_public_address_is_refused_before_anything_is_sent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert discovery.main(["--host", "8.8.8.8"]) == 2


def test_the_real_transport_turns_network_errors_into_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def request(self, *args: object, **kwargs: object) -> None:
            raise ConnectionRefusedError

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Broken)
    with pytest.raises(Unreachable):
        gw.HttpsTransport("192.168.178.1").request("GET", "/system/localization")


# -- field names can be identifiers of the household ------------------------------

KEYED = {
    "AA:BB:CC:DD:EE:FF": {"x": 1},
    "192.168.178.23": [1],
    "MijnWifiNaam": {"ssid": "MijnWifiNaam"},
    "Woonkamer-TV": "tv",
    "woonkamer": True,
    "2001:db8::1": None,
}


def keyed_routes() -> dict[tuple[str, str], Reply]:
    routes = good_routes()
    routes[("GET", "/network/portforwarding")] = Reply(
        200, {"portforwarding": KEYED, **KEYED}
    )
    routes[("GET", "/network/ipv4/firewall")] = Reply(
        200, {"firewall": {"rules": [], **KEYED}}
    )
    routes[("GET", "/cablemodem/state")] = Reply(
        200, {"cablemodem": {"status": "ok", **KEYED}}
    )
    routes[("GET", "/network/hosts?connectedOnly=true")] = Reply(
        200,
        {
            "hosts": {
                "hosts": [
                    {"macAddress": "x", "config": {"interface": "wifi", **KEYED}}
                ],
                **KEYED,
            }
        },
    )
    return routes


def test_unknown_field_names_are_hidden_but_their_types_stay() -> None:
    structure: Any = discovery.shape({"cablemodem": {"status": "x", **KEYED}})
    assert structure["cablemodem"]["status"] == "text"
    hidden = [k for k in structure["cablemodem"] if k.startswith(discovery.HIDDEN_KEY)]
    assert len(hidden) == len(KEYED)


def test_no_identifier_used_as_a_field_name_reaches_any_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(keyed_routes())
    one = discovery.step_one(Gateway(fake))
    text = discovery.report("h", one, run_two(fake))
    monkeypatch.setenv(discovery.PASSWORD_ENV, PASSWORD)
    out = tmp_path / "r.json"
    assert (
        discovery.main(
            ["--login", "--yes", "--output", str(out)], transport=Fake(keyed_routes())
        )
        == 0
    )
    files = text + out.read_text() + capsys.readouterr().out
    for identifier in KEYED:
        assert identifier not in files, identifier


def test_error_paths_do_not_print_identifiers() -> None:
    class Leaky(Fake):
        def request(self, method: str, path: str, **kwargs: Any) -> Reply:
            if path == "/cablemodem/upstream":
                raise Unreachable("AA:BB:CC:DD:EE:FF 192.168.178.23 MijnWifiNaam")
            return super().request(method, path, **kwargs)

    result = json.dumps(run_two(Leaky()))
    for identifier in ("AA:BB", "192.168.178.23", "MijnWifiNaam"):
        assert identifier not in result
    assert "Unreachable" in result
