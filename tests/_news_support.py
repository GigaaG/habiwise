"""Fictional feeds and a fake opener for the news tests."""

from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

from habiwise.news import Source

NOW = datetime(2026, 12, 15, 7, 0, tzinfo=UTC)
NATIONAL = "https://feeds.example.org/national.xml"
REGIONAL = "https://feeds.example.org/regional.xml"


def item(
    title: str,
    minutes_ago: int | None,
    *,
    link: str | None = None,
    description: str = "",
    guid: str | None = None,
    extra: str = "",
) -> str:
    link = link or "https://news.example.org/a/" + title.lower().replace(" ", "-")
    when = ""
    if minutes_ago is not None:
        moment = datetime.fromtimestamp(NOW.timestamp() - minutes_ago * 60, UTC)
        when = f"<pubDate>{format_datetime(moment)}</pubDate>"
    identity = f"<guid>{guid}</guid>" if guid else ""
    return (
        f"<item><title>{title}</title><link>{link}</link>{identity}{when}"
        f"<description>{description}</description>{extra}</item>"
    )


def feed(*items: str) -> bytes:
    body = "".join(items)
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Example</title>'
        f"{body}</channel></rss>"
    ).encode()


def source(identifier: str = "national", url: str = NATIONAL, **fields: Any) -> Source:
    fields.setdefault("name", identifier.title())
    return Source(id=identifier, url=url, **fields)


class _Response:
    def __init__(self, status: int, data: bytes, headers: dict[str, str]) -> None:
        self.status = status
        self._data = data
        self.headers = headers

    def read(self, limit: int = -1) -> bytes:
        return self._data[: limit if limit >= 0 else None]

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class Opener:
    """Answers per URL with a body, a status code or an exception; records requests."""

    def __init__(self, **by_url: bytes | int | Exception) -> None:
        self.answers: dict[str, bytes | int | Exception] = {}
        self.answers.update({url.replace("_", "."): v for url, v in by_url.items()})
        self.requests: list[Any] = []

    def reply(self, url: str, answer: bytes | int | Exception) -> None:
        self.answers[url] = answer

    def __call__(self, request: Any, timeout: float) -> _Response:
        self.requests.append(request)
        answer = self.answers[request.full_url]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            raise HTTPError(request.full_url, answer, "x", {}, None)  # type: ignore[arg-type]
        return _Response(
            200,
            answer,
            {"ETag": '"v1"', "Last-Modified": "Tue, 15 Dec 2026 06:00:00 GMT"},
        )


def write_sources(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path
