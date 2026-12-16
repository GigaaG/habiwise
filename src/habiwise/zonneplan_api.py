"""Zonneplan App API adapter: login, token refresh and read-only energy data.

The App API is unofficial and can change without notice. Field mapping follows
the public community implementations (fsaris/home-assistant-zonneplan-one and
erwindouna/pyzonneplan) and fixtures from them; see docs/integrations/zonneplan.md
for what is and is not verified. Everything provider-specific stays in this
module. Errors carry fixed text: a response body, token, code or address never
reaches a message.
"""

import base64
import hashlib
import json
import os
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from zoneinfo import ZoneInfo

from habiwise import _credentials, local_credentials
from habiwise._provider_http import NoRedirects, retry_after, retry_after_value
from habiwise._timestamps import parse_aware_iso_timestamp
from habiwise.energy import (
    Commodity,
    EnergyReading,
    Quantity,
    SustainabilityInterval,
    TariffInterval,
    Unit,
)

BASE_URL = "https://app-api.zonneplan.nl"
# Sent by the provider's own app and by the community libraries. Whether the
# provider checks it is unverified; change it here if requests are refused.
APP_VERSION = "6.23.0"
PROVIDER_TIMEZONE = ZoneInfo("Europe/Amsterdam")
ACCESS_TOKEN_ENV = "HABIWISE_ZONNEPLAN_ACCESS_TOKEN"  # noqa: S105
REFRESH_TOKEN_ENV = "HABIWISE_ZONNEPLAN_REFRESH_TOKEN"  # noqa: S105
EXPIRES_AT_ENV = "HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT"
LOGIN_COMMAND = "python -m habiwise.zonneplan login --installation-name NAME"

ACCOUNTS = "/user-accounts/me"
SUMMARY = "/connections/{}/summary"
ELECTRICITY = "/connections/{}/electricity-delivered"
GAS = "/connections/{}/gas"
ELECTRICITY_PRICES = (
    "/api/connections/{}/consumer-prices/charts/electricity-quarter-hourly"
)
GAS_PRICES = "/api/connections/{}/consumer-prices/charts/gas-daily"

_TIMEOUT = 10
_MAX_BYTES = 2 * 1024 * 1024
_REFRESH_MARGIN = timedelta(seconds=60)
_MONEY_FACTOR = Decimal("0.0000001")  # provider amounts are 1e-7 EUR
_THOUSAND = Decimal(1000)  # Wh to kWh and dm³ to m³
_QUARTER_HOUR = timedelta(minutes=15)
_SUSTAINABILITY_SOURCE = "Zonneplan consumer price chart sustainability_score"
DEFAULT_OPENER = build_opener(NoRedirects())


class ZonneplanError(Exception):
    """Base of the adapter's errors. Messages are fixed text."""


class LoginRequired(ZonneplanError):
    def __init__(self) -> None:
        super().__init__(f"Zonneplan login is required. Run: {LOGIN_COMMAND}")


class LoginFailed(ZonneplanError):
    """The provider did not accept the login attempt."""


class RateLimited(ZonneplanError):
    def __init__(self, retry_after_header: str | None) -> None:
        super().__init__(
            "Zonneplan's rate limit was reached." + retry_after(retry_after_header)
        )
        self.retry_delay = retry_after_value(retry_after_header)


class ProviderUnavailable(ZonneplanError):
    def __init__(self) -> None:
        super().__init__("Zonneplan is unavailable.")


class InvalidResponse(ZonneplanError):
    def __init__(self) -> None:
        super().__init__("Zonneplan returned an invalid or unsupported response.")


class Opener(Protocol):
    def open(
        self, fullurl: Request, data: None = None, timeout: float = ...
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime

    def needs_refresh(self, now: datetime) -> bool:
        return now >= self.expires_at - _REFRESH_MARGIN


@dataclass(frozen=True, slots=True)
class OtpChallenge:
    auth_session: str = field(repr=False)
    code_verifier: str = field(repr=False)


class TokenStore:
    """Tokens in the private credential file, with the environment as a fallback.

    The file wins when it holds a value, because it is where refreshed (rotated)
    tokens are written; an environment variable only seeds a fresh installation.
    """

    def __init__(self, path: Path | None) -> None:
        self._path = path

    def load(self) -> Tokens | None:
        values = local_credentials.read_values(self._path) if self._path else {}

        def value(name: str) -> str:
            return values.get(name) or os.environ.get(name, "")

        access, refresh = value(ACCESS_TOKEN_ENV), value(REFRESH_TOKEN_ENV)
        if not access or not refresh:
            return None
        try:
            expires_at = parse_aware_iso_timestamp(value(EXPIRES_AT_ENV))
        except ValueError:
            expires_at = datetime.min.replace(tzinfo=UTC)  # unknown: refresh first
        _credentials.register_secret(access)
        _credentials.register_secret(refresh)
        return Tokens(access, refresh, expires_at.astimezone(UTC))

    def save(self, tokens: Tokens) -> None:
        if self._path is None:
            raise local_credentials.CredentialFileError(
                "No credential file is configured for the Zonneplan tokens."
            )
        stamp = tokens.expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        local_credentials.update_values(
            self._path,
            {
                ACCESS_TOKEN_ENV: tokens.access_token,
                REFRESH_TOKEN_ENV: tokens.refresh_token,
                EXPIRES_AT_ENV: stamp,
            },
        )


@dataclass(frozen=True, slots=True)
class _Response:
    status: int
    body: object
    retry_after: str | None


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ZonneplanClient:
    """Login, refresh and authenticated GET requests, one attempt per call."""

    def __init__(
        self,
        store: TokenStore,
        *,
        opener: Opener = DEFAULT_OPENER,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._store = store
        self._opener = opener
        self._now = now

    # -- login ---------------------------------------------------------------

    def request_otp(self, email: str, installation_name: str) -> OtpChallenge:
        """Start a login. The provider emails a code; HTTP 403 is the expected reply."""
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        _credentials.register_secret(verifier)
        response = self._send(
            "POST",
            "/oauth/authorize-challenge",
            body={
                "response_type": "code",
                "email": email,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "source_name": installation_name[:255],
            },
        )
        body = response.body
        if (
            response.status == 403
            and isinstance(body, dict)
            and body.get("otp_required") is True
            and isinstance(session := body.get("auth_session"), str)
            and session
        ):
            _credentials.register_secret(session)
            return OtpChallenge(session, verifier)
        raise InvalidResponse

    def submit_otp(self, challenge: OtpChallenge, otp: str) -> Tokens:
        """Exchange the emailed code for tokens and store them."""
        response = self._send(
            "POST",
            "/oauth/authorize-challenge",
            body={"auth_session": challenge.auth_session, "otp": otp},
        )
        body = response.body
        code = body.get("authorization_code") if isinstance(body, dict) else None
        if response.status != 200 or not isinstance(code, str) or not code:
            raise LoginFailed("Zonneplan did not accept the code. Start a new login.")
        _credentials.register_secret(code)
        tokens = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": challenge.code_verifier,
            },
            previous_refresh_token=None,
            rejected=LoginFailed("Zonneplan did not accept the login. Try again."),
        )
        self._store.save(tokens)
        return tokens

    # -- authenticated reads -------------------------------------------------

    def get(self, path: str) -> object:
        """GET a path and return the unwrapped `data` member.

        A rejected access token is refreshed once. A rejected refresh, or a
        request still refused afterwards, means a new login is needed; nothing is
        retried further.
        """
        response = self._send("GET", path, token=self._access_token(force=False))
        if response.status == 401:
            response = self._send("GET", path, token=self._access_token(force=True))
        if response.status == 401:
            raise LoginRequired
        if response.status != 200 or not isinstance(response.body, dict):
            raise InvalidResponse
        return response.body.get("data")

    def _access_token(self, *, force: bool) -> str:
        tokens = self._store.load()
        if tokens is None:
            raise LoginRequired
        if force or tokens.needs_refresh(self._now()):
            tokens = self._token_request(
                {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token},
                previous_refresh_token=tokens.refresh_token,
                rejected=LoginRequired(),
            )
            self._store.save(tokens)  # a rotated refresh token must not be lost
        return tokens.access_token

    def _token_request(
        self,
        grant: dict[str, str],
        *,
        previous_refresh_token: str | None,
        rejected: ZonneplanError,
    ) -> Tokens:
        response = self._send("POST", "/oauth/token", body=grant)
        if response.status in (400, 401, 403):
            raise rejected
        body = response.body
        if response.status != 200 or not isinstance(body, dict):
            raise InvalidResponse
        access = body.get("access_token")
        refresh = body.get("refresh_token") or previous_refresh_token
        lifetime = _number(body.get("expires_in"))
        if (
            not isinstance(access, str)
            or not access
            or not isinstance(refresh, str)
            or not refresh
            or lifetime is None
            or not 0 < lifetime <= 366 * 86400
        ):
            raise InvalidResponse
        _credentials.register_secret(access)
        _credentials.register_secret(refresh)
        return Tokens(access, refresh, self._now() + timedelta(seconds=int(lifetime)))

    # -- transport -----------------------------------------------------------

    def _send(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, str] | None = None,
        token: str | None = None,
    ) -> _Response:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json;charset=utf-8",
            "User-Agent": "habiwise",
            "x-app-version": APP_VERSION,
            "x-app-environment": "production",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        request = Request(BASE_URL + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=_TIMEOUT) as reply:
                status, raw = reply.status, reply.read(_MAX_BYTES + 1)
                header = reply.headers.get("Retry-After")
        except HTTPError as error:
            status, header = error.code, error.headers.get("Retry-After")
            try:
                raw = error.read(_MAX_BYTES + 1)
            except (OSError, HTTPException):
                raw = b""
            finally:
                error.close()
        except (OSError, HTTPException):
            raise ProviderUnavailable from None
        if status == 429:
            raise RateLimited(header)
        if status >= 500:
            raise ProviderUnavailable
        if 300 <= status < 400:
            raise InvalidResponse  # redirects are never followed
        parsed: object = None
        if raw and len(raw) <= _MAX_BYTES:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
        if status == 200 and parsed is None:
            raise InvalidResponse
        return _Response(status, parsed, header)


# -- response parsing --------------------------------------------------------


def _mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise InvalidResponse
    return value


def _sequence(value: object) -> list[object]:
    if not isinstance(value, list):
        raise InvalidResponse
    return value


def _number(value: object) -> Decimal | None:
    """A finite number, or None when absent. Never a stand-in zero."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise InvalidResponse
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise InvalidResponse from None
    if not number.is_finite():
        raise InvalidResponse
    return number


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise InvalidResponse
    try:
        return parse_aware_iso_timestamp(value).astimezone(UTC)
    except ValueError:
        raise InvalidResponse from None


def parse_summary(data: object) -> tuple[EnergyReading, ...]:
    """Net power in W from `usage.value`, only with its measurement time.

    Without a P1 meter the provider reports 0 and a null `measured_at`; that is
    unavailable, not zero. The sign convention (import positive) is unverified.
    """
    if data is None:
        return ()
    usage = _mapping(data).get("usage")
    if usage is None:
        return ()
    usage = _mapping(usage)
    value, measured_at = _number(usage.get("value")), usage.get("measured_at")
    if value is None or measured_at is None:
        return ()
    return (
        EnergyReading(
            Quantity.NET_POWER, value, Unit.WATT, measured_at=_timestamp(measured_at)
        ),
    )


# Groups are named by their breakdown granularity. Their windows (a day, a
# month, a year starting at the group's `date`) are inferred from reference data.
_WINDOWS = {"hours": "day", "days": "month", "months": "year"}


def _window(kind: str, value: object) -> tuple[datetime, datetime] | None:
    """The group's window as local-midnight-aligned boundaries, else None."""
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            start = datetime.combine(
                date.fromisoformat(value), time.min, PROVIDER_TIMEZONE
            )
        else:
            start = parse_aware_iso_timestamp(value).astimezone(PROVIDER_TIMEZONE)
    except ValueError:
        return None
    first = start.date()
    aligned = start.time() == time.min and (
        kind == "day"
        or (kind == "month" and first.day == 1)
        or (kind == "year" and (first.month, first.day) == (1, 1))
    )
    if not aligned:
        return None
    following = {
        "day": first + timedelta(days=1),
        "month": (first.replace(day=28) + timedelta(days=4)).replace(day=1),
        "year": first.replace(year=first.year + 1),
    }[kind]
    return start, datetime.combine(following, time.min, PROVIDER_TIMEZONE)


def _latest_groups(
    data: object,
) -> list[tuple[str, datetime, datetime, dict[str, Any]]]:
    """One group per granularity (the latest window); other groups are ignored.

    Groups overlap, so they are reported side by side and never added together.
    The `live` group is not used: net power comes from the summary.
    """
    if data is None:
        return []
    chosen: dict[str, tuple[str, datetime, datetime, dict[str, Any]]] = {}
    for item in _sequence(_mapping(data).get("measurement_groups")):
        group = _mapping(item)
        kind = _WINDOWS.get(str(group.get("type")))
        window = _window(kind, group.get("date")) if kind else None
        if kind is None or window is None:
            continue
        if kind not in chosen or window[0] > chosen[kind][1]:
            chosen[kind] = (kind, window[0], window[1], group)
    return list(chosen.values())


def _costs(
    quantity: Quantity, meta: object, start: datetime, end: datetime
) -> list[EnergyReading]:
    readings = []
    if isinstance(meta, dict):
        for key, taxed in (
            ("delivery_costs_incl_tax", True),
            ("delivery_costs_excl_tax", False),
        ):
            amount = _number(meta.get(key))
            if amount is not None:
                readings.append(
                    EnergyReading(
                        quantity,
                        amount * _MONEY_FACTOR,
                        Unit.EURO,
                        period_start=start,
                        period_end=end,
                        tax_included=taxed,
                    )
                )
    return readings


def _pending(
    group: dict[str, Any], totals: list[tuple[Quantity, Unit, object]]
) -> bool:
    """True when the provider says the window has no measurement yet.

    A window that is still waiting for its meter data reports zero totals next to
    an explicit `energy_delivered_sum: null`. That zero is a placeholder, not a
    measurement, so it must not be presented as measured. A non-zero total, or
    a window whose sum is present, is taken at its word.
    """
    meta = group.get("meta")
    if not isinstance(meta, dict) or meta.get("energy_delivered_sum", 0) is not None:
        return False
    return all(_number(raw) in (None, 0) for _, _, raw in totals)


def _period_readings(
    group: dict[str, Any],
    start: datetime,
    end: datetime,
    totals: list[tuple[Quantity, Unit, object]],
    cost: Quantity,
) -> list[EnergyReading]:
    readings = []
    if _pending(group, totals):
        totals = []
    for quantity, unit, raw in totals:
        amount = _number(raw)
        if amount is not None and amount >= 0:  # a negative total is not credible
            readings.append(
                EnergyReading(
                    quantity,
                    amount / _THOUSAND,
                    unit,
                    period_start=start,
                    period_end=end,
                )
            )
    return readings + _costs(cost, group.get("meta"), start, end)


def parse_electricity(data: object) -> tuple[EnergyReading, ...]:
    """Imported and exported kWh (Wh totals `d` and `p`) per available window.

    `p` is energy returned to the grid. It is not gross solar generation.
    """
    readings: list[EnergyReading] = []
    for _, start, end, group in _latest_groups(data):
        totals = group.get("totals")
        totals = totals if isinstance(totals, dict) else {}
        readings += _period_readings(
            group,
            start,
            end,
            [
                (Quantity.ELECTRICITY_IMPORTED, Unit.KILOWATT_HOUR, totals.get("d")),
                (Quantity.ELECTRICITY_EXPORTED, Unit.KILOWATT_HOUR, totals.get("p")),
            ],
            Quantity.ELECTRICITY_COST,
        )
    return tuple(readings)


def parse_gas(data: object) -> tuple[EnergyReading, ...]:
    """Gas consumed in m³ (dm³ totals) per available window."""
    readings: list[EnergyReading] = []
    for _, start, end, group in _latest_groups(data):
        readings += _period_readings(
            group,
            start,
            end,
            [(Quantity.GAS_CONSUMED, Unit.CUBIC_METER, group.get("total"))],
            Quantity.GAS_COST,
        )
    return tuple(readings)


@dataclass(frozen=True, slots=True)
class PriceChart:
    tariffs: tuple[TariffInterval, ...]
    sustainability: tuple[SustainabilityInterval, ...]


def _price(value: object) -> Decimal | None:
    if value is None:
        return None
    amount = _number(_mapping(value).get("amount"))
    return None if amount is None else amount * _MONEY_FACTOR


def _parse_chart(
    data: object, commodity: Commodity, unit: Unit, step: timedelta | None
) -> PriceChart:
    chart = _mapping(_mapping(data).get("chart"))
    prices = _sequence(_mapping(chart.get("series")).get("prices"))
    tariffs: dict[datetime, TariffInterval] = {}
    scores: dict[datetime, SustainabilityInterval] = {}
    for item in prices:
        entry = _mapping(item)
        start, end = (
            _timestamp(entry.get("start_date")),
            _timestamp(entry.get("end_date")),
        )
        if end <= start or (step is not None and end - start != step):
            raise InvalidResponse
        including = _price(entry.get("price_tax_included"))
        excluding = _price(entry.get("price_tax_excluded"))
        if including is not None or excluding is not None:
            tariff = TariffInterval(
                commodity, start, end, "EUR", unit, including, excluding
            )
            if tariffs.setdefault(start, tariff) != tariff:
                raise InvalidResponse  # one start with two different prices
        score = entry.get("sustainability_score")
        permille = _number(_mapping(score).get("permille")) if score else None
        if permille is not None:
            interval = SustainabilityInterval(
                start, end, permille, "permille", _SUSTAINABILITY_SOURCE
            )
            if scores.setdefault(start, interval) != interval:
                raise InvalidResponse
    ordered = sorted(tariffs.values(), key=lambda interval: interval.start)
    if any(later.start < earlier.end for earlier, later in zip(ordered, ordered[1:])):
        raise InvalidResponse
    return PriceChart(
        tuple(ordered), tuple(sorted(scores.values(), key=lambda s: s.start))
    )


def parse_electricity_prices(data: object) -> PriceChart:
    """Quarter-hour electricity prices in EUR/kWh with sustainability scores."""
    return _parse_chart(data, Commodity.ELECTRICITY, Unit.KILOWATT_HOUR, _QUARTER_HOUR)


def parse_gas_prices(data: object) -> PriceChart:
    """Daily gas prices in EUR/m³. The observed day starts at 06:00 local time."""
    return _parse_chart(data, Commodity.GAS, Unit.CUBIC_METER, None)


# -- account structure -------------------------------------------------------


_IDENTIFIER = re.compile(r"[A-Za-z0-9-]{1,64}")


def valid_identifier(value: object) -> bool:
    """Identifiers are put into request paths, so only plain ones are accepted."""
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class Household:
    """One address group and the connections that serve its energy data."""

    address_group: str
    label: str
    electricity_connection: str | None
    p1_connection: str | None
    gas_connection: str | None
    p1_has_gas: bool


def parse_households(data: object) -> tuple[Household, ...]:
    households = []
    for item in _sequence(_mapping(data).get("address_groups")):
        group = _mapping(item)
        identifier = group.get("uuid")
        if not isinstance(identifier, str) or not valid_identifier(identifier):
            raise InvalidResponse
        found: dict[str, str] = {}
        p1_has_gas = False
        for connection_item in _sequence(group.get("connections")):
            connection = _mapping(connection_item)
            connection_id = connection.get("uuid")
            if not isinstance(connection_id, str) or not valid_identifier(
                connection_id
            ):
                raise InvalidResponse
            for contract_item in _sequence(connection.get("contracts") or []):
                contract = _mapping(contract_item)
                kind = contract.get("type")
                if contract.get("end_date") is not None or not isinstance(kind, str):
                    continue  # an ended contract serves nothing
                if kind in ("electricity", "gas", "p1_installation"):
                    found.setdefault(kind, connection_id)
                if kind == "p1_installation" and found[kind] == connection_id:
                    meta = contract.get("meta")
                    p1_has_gas = isinstance(meta, dict) and bool(
                        meta.get("gas_last_measured_at")
                        or meta.get("gas_meter_identifier")
                    )
        households.append(
            Household(
                identifier,
                _label(group.get("address")),
                found.get("electricity"),
                found.get("p1_installation"),
                found.get("gas"),
                p1_has_gas,
            )
        )
    return tuple(households)


def _label(address: object) -> str:
    """A recognizable name for choosing a household. It is never stored."""
    if not isinstance(address, dict):
        return "address group"
    parts = [str(address.get(key) or "") for key in ("street", "number", "addition")]
    street = " ".join(part for part in parts if part)
    city = str(address.get("city") or "")
    return ", ".join(part for part in (street, city) if part) or "address group"
