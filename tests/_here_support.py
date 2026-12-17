"""Fictional HERE responses and a fake transport shared by the commute tests."""

import io
import json
from datetime import datetime
from email.message import Message
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from habiwise.here_routing import encode_polyline

KEY = "dummy-here-key-for-regression"
ORIGIN, DESTINATION, WAYPOINT = "52.01,5.01", "52.09,5.09", "52.05,5.04"
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))

# A fictional route running north-east.
ROUTE = [(52.0 + i * 0.001, 5.0 + i * 0.001) for i in range(20)]
SECTION: dict[str, Any] = {
    "summary": {
        "duration": 900,
        "baseDuration": 700,
        "typicalDuration": 800,
        "length": 20000,
    },
    "polyline": encode_polyline(ROUTE),
    "spans": [
        {
            "offset": 0,
            "length": 6000,
            "routeNumbers": [{"value": "A99", "direction": "north"}],
            "names": [{"value": "Fictional laan"}],
            "dynamicSpeedInfo": {"jamFactor": 5.0},
        },
        {
            "offset": 8,
            "length": 14000,
            "routeNumbers": [{"value": "N99"}],
            "dynamicSpeedInfo": {"jamFactor": 1.0},
        },
    ],
    "incidents": [
        {"type": "accident", "criticality": "major", "description": "SECRET"}
    ],
}
ROUTES: dict[str, Any] = {
    "routes": [
        {"sections": [SECTION], "routeLabels": [{"name": {"value": "Fictional laan"}}]}
    ]
}


def commute_file(tmp_path: Path, *, via: bool) -> Path:
    path = tmp_path / "commute.local.toml"
    lines = [f'origin = "{ORIGIN}"', f'destination = "{DESTINATION}"']
    if via:
        lines.append(f'via = ["{WAYPOINT}"]')
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


class Response(io.BytesIO):
    def __init__(self, body: object, status: int = 200) -> None:
        super().__init__(json.dumps(body).encode())
        self.status = status
        self.headers = Message()
        self.headers["Cache-Control"] = "max-age=0"
        self.headers["X-Unrelated"] = "ignored"

    def __enter__(self) -> "Response":
        return self


class Opener:
    """Answers every request with `reply`, or raises it when it is an exception."""

    def __init__(self, reply: Any = ROUTES) -> None:
        self.urls: list[str] = []
        self.reply = reply

    def __call__(self, request: Any, timeout: float) -> Any:
        self.urls.append(request.full_url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return Response(self.reply)
