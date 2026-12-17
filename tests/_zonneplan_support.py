"""Fictional, sanitized Zonneplan responses and a scripted transport for tests.

Shapes follow the public community fixtures (field names, nesting, 1e-7 EUR
amounts, Wh and dm³ quantities). Every identifier, name and value is invented.
"""

import io
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

# 14:30 in Amsterdam (UTC+1) on a winter Wednesday.
NOW = datetime(2026, 12, 16, 13, 30, tzinfo=UTC)

ACCESS = "fictional-access-token-0001"
REFRESH = "fictional-refresh-token-0001"
NEW_ACCESS = "fictional-access-token-0002"
NEW_REFRESH = "fictional-refresh-token-0002"
AUTH_SESSION = "fictional-auth-session-0001"
AUTH_CODE = "fictional-authorization-code-0001"
OTP = "493817"
EMAIL = "resident@example.invalid"
STREET = "Fictielaan"

GROUP_ID = "00000000-0000-4000-8000-0000000000a1"
ELECTRICITY_ID = "00000000-0000-4000-8000-0000000000b1"
GAS_ID = "00000000-0000-4000-8000-0000000000b2"


@dataclass
class Reply:
    status: int = 200
    body: object = None
    headers: dict[str, str] = field(default_factory=dict)


class _Response:
    def __init__(self, reply: Reply) -> None:
        self.status = reply.status
        self._raw = json.dumps(reply.body).encode() if reply.body is not None else b""
        self.headers = Message()
        for name, value in reply.headers.items():
            self.headers[name] = value

    def read(self, size: int = -1) -> bytes:
        return self._raw[:size] if size >= 0 else self._raw

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeOpener:
    """Answers each (method, path) from a queue and records every request.

    The last reply of a queue repeats. A request nobody scripted fails the test.
    """

    def __init__(
        self, routes: dict[tuple[str, str], list[Reply]] | None = None
    ) -> None:
        self.routes = routes or {}
        self.calls: list[tuple[str, str, dict[str, Any], str | None]] = []

    def on(self, method: str, path: str, *replies: Reply) -> "FakeOpener":
        self.routes[(method, path)] = list(replies)
        return self

    def open(self, fullurl: Request, data: None = None, timeout: float = 0) -> Any:
        path = fullurl.full_url.removeprefix("https://app-api.zonneplan.nl")
        raw_body = fullurl.data
        body = json.loads(raw_body) if isinstance(raw_body, bytes) else {}
        self.calls.append(
            (str(fullurl.get_method()), path, body, fullurl.get_header("Authorization"))
        )
        queue = self.routes.get((str(fullurl.get_method()), path))
        if queue is None:
            raise AssertionError(f"unscripted request {fullurl.get_method()} {path}")
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if reply.status >= 300:
            headers = Message()
            for name, value in reply.headers.items():
                headers[name] = value
            raw = json.dumps(reply.body).encode() if reply.body is not None else b""
            raise HTTPError(
                fullurl.full_url, reply.status, "x", headers, io.BytesIO(raw)
            )
        return _Response(reply)

    @property
    def data_paths(self) -> list[str]:
        """Requested data paths: token refreshes are not data requests."""
        return [path for path in self.paths if path != "/oauth/token"]

    @property
    def paths(self) -> list[str]:
        return [path for _, path, _, _ in self.calls]


def data(payload: object) -> Reply:
    return Reply(200, {"data": payload})


def tokens_reply(access: str = NEW_ACCESS, refresh: str | None = NEW_REFRESH) -> Reply:
    body: dict[str, object] = {"access_token": access, "expires_in": 3600}
    if refresh is not None:
        body["refresh_token"] = refresh
    return Reply(200, body)


def login_routes(opener: FakeOpener) -> FakeOpener:
    otp_started = Reply(403, {"otp_required": True, "auth_session": AUTH_SESSION})
    code_issued = Reply(200, {"authorization_code": AUTH_CODE})
    return opener.on("POST", "/oauth/authorize-challenge", otp_started, code_issued).on(
        "POST", "/oauth/token", tokens_reply()
    )


def _contract(kind: str, **meta: object) -> dict[str, object]:
    return {"uuid": f"contract-{kind}", "type": kind, "end_date": None, "meta": meta}


def account(*, groups: int = 1, gas_meter: bool = True) -> dict[str, object]:
    def group(index: int) -> dict[str, object]:
        suffix = "" if index == 0 else f"-{index}"
        p1_meta = {
            "electricity_last_measured_at": "2026-12-16T13:25:00.000000Z",
            "gas_last_measured_at": "2026-12-16T13:00:00.000000Z"
            if gas_meter
            else None,
        }
        return {
            "uuid": GROUP_ID + suffix,
            "address": {
                "street": STREET,
                "number": str(index + 1),
                "addition": "",
                "city": "Voorbeeldstad",
            },
            "connections": [
                {
                    "uuid": ELECTRICITY_ID + suffix,
                    "ean": "000000000000000001",
                    "market_segment": "electricity",
                    "contracts": [
                        _contract("p1_installation", **p1_meta),
                        _contract("electricity"),
                        {
                            **_contract("electricity"),
                            "uuid": "old",
                            "end_date": "2020-01-01",
                        },
                    ],
                },
                {
                    "uuid": GAS_ID + suffix,
                    "ean": None,
                    "market_segment": "gas",
                    "contracts": [_contract("gas")],
                },
            ],
        }

    return {
        "user_account": {"email": EMAIL, "full_name": "Fictional Resident"},
        "address_groups": [group(index) for index in range(groups)],
    }


def summary(
    value: int = 662, measured_at: str | None = "2026-12-16T13:28:05.000000Z"
) -> dict[str, object]:
    return {
        "usage": {
            "value": value,
            "measured_at": measured_at,
            "sustainability_score": 331,
        },
        "price_per_hour": [],  # the hourly forecast is not used
        "electricity": 0,
        "surplus_electricity": 0,
    }


def electricity() -> dict[str, object]:
    meta = {
        "delivery_costs_incl_tax": 31_250_000,
        "delivery_costs_excl_tax": 18_750_000,
        "production_costs_incl_tax": 8_000_000,
    }
    return {
        "contracts": [],
        "measurement_groups": [
            {
                "type": "live",
                "date": "2026-12-16T13:25:00.000000Z",
                "totals": {"d": 1, "p": 1},
            },
            # The local day 2026-12-16 starts at 23:00Z the evening before.
            {
                "type": "hours",
                "date": "2026-12-15T23:00:00.000000Z",
                "totals": {"d": 8430, "p": 62},
                "meta": meta,
            },
            {
                "type": "days",
                "date": "2026-11-30T23:00:00.000000Z",
                "totals": {"d": 190_000, "p": 4_100},
                "meta": {},
            },
            {
                "type": "months",
                "date": "2025-12-31T23:00:00.000000Z",
                "totals": {"d": 3_100_000, "p": 900_000},
            },
            # An older window of a kind that is already present is not added to it.
            {
                "type": "hours",
                "date": "2026-12-14T23:00:00.000000Z",
                "totals": {"d": 99_999, "p": 99_999},
            },
        ],
    }


def gas() -> dict[str, object]:
    return {
        "measurement_groups": [
            {
                "type": "hours",
                "date": "2026-12-15T23:00:00.000000Z",
                "total": 1250,
                "meta": {
                    "delivery_costs_incl_tax": 21_875_000,
                    "delivery_costs_excl_tax": None,
                },
            },
            {
                "type": "days",
                "date": "2026-11-30T23:00:00.000000Z",
                "total": None,
                "meta": {},
            },
        ]
    }


def _chart(prices: list[dict[str, Any]]) -> dict[str, object]:
    return {"chart": {"range": {}, "series": {"prices": prices}}}


def electricity_prices(
    first: datetime = NOW, until: datetime = datetime(2026, 12, 17, 23, 0, tzinfo=UTC)
) -> dict[str, object]:
    """Quarter-hour intervals from `first` (default now) up to `until`, exclusive."""
    prices = []
    start, index = first, 0
    while start < until:
        end = start + timedelta(minutes=15)
        prices.append(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "price_tax_included": {"amount": 2_500_000 + 1_000 * index},
                "price_tax_excluded": {"amount": 1_500_000 + 1_000 * index},
                "sustainability_score": {"permille": 400 + index % 50},
            }
        )
        start, index = end, index + 1
    return _chart(prices)


def gas_prices() -> dict[str, object]:
    # Gas days start at 06:00 local, which is 05:00Z in winter.
    return _chart(
        [
            {
                "start_date": "2026-12-16T05:00:00+00:00",
                "end_date": "2026-12-17T05:00:00+00:00",
                "price_tax_included": {"amount": 16_029_802},
                "price_tax_excluded": {"amount": 8_761_816},
            }
        ]
    )
