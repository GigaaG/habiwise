"""Zonneplan authentication, transport errors and response normalization."""

import base64
import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from _zonneplan_support import (
    ACCESS,
    AUTH_CODE,
    AUTH_SESSION,
    EMAIL,
    GROUP_ID,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    OTP,
    REFRESH,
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

from habiwise import _credentials, zonneplan_api
from habiwise.energy import Commodity, Quantity, Unit
from habiwise.local_credentials import read_values
from habiwise.zonneplan_api import (
    ACCESS_TOKEN_ENV,
    EXPIRES_AT_ENV,
    REFRESH_TOKEN_ENV,
    InvalidResponse,
    LoginFailed,
    LoginRequired,
    ProviderUnavailable,
    RateLimited,
    TokenStore,
    ZonneplanClient,
)

CHALLENGE = ("POST", "/oauth/authorize-challenge")
TOKEN = ("POST", "/oauth/token")
LATER = NOW + timedelta(hours=1)


def _seed(path: Path, *, expires: datetime = LATER) -> Path:
    stamp = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(
        "# household\nHABIWISE_KNMI_EDR_API_KEY=keep-this-key\n"
        f"{ACCESS_TOKEN_ENV}={ACCESS}\n{REFRESH_TOKEN_ENV}={REFRESH}\n"
        f"{EXPIRES_AT_ENV}={stamp}\nOTHER_SETTING=1\n"
    )
    return path


def _client(opener: FakeOpener, path: Path) -> ZonneplanClient:
    return ZonneplanClient(TokenStore(path), opener=opener, now=lambda: NOW)


# -- authentication -----------------------------------------------------------


def test_login_follows_pkce_and_stores_tokens_privately(tmp_path: Path) -> None:
    opener = login_routes(FakeOpener())
    path = tmp_path / "c.env"
    path.write_text("HABIWISE_KNMI_EDR_API_KEY=keep-this-key\n")
    client = _client(opener, path)

    challenge = client.request_otp(EMAIL, "Habiwise test")
    tokens = client.submit_otp(challenge, OTP)

    start, otp_step, exchange = (call[2] for call in opener.calls)
    assert start["response_type"] == "code"
    assert start["source_name"] == "Habiwise test"
    assert start["code_challenge_method"] == "S256"
    assert otp_step == {"auth_session": AUTH_SESSION, "otp": OTP}
    assert exchange["grant_type"] == "authorization_code"
    assert exchange["code"] == AUTH_CODE
    digest = hashlib.sha256(exchange["code_verifier"].encode()).digest()
    assert (
        start["code_challenge"]
        == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    )
    assert tokens.expires_at == LATER
    stored = read_values(path)
    assert stored[ACCESS_TOKEN_ENV] == NEW_ACCESS
    assert stored[REFRESH_TOKEN_ENV] == NEW_REFRESH
    assert stored[EXPIRES_AT_ENV] == "2026-12-16T14:30:00Z"
    assert stored["HABIWISE_KNMI_EDR_API_KEY"] == "keep-this-key"


def test_every_login_attempt_uses_a_fresh_verifier(tmp_path: Path) -> None:
    started = Reply(403, {"otp_required": True, "auth_session": AUTH_SESSION})
    opener = FakeOpener().on(*CHALLENGE, started)
    client = _client(opener, tmp_path / "c.env")
    first = client.request_otp(EMAIL, "one")
    second = client.request_otp(EMAIL, "two")
    assert first.code_verifier != second.code_verifier
    assert opener.calls[0][2]["code_challenge"] != opener.calls[1][2]["code_challenge"]


def test_a_login_that_asks_for_no_code_is_an_invalid_response(tmp_path: Path) -> None:
    opener = FakeOpener().on(*CHALLENGE, Reply(200, {"auth_session": AUTH_SESSION}))
    with pytest.raises(InvalidResponse):
        _client(opener, tmp_path / "c.env").request_otp(EMAIL, "x")


def test_a_rejected_code_stores_nothing(tmp_path: Path) -> None:
    opener = FakeOpener().on(
        *CHALLENGE,
        Reply(403, {"otp_required": True, "auth_session": AUTH_SESSION}),
        Reply(400, {"message": f"bad code {OTP}"}),
    )
    path = tmp_path / "c.env"
    client = _client(opener, path)
    challenge = client.request_otp(EMAIL, "x")
    with pytest.raises(LoginFailed) as caught:
        client.submit_otp(challenge, OTP)
    assert OTP not in str(caught.value)
    assert not path.exists()
    assert len(opener.calls) == 2  # no token request


# -- token use and refresh ----------------------------------------------------


def test_a_valid_token_is_reused_without_a_token_request(tmp_path: Path) -> None:
    opener = FakeOpener().on("GET", "/x", data({"ok": 1}))
    client = _client(opener, _seed(tmp_path / "c.env"))
    assert client.get("/x") == {"ok": 1}
    assert client.get("/x") == {"ok": 1}
    assert opener.paths == ["/x", "/x"]
    assert opener.calls[0][3] == f"Bearer {ACCESS}"


def test_an_expiring_token_is_refreshed_and_the_rotated_token_persisted(
    tmp_path: Path,
) -> None:
    path = _seed(tmp_path / "c.env", expires=NOW + timedelta(seconds=30))
    opener = FakeOpener().on(*TOKEN, tokens_reply()).on("GET", "/x", data(1))
    _client(opener, path).get("/x")
    assert opener.paths == ["/oauth/token", "/x"]
    assert opener.calls[0][2] == {
        "grant_type": "refresh_token",
        "refresh_token": REFRESH,
    }
    assert opener.calls[1][3] == f"Bearer {NEW_ACCESS}"
    stored = read_values(path)
    assert (stored[ACCESS_TOKEN_ENV], stored[REFRESH_TOKEN_ENV]) == (
        NEW_ACCESS,
        NEW_REFRESH,
    )
    assert stored["HABIWISE_KNMI_EDR_API_KEY"] == "keep-this-key"
    assert stored["OTHER_SETTING"] == "1"
    assert "# household" in path.read_text()


def test_a_refresh_without_a_new_refresh_token_keeps_the_old_one(
    tmp_path: Path,
) -> None:
    path = _seed(tmp_path / "c.env", expires=NOW)
    opener = (
        FakeOpener().on(*TOKEN, tokens_reply(refresh=None)).on("GET", "/x", data(1))
    )
    _client(opener, path).get("/x")
    assert read_values(path)[REFRESH_TOKEN_ENV] == REFRESH


def test_a_rejected_access_token_is_refreshed_once_then_retried_once(
    tmp_path: Path,
) -> None:
    path = _seed(tmp_path / "c.env")
    opener = (
        FakeOpener().on("GET", "/x", Reply(401), data(7)).on(*TOKEN, tokens_reply())
    )
    assert _client(opener, path).get("/x") == 7
    assert opener.paths == ["/x", "/oauth/token", "/x"]


def test_repeated_rejection_reports_login_instead_of_retrying(tmp_path: Path) -> None:
    opener = FakeOpener().on("GET", "/x", Reply(401)).on(*TOKEN, tokens_reply())
    with pytest.raises(LoginRequired):
        _client(opener, _seed(tmp_path / "c.env")).get("/x")
    assert opener.paths == ["/x", "/oauth/token", "/x"]


def test_a_rejected_refresh_requires_login_and_stops(tmp_path: Path) -> None:
    path = _seed(tmp_path / "c.env", expires=NOW)
    opener = FakeOpener().on(*TOKEN, Reply(400, {"error": "invalid_grant"}))
    with pytest.raises(LoginRequired, match="login"):
        _client(opener, path).get("/x")
    assert opener.paths == ["/oauth/token"]
    assert read_values(path)[REFRESH_TOKEN_ENV] == REFRESH  # nothing was lost


def test_without_tokens_no_request_is_made(tmp_path: Path) -> None:
    opener = FakeOpener()
    with pytest.raises(LoginRequired):
        _client(opener, tmp_path / "missing.env").get("/x")
    assert opener.calls == []


def test_tokens_may_come_from_the_environment_until_the_file_has_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(ACCESS_TOKEN_ENV, ACCESS)
    monkeypatch.setenv(REFRESH_TOKEN_ENV, REFRESH)
    monkeypatch.setenv(EXPIRES_AT_ENV, LATER.isoformat())
    opener = FakeOpener().on("GET", "/x", data(1))
    _client(opener, tmp_path / "missing.env").get("/x")
    assert opener.calls[0][3] == f"Bearer {ACCESS}"


# -- transport errors and secrecy ---------------------------------------------


def test_rate_limits_unavailability_and_bad_bodies_are_distinct(tmp_path: Path) -> None:
    path = _seed(tmp_path / "c.env")
    limited = FakeOpener().on(
        "GET", "/x", Reply(429, {"detail": ACCESS}, {"Retry-After": "120"})
    )
    with pytest.raises(RateLimited) as caught:
        _client(limited, path).get("/x")
    assert caught.value.retry_delay == timedelta(seconds=120)
    assert "120 seconds" in str(caught.value)
    for reply, error in (
        (Reply(503), ProviderUnavailable),
        (Reply(302, None, {"Location": "https://elsewhere.invalid/"}), InvalidResponse),
        (Reply(200, ["not", "an", "object"]), InvalidResponse),
        (Reply(404), InvalidResponse),
    ):
        with pytest.raises(error):
            _client(FakeOpener().on("GET", "/x", reply), path).get("/x")


def test_errors_and_reprs_never_carry_credentials(tmp_path: Path) -> None:
    path = _seed(tmp_path / "c.env")
    tokens = TokenStore(path).load()
    assert tokens is not None
    assert ACCESS not in repr(tokens) and REFRESH not in repr(tokens)
    opener = FakeOpener().on("GET", "/x", Reply(500, {"echo": ACCESS}))
    with pytest.raises(ProviderUnavailable) as caught:
        _client(opener, path).get("/x")
    assert ACCESS not in str(caught.value)
    # Loaded tokens are redacted from protected output.
    assert ACCESS in _credentials.configured_secrets()


# -- normalization ------------------------------------------------------------


def test_households_map_connections_by_contract_and_ignore_ended_ones() -> None:
    (household,) = zonneplan_api.parse_households(account())
    assert household.address_group == GROUP_ID
    assert household.electricity_connection == household.p1_connection
    assert household.gas_connection and household.p1_has_gas
    assert household.label == "Fictielaan 1, Voorbeeldstad"
    assert len(zonneplan_api.parse_households(account(groups=2))) == 2
    (without_gas,) = zonneplan_api.parse_households(account(gas_meter=False))
    assert not without_gas.p1_has_gas


def test_net_power_needs_its_measurement_time() -> None:
    (reading,) = zonneplan_api.parse_summary(summary())
    assert (reading.quantity, reading.value, reading.unit) == (
        Quantity.NET_POWER,
        Decimal(662),
        Unit.WATT,
    )
    assert reading.measured_at == datetime(2026, 12, 16, 13, 28, 5, tzinfo=UTC)
    # Without a P1 meter the provider says 0 and no time: that is not "0 W".
    assert zonneplan_api.parse_summary(summary(0, None)) == ()
    assert zonneplan_api.parse_summary(None) == ()


def test_electricity_windows_are_converted_and_never_added_together() -> None:
    readings = zonneplan_api.parse_electricity(electricity())
    day = [
        r
        for r in readings
        if r.period_start
        and r.period_end
        and r.period_end - r.period_start == timedelta(hours=24)
    ]
    imported = next(r for r in day if r.quantity is Quantity.ELECTRICITY_IMPORTED)
    assert imported.value == Decimal("8.43")  # Wh to kWh, from the latest day only
    assert imported.period_start == datetime(2026, 12, 15, 23, 0, tzinfo=UTC)
    assert next(
        r for r in day if r.quantity is Quantity.ELECTRICITY_EXPORTED
    ).value == Decimal("0.062")
    costs = {
        r.tax_included: r.value for r in day if r.quantity is Quantity.ELECTRICITY_COST
    }
    assert costs == {True: Decimal("3.125"), False: Decimal("1.875")}  # exact 1e-7 EUR
    month = [
        r
        for r in readings
        if r.period_start
        and r.period_end
        and r.period_end - r.period_start == timedelta(days=31)
    ]
    assert {r.value for r in month} == {Decimal(190), Decimal("4.1")}
    year = [
        r
        for r in readings
        if r.period_start
        and r.period_end
        and r.period_end - r.period_start == timedelta(days=365)
    ]
    assert len(year) == 2
    # live group ignored, no 99.999 kWh from the older duplicate window
    assert Decimal("99.999") not in {r.value for r in readings}
    assert all(r.measured_at is None for r in readings)


def test_gas_is_cubic_meters_and_missing_totals_stay_missing() -> None:
    readings = zonneplan_api.parse_gas(gas())
    assert [
        (r.quantity, r.value, r.unit)
        for r in readings
        if r.quantity is Quantity.GAS_CONSUMED
    ] == [(Quantity.GAS_CONSUMED, Decimal("1.25"), Unit.CUBIC_METER)]
    costs = [r for r in readings if r.quantity is Quantity.GAS_COST]
    assert [(r.tax_included, r.value) for r in costs] == [(True, Decimal("2.1875"))]
    assert len(readings) == 2  # the null total and null cost produced nothing, not 0
    assert zonneplan_api.parse_gas(None) == ()


def test_electricity_prices_are_exact_and_aware() -> None:
    chart = zonneplan_api.parse_electricity_prices(electricity_prices())
    first = chart.tariffs[0]
    assert first.commodity is Commodity.ELECTRICITY
    assert (first.currency, first.unit) == ("EUR", Unit.KILOWATT_HOUR)
    assert first.start == NOW and first.end == NOW + timedelta(minutes=15)
    assert first.price_including_tax == Decimal("0.25")
    assert first.price_excluding_tax == Decimal("0.15")
    assert first.start.utcoffset() == timedelta(0)
    assert (
        len(chart.tariffs) == len(chart.sustainability) == 134
    )  # 13:30Z today to 23:00Z tomorrow
    score = chart.sustainability[0]
    assert (score.value, score.unit) == (Decimal(400), "permille")
    assert "Zonneplan" in score.source


def test_gas_prices_start_at_six_local_time() -> None:
    chart = zonneplan_api.parse_gas_prices(gas_prices())
    (tariff,) = chart.tariffs
    local = tariff.start.astimezone(zonneplan_api.PROVIDER_TIMEZONE)
    assert (local.hour, local.minute) == (6, 0)
    assert tariff.end - tariff.start == timedelta(hours=24)
    assert tariff.unit is Unit.CUBIC_METER
    assert tariff.price_including_tax == Decimal("1.6029802")
    assert chart.sustainability == ()


def _prices(*items: dict[str, object]) -> dict[str, object]:
    return {"chart": {"series": {"prices": list(items)}}}


def _quarter(start: str, end: str, **extra: object) -> dict[str, object]:
    return {
        "start_date": start,
        "end_date": end,
        "price_tax_included": {"amount": 2_000_000},
        **extra,
    }


def _window_with(totals: dict[str, object], sum_: dict[str, object]) -> object:
    group = {
        "type": "hours",
        "date": "2026-12-15T23:00:00.000000Z",
        "totals": totals,
        "total": totals["d"],
        "meta": sum_,
    }
    return {"measurement_groups": [group]}


@pytest.mark.parametrize(
    ("totals", "meta", "shown"),
    [
        ({"d": 0, "p": 0}, {"energy_delivered_sum": None}, False),  # pending
        ({"d": 0, "p": None}, {"energy_delivered_sum": None}, False),
        ({"d": 120, "p": 0}, {"energy_delivered_sum": None}, True),  # real usage
        ({"d": 0, "p": 0}, {"energy_delivered_sum": 0}, True),  # measured zero
        ({"d": 0, "p": 0}, {}, True),  # no statement about the sum
    ],
)
def test_zero_totals_the_provider_marks_as_missing_are_not_measured_zero(
    totals: dict[str, object], meta: dict[str, object], shown: bool
) -> None:
    window = _window_with(totals, meta)
    for parse in (zonneplan_api.parse_electricity, zonneplan_api.parse_gas):
        kinds = {
            reading.quantity
            for reading in parse(window)
            if reading.unit in (Unit.KILOWATT_HOUR, Unit.CUBIC_METER)
        }
        assert bool(kinds) is shown


def test_missing_prices_and_scores_are_omitted_not_zeroed() -> None:
    chart = zonneplan_api.parse_electricity_prices(
        _prices(
            _quarter("2026-12-16T13:30:00+00:00", "2026-12-16T13:45:00+00:00"),
            {
                "start_date": "2026-12-16T13:45:00+00:00",
                "end_date": "2026-12-16T14:00:00+00:00",
                "price_tax_excluded": {"amount": 1_000_000},
            },
            {
                "start_date": "2026-12-16T14:00:00+00:00",
                "end_date": "2026-12-16T14:15:00+00:00",
            },
        )
    )
    assert [t.price_including_tax for t in chart.tariffs] == [Decimal("0.2"), None]
    assert [t.price_excluding_tax for t in chart.tariffs] == [None, Decimal("0.1")]
    assert len(chart.tariffs) == 2 and chart.sustainability == ()


@pytest.mark.parametrize(
    "items",
    [
        # not a quarter hour
        [_quarter("2026-12-16T13:30:00+00:00", "2026-12-16T14:30:00+00:00")],
        # no timezone offset
        [_quarter("2026-12-16T13:30:00", "2026-12-16T13:45:00")],
        # overlap
        [
            _quarter("2026-12-16T13:30:00+00:00", "2026-12-16T13:45:00+00:00"),
            _quarter("2026-12-16T13:40:00+00:00", "2026-12-16T13:55:00+00:00"),
        ],
        # the same start with a different price
        [
            _quarter("2026-12-16T13:30:00+00:00", "2026-12-16T13:45:00+00:00"),
            {
                **_quarter("2026-12-16T13:30:00+00:00", "2026-12-16T13:45:00+00:00"),
                "price_tax_included": {"amount": 1},
            },
        ],
    ],
)
def test_inconsistent_intervals_reject_the_whole_response(
    items: list[dict[str, object]],
) -> None:
    with pytest.raises(InvalidResponse):
        zonneplan_api.parse_electricity_prices(_prices(*items))


def test_a_repeated_identical_interval_is_counted_once() -> None:
    same = _quarter("2026-12-16T13:30:00+00:00", "2026-12-16T13:45:00+00:00")
    assert (
        len(zonneplan_api.parse_electricity_prices(_prices(same, dict(same))).tariffs)
        == 1
    )


@pytest.mark.parametrize("identifier", ["../admin", "a/b", "a?b=1", "", "x" * 65, 7])
def test_identifiers_that_could_alter_a_request_path_are_refused(
    identifier: object,
) -> None:
    document = account()
    document["address_groups"][0]["connections"][0]["uuid"] = identifier  # type: ignore[index]
    with pytest.raises(InvalidResponse):
        zonneplan_api.parse_households(document)
