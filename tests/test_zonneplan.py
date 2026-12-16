"""The Zonneplan snapshot: fair-use policy, cache-only display and the CLI."""

import json
import stat
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _zonneplan_support import (
    ACCESS,
    AUTH_CODE,
    AUTH_SESSION,
    ELECTRICITY_ID,
    EMAIL,
    GAS_ID,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    OTP,
    REFRESH,
    STREET,
    FakeOpener,
    Reply,
    account,
    data,
    electricity,
    electricity_prices,
    gas,
    gas_prices,
    login_routes,
    summary,
    tokens_reply,
)

from habiwise import local_credentials, zonneplan, zonneplan_api, zonneplan_cache
from habiwise.zonneplan_api import ACCESS_TOKEN_ENV, EXPIRES_AT_ENV, REFRESH_TOKEN_ENV
from habiwise.zonneplan_cache import Section, is_due

ACCOUNTS = ("GET", "/user-accounts/me")
SUMMARY = f"/connections/{ELECTRICITY_ID}/summary"
P1_ELECTRICITY = f"/connections/{ELECTRICITY_ID}/electricity-delivered"
P1_GAS = f"/connections/{ELECTRICITY_ID}/gas"
ELECTRICITY_PRICES = f"/api/connections/{ELECTRICITY_ID}/consumer-prices/charts/electricity-quarter-hourly"
GAS_PRICES = f"/api/connections/{GAS_ID}/consumer-prices/charts/gas-daily"
SECRETS = (
    ACCESS,
    REFRESH,
    NEW_ACCESS,
    NEW_REFRESH,
    AUTH_SESSION,
    AUTH_CODE,
    OTP,
    EMAIL,
)


def provider() -> FakeOpener:
    return (
        FakeOpener()
        .on(*ACCOUNTS, data(account()))
        .on("GET", SUMMARY, data(summary()))
        .on("GET", P1_ELECTRICITY, data(electricity()))
        .on("GET", P1_GAS, data(gas()))
        .on("GET", ELECTRICITY_PRICES, data(electricity_prices()))
        .on("GET", GAS_PRICES, data(gas_prices()))
        .on("POST", "/oauth/token", tokens_reply())
    )


class Home:
    """A private credential file and cache in a temporary directory."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        self.credentials = tmp_path / "c.env"
        self.cache = tmp_path / "zonneplan.local.json"
        self._capsys = capsys
        monkeypatch.setenv(
            local_credentials.CREDENTIALS_FILE_ENV, str(self.credentials)
        )
        monkeypatch.setenv(zonneplan_cache.STATE_FILE_ENV, str(self.cache))
        monkeypatch.setattr(zonneplan, "_prompt_email", lambda: EMAIL)
        monkeypatch.setattr(zonneplan, "_prompt_otp", lambda: OTP)

    def sign_in(self, expires: datetime = NOW + timedelta(hours=1)) -> None:
        self.credentials.write_text(
            f"HABIWISE_KNMI_EDR_API_KEY=keep\n{ACCESS_TOKEN_ENV}={ACCESS}\n"
            f"{REFRESH_TOKEN_ENV}={REFRESH}\n"
            f"{EXPIRES_AT_ENV}={expires:%Y-%m-%dT%H:%M:%SZ}\n"
        )

    def run(
        self, *args: str, opener: FakeOpener | None = None, at: datetime = NOW
    ) -> tuple[int, str, str]:
        code = zonneplan.main(list(args), opener=opener, now=lambda: at)
        out, err = self._capsys.readouterr()
        return code, out, err

    def setup(self, opener: FakeOpener) -> None:
        self.sign_in()
        assert self.run("select", opener=opener)[0] == 0

    def snapshot(self) -> dict[str, object]:
        document: dict[str, object] = json.loads(self.cache.read_text())
        return document


@pytest.fixture
def home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> Home:
    return Home(monkeypatch, tmp_path, capsys)


@pytest.fixture
def ready(home: Home) -> Home:
    """Signed in, with the household selected and nothing fetched yet."""
    home.setup(provider())
    return home


# -- login and selection ------------------------------------------------------


def test_login_selects_the_household_and_prints_no_secret(home: Home) -> None:
    opener = login_routes(provider())
    code, out, err = home.run(
        "login", "--installation-name", "Habiwise test", opener=opener
    )
    assert code == 0, err
    assert "Selected household" in out and "Fictielaan 1" in out
    for secret in SECRETS[:-1]:  # the household label may show the street, not secrets
        assert secret not in out + err
    assert EMAIL not in out + err
    assert opener.calls[0][2]["source_name"] == "Habiwise test"
    stored = local_credentials.read_values(home.credentials)
    assert stored[ACCESS_TOKEN_ENV] == NEW_ACCESS


def test_the_cache_holds_identifiers_not_account_details(ready: Home) -> None:
    ready.run("refresh", "--section", "all", opener=provider())
    text = ready.cache.read_text()
    for private in (EMAIL, STREET, "Voorbeeldstad", "000000000000000001", *SECRETS):
        assert private not in text
    assert ELECTRICITY_ID in text  # the selection is kept to avoid rediscovery
    if sys.platform != "win32":
        assert stat.S_IMODE(ready.cache.stat().st_mode) == 0o600


def test_several_households_need_an_explicit_choice(home: Home) -> None:
    home.sign_in()
    opener = provider().on(*ACCOUNTS, data(account(groups=2)))
    code, out, _ = home.run("select", opener=opener)
    assert code == 1 and "1. Fictielaan 1" in out and "2. Fictielaan 2" in out
    assert not home.cache.exists()
    assert home.run("select", "--household", "2", opener=opener)[0] == 0
    assert zonneplan_cache.StateFile(home.cache).load().selection is not None
    assert home.run("select", "--household", "3", opener=opener)[0] == 1
    assert [call[1] for call in opener.calls].count("/user-accounts/me") == 3


def test_selecting_another_household_discards_the_old_snapshot(ready: Home) -> None:
    ready.run("refresh", "--section", "meter", opener=provider())
    opener = provider().on(*ACCOUNTS, data(account(groups=2)))
    ready.run("select", "--household", "2", opener=opener)
    assert zonneplan_cache.StateFile(ready.cache).load().sections == {}


# -- refresh follows the fair-use rules ---------------------------------------


@pytest.mark.parametrize(
    ("section", "expected"),
    [
        ("meter", [SUMMARY, P1_ELECTRICITY]),
        ("gas", [P1_GAS]),
        ("prices", [ELECTRICITY_PRICES, GAS_PRICES]),
    ],
)
def test_refresh_fetches_only_the_requested_section(
    ready: Home, section: str, expected: list[str]
) -> None:
    opener = provider()
    code, out, _ = ready.run("refresh", "--section", section, opener=opener)
    assert code == 0 and "fetched" in out
    assert opener.paths == expected  # never the hourly price endpoint


def test_fresh_data_is_not_fetched_again_and_each_part_ages_separately(
    ready: Home,
) -> None:
    ready.run("refresh", "--section", "all", opener=provider())
    again = provider()
    _, out, _ = ready.run(
        "refresh", "--section", "all", opener=again, at=NOW + timedelta(minutes=4)
    )
    assert again.calls == [] and "fetched" not in out
    later = provider()
    ready.run(
        "refresh", "--section", "all", opener=later, at=NOW + timedelta(minutes=16)
    )
    assert later.paths == [SUMMARY, P1_ELECTRICITY]  # 5 and 15 minute sections
    last = provider()
    ready.run(
        "refresh", "--section", "all", opener=last, at=NOW + timedelta(minutes=61)
    )
    assert last.data_paths == [SUMMARY, P1_ELECTRICITY, P1_GAS]
    assert (
        last.paths.count("/oauth/token") == 1
    )  # the hour-old token, refreshed once  # now the hourly gas too


def test_without_gas_the_gas_sections_are_not_configured(home: Home) -> None:
    home.sign_in()
    no_gas = account(gas_meter=False)
    no_gas["address_groups"][0]["connections"].pop()  # type: ignore[index]
    opener = provider().on(*ACCOUNTS, data(no_gas))
    assert home.run("select", opener=opener)[0] == 0
    opener = provider()
    _, out, _ = home.run("refresh", "--section", "all", opener=opener)
    assert "gas totals: not configured" in out and "gas price: not configured" in out
    assert P1_GAS not in opener.paths and GAS_PRICES not in opener.paths


def _quarter_cache(until: datetime, fetched: datetime = NOW) -> Section:
    chart = zonneplan_api.parse_electricity_prices(electricity_prices(fetched, until))
    return Section(fetched, tariffs=chart.tariffs, sustainability=chart.sustainability)


END_OF_TODAY = datetime(2026, 12, 16, 23, 0, tzinfo=UTC)  # midnight in Amsterdam
END_OF_TOMORROW = datetime(2026, 12, 17, 23, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("name", "age", "due"),
    [
        ("summary", timedelta(minutes=4, seconds=59), False),
        ("summary", timedelta(minutes=5), True),
        ("electricity", timedelta(minutes=14), False),
        ("electricity", timedelta(minutes=15), True),
        ("gas", timedelta(minutes=59), False),
        ("gas", timedelta(minutes=60), True),
    ],
)
def test_minimum_refresh_intervals(name: str, age: timedelta, due: bool) -> None:
    section = Section(NOW)
    assert is_due(name, section, NOW + age) is due
    assert is_due(name, None, NOW) is True


def test_published_prices_are_reused_until_tomorrow_is_due() -> None:
    complete = _quarter_cache(END_OF_TOMORROW)
    assert not is_due("electricity_tariffs", complete, NOW + timedelta(hours=8))
    # Only today is published: wait for the publication hour (13:00 local).
    today_only = _quarter_cache(END_OF_TODAY, fetched=NOW - timedelta(hours=3))
    assert not is_due(
        "electricity_tariffs", today_only, NOW - timedelta(minutes=150)
    )  # 12:00
    assert is_due("electricity_tariffs", today_only, NOW)  # 14:30, tomorrow missing
    # A recent search is not repeated: at most one fetch an hour.
    searched = _quarter_cache(END_OF_TODAY, fetched=NOW)
    assert not is_due("electricity_tariffs", searched, NOW + timedelta(minutes=59))
    assert is_due("electricity_tariffs", searched, NOW + timedelta(minutes=60))


def test_expired_prices_are_fetched_but_not_more_than_every_quarter_hour() -> None:
    section = _quarter_cache(NOW + timedelta(hours=1))
    expired = NOW + timedelta(hours=1, minutes=5)
    assert is_due("electricity_tariffs", section, expired)
    recent = Section(expired - timedelta(minutes=5), tariffs=section.tariffs)
    assert not is_due("electricity_tariffs", recent, expired)


def test_the_gas_tariff_is_valid_until_its_interval_expires() -> None:
    chart = zonneplan_api.parse_gas_prices(gas_prices())
    section = Section(NOW, tariffs=chart.tariffs)
    assert not is_due("gas_tariff", section, datetime(2026, 12, 17, 4, 59, tzinfo=UTC))
    assert is_due("gas_tariff", section, datetime(2026, 12, 17, 5, 0, tzinfo=UTC))


# -- cache-only display -------------------------------------------------------


def test_show_makes_no_request_and_needs_no_credentials(ready: Home) -> None:
    ready.run("refresh", "--section", "all", opener=provider())
    ready.credentials.unlink()
    silent = FakeOpener()  # any request would fail the test
    code, out, _ = ready.run("show", opener=silent, at=NOW + timedelta(minutes=2))
    assert code == 0 and silent.calls == []
    assert "662 W, measured 2026-12-16 14:28 (3 min ago)" in out
    assert "imported 8.430 kWh" in out and "exported 0.062 kWh" in out
    assert "electricity cost incl. tax 3.13 EUR" in out
    assert "gas consumed 1.250 m³" in out
    assert "now 14:30–14:45: 0.2500 / 0.1500 EUR/kWh (incl. / excl. tax)" in out
    assert "tomorrow: lowest" in out
    assert "now 2026-12-16 06:00 to 2026-12-17 06:00: " in out  # the gas day, local
    assert "1.6030 / 0.8762 EUR/m³" in out
    assert "400 permille" in out and "not a verified carbon intensity" in out
    assert out.count("fresh") >= 3


def test_show_labels_old_data_stale_and_missing_data_unavailable(ready: Home) -> None:
    opener = provider().on("GET", SUMMARY, data(summary(0, None)))
    ready.run("refresh", "--section", "meter", opener=opener)
    _, out, _ = ready.run("show", at=NOW + timedelta(hours=3))
    assert "Net power: fetched 2026-12-16 14:30 (3 h ago), stale" in out
    assert "unavailable: Zonneplan returned no values" in out
    assert "Electricity prices: not fetched yet" in out
    assert " 0 W" not in out


def test_a_pending_meter_window_is_shown_unavailable_not_as_zero(ready: Home) -> None:
    pending = {
        "measurement_groups": [
            {
                "type": "hours",
                "date": "2026-12-15T23:00:00.000000Z",
                "totals": {"d": 0, "p": 0},
                "meta": {"energy_delivered_sum": None},
            }
        ]
    }
    opener = provider().on("GET", P1_ELECTRICITY, data(pending))
    ready.run("refresh", "--section", "meter", opener=opener)
    _, out, _ = ready.run("show")
    assert "unavailable: Zonneplan returned no values" in out
    assert "0.000 kWh" not in out and "0 kWh" not in out


def test_show_before_any_selection_explains_what_to_do(home: Home) -> None:
    code, out, _ = home.run("show")
    assert code == 1 and "login" in out


# -- failures keep the last snapshot ------------------------------------------


def test_rate_limit_pauses_all_requests_until_retry_after(ready: Home) -> None:
    ready.run("refresh", "--section", "meter", opener=provider())
    limited = provider().on("GET", SUMMARY, Reply(429, None, {"Retry-After": "600"}))
    code, _, err = ready.run(
        "refresh", "--section", "meter", opener=limited, at=NOW + timedelta(minutes=6)
    )
    assert code == 1 and "rate limit" in err and "600 seconds" in err
    assert limited.paths == [SUMMARY]  # stopped: no electricity, no retry
    blocked = provider()
    code, _, err = ready.run(
        "refresh", "--section", "all", opener=blocked, at=NOW + timedelta(minutes=10)
    )
    assert code == 1 and "No request was made" in err and blocked.calls == []
    # The earlier snapshot survives and the pause is visible.
    _, out, _ = ready.run("show", at=NOW + timedelta(minutes=10))
    assert "662 W" in out and "asked for a pause until 2026-12-16 14:46" in out
    resumed = provider()
    assert (
        ready.run(
            "refresh",
            "--section",
            "meter",
            opener=resumed,
            at=NOW + timedelta(minutes=17),
        )[0]
        == 0
    )
    assert resumed.paths == [SUMMARY, P1_ELECTRICITY]


@pytest.mark.parametrize(
    ("header", "wait"),
    [
        ("172800", timedelta(days=2)),  # a long provider instruction is honored
        (None, zonneplan_cache.DEFAULT_COOLDOWN),
        ("soon", zonneplan_cache.DEFAULT_COOLDOWN),
        ("0", zonneplan_cache.DEFAULT_COOLDOWN),
        ("-5", zonneplan_cache.DEFAULT_COOLDOWN),
        ("9" * 30, zonneplan_cache.DEFAULT_COOLDOWN),
    ],
)
def test_retry_after_is_honored_in_full_else_a_conservative_default_applies(
    ready: Home, header: str | None, wait: timedelta
) -> None:
    reply = Reply(429, None, {} if header is None else {"Retry-After": header})
    limited = provider().on("GET", SUMMARY, reply)
    ready.run("refresh", "--section", "meter", opener=limited)
    state = zonneplan_cache.StateFile(ready.cache).load()
    assert state.blocked_until == NOW + wait


COMMANDS = [
    ("login", "--installation-name", "Habiwise test"),
    ("select",),
    ("refresh", "--section", "all"),
]


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: command[0])
def test_every_network_command_waits_out_a_rate_limit_pause(
    ready: Home, monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...]
) -> None:
    ready.run("refresh", "--section", "meter", opener=provider())
    limited = provider().on("GET", SUMMARY, Reply(429, None, {"Retry-After": "600"}))
    ready.run(
        "refresh", "--section", "meter", opener=limited, at=NOW + timedelta(minutes=6)
    )

    def forbidden() -> str:
        raise AssertionError("prompted during a pause")

    monkeypatch.setattr(zonneplan, "_prompt_email", forbidden)
    monkeypatch.setattr(zonneplan, "_prompt_otp", forbidden)
    credentials = ready.credentials.read_bytes()
    opener = login_routes(provider())
    code, _, err = ready.run(*command, opener=opener, at=NOW + timedelta(minutes=8))
    assert code == 1 and "No request was made" in err and opener.calls == []
    assert ready.credentials.read_bytes() == credentials
    code, out, _ = ready.run("show", at=NOW + timedelta(minutes=8))
    assert code == 0 and "662 W" in out  # the cache stays readable


@pytest.mark.parametrize(
    ("command", "limited_path"),
    [
        (
            ("login", "--installation-name", "Habiwise test"),
            "/oauth/authorize-challenge",
        ),
        (("select",), ACCOUNTS[1]),
    ],
    ids=["login", "select"],
)
def test_a_rate_limit_met_by_login_or_select_is_persisted(
    home: Home, command: tuple[str, ...], limited_path: str
) -> None:
    home.sign_in()
    opener = provider().on(
        "POST", limited_path, Reply(429, None, {"Retry-After": "7200"})
    )
    opener.on("GET", limited_path, Reply(429, None, {"Retry-After": "7200"}))
    code, _, err = home.run(*command, opener=opener)
    assert code == 1 and "rate limit" in err
    state = zonneplan_cache.StateFile(home.cache).load()
    assert state.blocked_until == NOW + timedelta(hours=2)
    again = provider()
    code, _, err = home.run(
        "refresh", "--section", "all", opener=again, at=NOW + timedelta(hours=1)
    )
    assert code == 1 and "No request was made" in err and again.calls == []
    assert home.run("select", opener=again, at=NOW + timedelta(hours=2))[0] == 0


def test_a_transient_failure_stops_and_keeps_the_last_snapshot(ready: Home) -> None:
    ready.run("refresh", "--section", "meter", opener=provider())
    failing = provider().on("GET", SUMMARY, Reply(503))
    code, out, err = ready.run(
        "refresh", "--section", "all", opener=failing, at=NOW + timedelta(hours=2)
    )
    assert code == 1 and "unavailable" in err
    assert failing.data_paths == [SUMMARY]  # stopped at the first failure
    _, shown, _ = ready.run("show", at=NOW + timedelta(hours=2))
    assert "662 W" in shown and "stale" in shown


def test_missing_login_is_reported_without_any_request(ready: Home) -> None:
    ready.credentials.unlink()
    opener = provider()
    code, _, err = ready.run("refresh", "--section", "all", opener=opener)
    assert code == 1 and "login is required" in err
    assert opener.calls == []


def test_rejected_authentication_asks_for_login_once(ready: Home) -> None:
    opener = (
        provider().on("GET", SUMMARY, Reply(401)).on("POST", "/oauth/token", Reply(400))
    )
    code, _, err = ready.run("refresh", "--section", "meter", opener=opener)
    assert code == 1 and "login is required" in err
    assert opener.paths == [SUMMARY, "/oauth/token"]


def test_an_incompatible_cache_is_refused_and_left_unchanged(ready: Home) -> None:
    ready.cache.write_text('{"format": 99}\n')
    before = ready.cache.read_bytes()
    opener = provider()
    code, _, err = ready.run("refresh", "--section", "meter", opener=opener)
    assert code == 1 and "incompatible" in err and opener.calls == []
    assert ready.run("show")[0] == 1
    assert ready.cache.read_bytes() == before


def test_a_clock_earlier_than_the_cache_refuses_to_fetch(ready: Home) -> None:
    ready.run("refresh", "--section", "meter", opener=provider())
    opener = provider()
    code, _, err = ready.run(
        "refresh", "--section", "meter", opener=opener, at=NOW - timedelta(hours=2)
    )
    assert code == 3 and "clock" in err and opener.calls == []


def test_a_new_login_is_reported_not_repeated_for_arguments_errors(home: Home) -> None:
    for args in (["refresh"], ["refresh", "--section", "hourly"], ["login"]):
        with pytest.raises(SystemExit) as caught:
            zonneplan.main(args, opener=FakeOpener())
        assert caught.value.code == 2
    home.sign_in()
    with pytest.raises(SystemExit):
        zonneplan.main(
            ["login", "--installation-name", " padded "], opener=FakeOpener()
        )


def test_login_checks_that_tokens_can_be_stored_before_asking_for_a_code(
    home: Home, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opener = login_routes(provider())
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("x")
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, str(blocked / "c.env"))
    code, _, err = home.run("login", "--installation-name", "x", opener=opener)
    assert code == 1 and err.strip()  # the wording differs between platforms
    assert opener.calls == []  # no email was triggered
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, "")
    code, _, err = home.run("login", "--installation-name", "x", opener=opener)
    assert code == 1 and local_credentials.CREDENTIALS_FILE_ENV in err
    assert opener.calls == []
