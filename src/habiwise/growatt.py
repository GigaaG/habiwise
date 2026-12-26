"""Growatt OpenAPI V1 adapter: measured PV production of one plant, read-only.

The V1 API authenticates with a token that the owner creates in the ShinePhone app
or the Growatt web portal (`HABIWISE_GROWATT_TOKEN`). Only `GET` requests are made;
nothing here can change a setting of the inverter or the account. Requests are
spaced, bounded and never retried: the first error ends the run, because community
reports describe accounts being blocked for querying too often.

Only plant-level endpoints are used (plant list, device list, daily energy, five
minute power curve), so the result does not depend on the inverter family. The
response shapes follow the public `growattServer` client and the documentation it
references; they are assumptions until the first live run (see
docs/integrations/growatt.md). The parsers refuse anything unexpected rather than
guess.

The data is what the plant produced. It says nothing about what the household
consumed.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from habiwise import _credentials, local_credentials
from habiwise._provider_http import NoRedirects, retry_after_value

TOKEN_ENV = "HABIWISE_GROWATT_TOKEN"
SERVER_ENV = "HABIWISE_GROWATT_SERVER"
MISSING_TOKEN_MESSAGE = (
    "Set HABIWISE_GROWATT_TOKEN in the environment or the credential file "
    "(.local.env). Create the token in the ShinePhone app or the Growatt web portal."
)
SERVERS = {
    "openapi.growatt.com": "Europe, Asia and the rest of the world (default)",
    "openapi-us.growatt.com": "North America",
    "openapi-cn.growatt.com": "China",
}
"""The only hosts the token is ever sent to."""
DEFAULT_SERVER = "openapi.growatt.com"
USER_AGENT = "habiwise-growatt/0.1 (personal household display)"
TIMEOUT = 30
MAX_JSON_BYTES = 1024 * 1024
REQUEST_GAP = 2.0
"""Seconds between two requests of one run."""
MAX_ENERGY_DAYS_PER_REQUEST = 7
MAX_PLAUSIBLE_DAY_KWH = 5000.0
MAX_PLAUSIBLE_POWER_W = 5_000_000.0
DEVICE_TYPES = {
    1: "inverter",
    2: "storage",
    3: "other",
    4: "MAX",
    5: "SPH",
    6: "SPA",
    7: "MIN/TLX",
    8: "PCS",
    9: "HPS",
    10: "PBD",
}
_PLANT_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_TOKEN = re.compile(r"[\x21-\x7e]{8,200}")


class GrowattUnavailable(Exception):
    """The data cannot be used. `reason` is a short code, never provider text."""

    def __init__(
        self,
        reason: str,
        retry_after: timedelta | datetime | None = None,
        api_code: int | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after
        self.api_code = api_code


@dataclass(frozen=True)
class Plant:
    plant_id: str
    name: str


@dataclass(frozen=True)
class Device:
    type_id: int | None
    model: str
    serial_tail: str
    lost: bool | None
    last_update: str


@dataclass(frozen=True)
class DayEnergy:
    day: date
    kwh: float


@dataclass(frozen=True)
class PowerPoint:
    day: date
    at: clock_time
    watts: float


def load_token(credentials: Path | None = None) -> str:
    """Return the token from the environment or credential file, or ''."""
    local_credentials.load_environment([TOKEN_ENV, SERVER_ENV], credentials)
    token = os.environ.get(TOKEN_ENV, "").strip()
    if token and not _TOKEN.fullmatch(token):
        raise GrowattUnavailable("token-malformed")
    if token:
        _credentials.register_secret(token)
    return token


def configured_server() -> str:
    server = os.environ.get(SERVER_ENV, "").strip() or DEFAULT_SERVER
    if server not in SERVERS:
        raise GrowattUnavailable("server-unknown")
    return server


class GrowattClient:
    """Spaced, never-retrying read-only access to the V1 API."""

    def __init__(
        self,
        token: str,
        server: str = DEFAULT_SERVER,
        *,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        gap: float = REQUEST_GAP,
    ) -> None:
        if server not in SERVERS:
            raise GrowattUnavailable("server-unknown")
        self._token = token
        self._base = f"https://{server}/v1/"
        self._opener = opener
        self._sleep = sleep
        self._monotonic = monotonic
        self._gap = gap
        self._last: float | None = None
        self.requests = 0

    # -- transport ------------------------------------------------------------

    def _get(self, path: str, params: dict[str, str]) -> Any:
        if self._last is not None:
            wait = self._gap - (self._monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._monotonic()
        self.requests += 1
        url = self._base + path + ("?" + urlencode(params) if params else "")
        request = Request(url, headers={"token": self._token, "User-Agent": USER_AGENT})
        open_url = self._opener or build_opener(NoRedirects()).open
        try:
            with open_url(request, timeout=TIMEOUT) as response:
                if response.status != 200:
                    raise GrowattUnavailable(f"http-{response.status}")
                data: bytes = response.read(MAX_JSON_BYTES + 1)
        except HTTPError as error:
            code = error.code
            wait_for = retry_after_value(error.headers.get("Retry-After"))
            error.close()
            if code in (401, 403):
                raise GrowattUnavailable("credentials-rejected") from None
            if code == 429:
                raise GrowattUnavailable("rate-limited", wait_for) from None
            if 300 <= code < 400:
                raise GrowattUnavailable("redirect") from None
            raise GrowattUnavailable(
                "server-error" if code >= 500 else f"http-{code}"
            ) from None
        except TimeoutError:
            raise GrowattUnavailable("timeout") from None
        except (OSError, HTTPException):
            raise GrowattUnavailable("network") from None
        if len(data) > MAX_JSON_BYTES:
            raise GrowattUnavailable("too-large")
        return _unwrap(data)

    # -- endpoints ------------------------------------------------------------

    def plants(self) -> list[Plant]:
        return parse_plants(self._get("plant/list", {}))

    def devices(self, plant_id: str) -> list[Device]:
        return parse_devices(self._get("device/list", {"plant_id": _plant(plant_id)}))

    def energy(self, plant_id: str, first: date, last: date) -> list[DayEnergy]:
        """Daily energy for at most seven days in one request."""
        if first > last or (last - first).days >= MAX_ENERGY_DAYS_PER_REQUEST:
            raise ValueError("Ask for at most seven days at a time.")
        return parse_energy(
            self._get(
                "plant/energy",
                {
                    "plant_id": _plant(plant_id),
                    "start_date": first.isoformat(),
                    "end_date": last.isoformat(),
                    "time_unit": "day",
                },
            )
        )

    def power(self, plant_id: str, day: date) -> list[PowerPoint]:
        return parse_power(
            self._get(
                "plant/power", {"plant_id": _plant(plant_id), "date": day.isoformat()}
            ),
            day,
        )


# -- parsing --------------------------------------------------------------------


def _plant(plant_id: str) -> str:
    if not _PLANT_ID.fullmatch(plant_id):
        raise ValueError("The plant id has an unexpected shape.")
    return plant_id


def _unwrap(data: bytes) -> Any:
    try:
        document = json.loads(data)
    except ValueError:
        raise GrowattUnavailable("malformed") from None
    if not isinstance(document, dict) or "error_code" not in document:
        raise GrowattUnavailable("malformed")
    code = _number(document["error_code"])
    if code is None or code != int(code):
        raise GrowattUnavailable("malformed")
    if int(code) != 0:
        message = document.get("error_msg")
        frequent = isinstance(message, str) and "frequent" in message.lower()
        raise GrowattUnavailable(
            "rate-limited" if frequent or int(code) == 10012 else "api-error",
            api_code=int(code),
        )
    return document.get("data")


def _number(value: object) -> float | None:
    """A finite number from a number or numeric text, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"[-+]?[0-9]+(\.[0-9]+)?", value):
            return None
        value = float(value)
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _items(data: Any, key: str) -> list[dict[str, Any]]:
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise GrowattUnavailable("malformed")
    items: list[dict[str, Any]] = data[key]
    if not all(isinstance(item, dict) for item in items):
        raise GrowattUnavailable("malformed")
    return items


def parse_plants(data: Any) -> list[Plant]:
    plants = []
    for item in _items(data, "plants"):
        identifier = item.get("plant_id", item.get("id"))
        name = item.get("name")
        if isinstance(identifier, int) and not isinstance(identifier, bool):
            identifier = str(identifier)
        if not isinstance(identifier, str) or not _PLANT_ID.fullmatch(identifier):
            raise GrowattUnavailable("malformed")
        plants.append(Plant(identifier, name if isinstance(name, str) else ""))
    return plants


def parse_devices(data: Any) -> list[Device]:
    devices = []
    for item in _items(data, "devices"):
        type_id = item.get("type", item.get("device_type"))
        serial = item.get("device_sn")
        model = item.get("model")
        lost = item.get("lost")
        updated = item.get("last_update_time")
        devices.append(
            Device(
                type_id
                if isinstance(type_id, int) and not isinstance(type_id, bool)
                else None,
                model[:40] if isinstance(model, str) else "",
                serial[-4:] if isinstance(serial, str) else "",
                lost if isinstance(lost, bool) else None,
                updated[:19] if isinstance(updated, str) else "",
            )
        )
    return devices


def parse_energy(data: Any) -> list[DayEnergy]:
    rows = []
    for item in _items(data, "energys"):
        try:
            day = date.fromisoformat(str(item.get("date")))
        except ValueError:
            raise GrowattUnavailable("malformed") from None
        kwh = _number(item.get("energy"))
        if kwh is None or not 0 <= kwh <= MAX_PLAUSIBLE_DAY_KWH:
            raise GrowattUnavailable("implausible")
        rows.append(DayEnergy(day, kwh))
    return rows


def parse_power(data: Any, day: date) -> list[PowerPoint]:
    """Five-minute readings. `None` power (no reading) is skipped, never zero."""
    points: dict[clock_time, PowerPoint] = {}
    for item in _items(data, "powers"):
        text = item.get("time")
        match = (
            re.fullmatch(
                r"(?:([0-9]{4}-[0-9]{2}-[0-9]{2})[ T])?([0-9]{1,2}):([0-9]{2})(?::[0-9]{2})?",
                text.strip(),
            )
            if isinstance(text, str)
            else None
        )
        if match is None:
            raise GrowattUnavailable("malformed")
        try:
            if match[1] and date.fromisoformat(match[1]) != day:
                raise GrowattUnavailable("malformed")
            at = clock_time(int(match[2]), int(match[3]))
        except ValueError:
            raise GrowattUnavailable("malformed") from None
        if item.get("power") is None:
            continue
        watts = _number(item.get("power"))
        if watts is None or not 0 <= watts <= MAX_PLAUSIBLE_POWER_W:
            raise GrowattUnavailable("implausible")
        points[at] = PowerPoint(day, at, watts)
    return sorted(points.values(), key=lambda point: point.at)


REASONS = {
    "credentials-rejected": "Growatt rejected the token. Check or recreate it.",
    "rate-limited": "Growatt asked for fewer requests. Nothing more will be asked for a while.",
    "api-error": "Growatt answered with an error. Nothing more will be asked for a while.",
    "malformed": "Growatt answered in a shape this version does not know.",
    "implausible": "Growatt reported a value that is not plausible; nothing was stored.",
    "timeout": "Growatt did not answer in time.",
    "network": "Growatt could not be reached.",
    "server-error": "Growatt reported a server error.",
    "redirect": "Growatt redirected the request; not followed.",
    "too-large": "The Growatt answer was unexpectedly large.",
    "token-malformed": "The token has an unexpected shape (8 to 200 printable characters).",
    "plant-unknown": "That plant id is not on this account.",
    "plant-choice": "The account has several plants; choose one with --plant-id.",
    "plant-none": "The account has no plants.",
    "server-unknown": "HABIWISE_GROWATT_SERVER must be one of: "
    + ", ".join(SERVERS)
    + ".",
}


CONFIG_REASONS = frozenset(
    {"token-malformed", "server-unknown", "credentials-rejected"}
)


def describe(error: GrowattUnavailable) -> str:
    return REASONS.get(error.reason, f"Growatt data is unavailable ({error.reason}).")


if __name__ == "__main__":
    from habiwise._growatt_cli import main

    raise SystemExit(main())
