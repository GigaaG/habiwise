"""Fictional Growatt V1 answers and a scripted opener for the Growatt tests."""

import json
from collections.abc import Callable
from datetime import date
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

TOKEN = "fictional-growatt-token-0001"
PLANT = "9001"
SERIAL = "FICT0000AB12"


class Response:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.status = status
        self._body = body

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, limit: int = -1) -> bytes:
        return self._body if limit < 0 else self._body[:limit]


def ok(data: Any) -> bytes:
    return json.dumps({"error_code": 0, "error_msg": "", "data": data}).encode()


def plants(count: int = 1) -> bytes:
    return ok(
        {
            "count": count,
            "plants": [
                {"plant_id": int(PLANT) + i, "name": f"Fictional roof {i}"}
                for i in range(count)
            ],
        }
    )


def devices() -> bytes:
    return ok(
        {
            "count": 1,
            "devices": [
                {
                    "device_sn": SERIAL,
                    "model": "A0B0D0T0PFU1M3S4",
                    "type": 7,
                    "lost": False,
                    "last_update_time": "2026-06-21 11:03:52",
                }
            ],
        }
    )


def energy(*days: tuple[str, str]) -> bytes:
    return ok(
        {"count": len(days), "energys": [{"date": d, "energy": e} for d, e in days]}
    )


def power(day: str, hours: dict[int, float], *, step: int = 5) -> bytes:
    rows = [
        {"time": f"{day} {hour:02d}:{minute:02d}", "power": watts}
        for hour, watts in hours.items()
        for minute in range(0, 60, step)
    ]
    return ok({"count": len(rows), "powers": rows})


class Opener:
    """Answers by endpoint; records every request. Never touches the network."""

    def __init__(self, **answers: bytes | Callable[[dict[str, str]], bytes]) -> None:
        self.answers = {name.replace("__", "/"): v for name, v in answers.items()}
        self.requests: list[tuple[str, str, dict[str, str], dict[str, str]]] = []
        self.error: HTTPError | None = None

    def __call__(self, request: Any, timeout: float) -> Response:
        parts = urlsplit(request.full_url)
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        endpoint = parts.path.removeprefix("/v1/")
        headers = {k.lower(): v for k, v in request.header_items()}
        self.requests.append((request.get_method(), endpoint, params, headers))
        if self.error is not None:
            raise self.error
        answer = self.answers[endpoint]
        return Response(answer(params) if callable(answer) else answer)

    def endpoints(self) -> list[str]:
        return [endpoint for _, endpoint, _, _ in self.requests]


def http_error(code: int, headers: dict[str, str] | None = None) -> HTTPError:
    from email.message import Message

    message = Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return HTTPError("https://openapi.growatt.com/v1/x", code, "x", message, None)


def day(text: str) -> date:
    return date.fromisoformat(text)
