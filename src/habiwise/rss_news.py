"""RSS 2.0 adapter for the neutral news model.

One request per call, no redirects, no retries, no article pages. The feed text is
untrusted: DTDs are refused, the size is capped, links must be http(s) and markup in
descriptions is never kept. Publishers' descriptions may hold the complete article;
only the first paragraph is ever read, and only when the source allows introductions.
"""

import hashlib
import html
import re
import xml.etree.ElementTree as ET  # noqa: S405 - DTDs refused, size capped
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from habiwise._provider_http import NoRedirects
from habiwise.news import Article, Image, Source

_TIMEOUT = 10
_MAX_BYTES = 1024 * 1024
_MAX_ITEMS = 50
_MAX_HEADLINE = 300
_MAX_INTRODUCTION = 240
USER_AGENT = "habiwise-news/0.1 (personal household display)"


class FeedUnavailable(Exception):
    """The feed could not be used; `reason` is a short code, never a provider message."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Feed:
    """A fetch outcome. `articles` is None when the feed was not modified."""

    articles: list[Article] | None
    etag: str | None = None
    last_modified: str | None = None


def _name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def _web_address(text: str | None) -> str | None:
    value = (text or "").strip()
    return value if re.fullmatch(r"https?://[^\s<>\"']{1,500}", value) else None


def _introduction(description: str | None) -> str | None:
    """The first paragraph as plain text, shortened at a word. None when empty."""
    markup = html.unescape(description or "")
    match = re.search(r"(?is)<p[^>]*>(.*?)</p>", markup)
    paragraph = _clean(
        re.sub(r"(?s)<[^>]*>", " ", match.group(1) if match else markup[:1000])
    )
    if not paragraph:
        return None
    if len(paragraph) > _MAX_INTRODUCTION:
        cut = paragraph[:_MAX_INTRODUCTION].rsplit(" ", 1)[0].rstrip(",;:.")
        return cut + "…"
    return paragraph


def _image(item: ET.Element) -> Image | None:
    for child in item:
        kind = child.get("type", "image/")
        if _name(child) in ("enclosure", "content", "thumbnail") and kind.startswith(
            "image/"
        ):
            url = _web_address(child.get("url"))
            if url:
                return Image(url=url)
    return None


def _published(text: str | None) -> datetime | None:
    try:
        moment = parsedate_to_datetime((text or "").strip())
    except (TypeError, ValueError, IndexError):
        return None
    return moment if moment.utcoffset() is not None else None


def parse_feed(data: bytes, source: Source) -> list[Article]:
    """Articles in feed order. Raises `FeedUnavailable` for anything but RSS 2.0."""
    if len(data) > _MAX_BYTES or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise FeedUnavailable("unreadable")
    try:
        root = ET.fromstring(data)  # noqa: S314
    except ET.ParseError:
        raise FeedUnavailable("not-a-feed") from None
    channel = root.find("channel")
    if _name(root) != "rss" or channel is None:
        raise FeedUnavailable("not-a-feed")
    articles: list[Article] = []
    for item in channel.findall("item")[:_MAX_ITEMS]:
        fields: dict[str, ET.Element] = {}
        for child in item:
            fields.setdefault(_name(child), child)
        headline = _clean(fields["title"].text if "title" in fields else None)[
            :_MAX_HEADLINE
        ]
        url = _web_address(fields["link"].text if "link" in fields else None)
        if not headline or url is None:
            continue
        guid = _clean(fields["guid"].text) if "guid" in fields else ""
        digest = hashlib.sha256(f"{source.id}\n{guid or url}".encode()).hexdigest()[:12]
        articles.append(
            Article(
                id=digest,
                source=source.id,
                headline=headline,
                url=url,
                published=_published(
                    fields["pubDate"].text if "pubDate" in fields else None
                ),
                introduction=_introduction(
                    fields["description"].text if "description" in fields else None
                )
                if source.introductions
                else None,
                image=_image(item),
            )
        )
    return articles


_MAX_PHOTO_BYTES = 1024 * 1024
_MAGIC = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
)


def _photo_extension(data: bytes) -> str | None:
    """The file extension for a real JPEG, PNG or WebP; the declared type is not trusted."""
    for magic, extension in _MAGIC:
        if data.startswith(magic):
            return extension
    return ".webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def fetch_photo(
    url: str, *, opener: Callable[..., Any] | None = None
) -> tuple[bytes, str]:
    """Download one photograph the feed referenced: https only, no redirects, capped."""
    if not url.startswith("https://"):
        raise FeedUnavailable("not-https")
    headers = {"Accept": "image/jpeg, image/png, image/webp", "User-Agent": USER_AGENT}
    open_url = opener or build_opener(NoRedirects()).open
    try:
        with open_url(Request(url, headers=headers), timeout=_TIMEOUT) as response:
            status = response.status
            data = response.read(_MAX_PHOTO_BYTES + 1)
    except HTTPError as error:
        error.close()
        raise FeedUnavailable(f"http-{error.code}") from None
    except (OSError, HTTPException):
        raise FeedUnavailable("network") from None
    extension = _photo_extension(data)
    if status != 200 or len(data) > _MAX_PHOTO_BYTES or extension is None:
        raise FeedUnavailable("unusable")
    return data, extension


def fetch_feed(
    source: Source,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> Feed:
    """Request the feed once, conditionally when validators are known."""
    headers = {
        "Accept": "application/rss+xml, application/xml, text/xml",
        "Accept-Encoding": "identity",
        "User-Agent": USER_AGENT,
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    open_url = opener or build_opener(NoRedirects()).open
    try:
        with open_url(
            Request(source.url, headers=headers), timeout=_TIMEOUT
        ) as response:
            status = response.status
            data = response.read(_MAX_BYTES + 1)
            new_etag = response.headers.get("ETag")
            new_modified = response.headers.get("Last-Modified")
    except HTTPError as error:
        code = error.code
        error.close()
        if code == 304:
            return Feed(None, etag, last_modified)
        raise FeedUnavailable(
            "redirect" if 300 <= code < 400 else f"http-{code}"
        ) from None
    except (OSError, HTTPException):
        raise FeedUnavailable("network") from None
    if status != 200:
        raise FeedUnavailable(f"http-{status}")
    return Feed(parse_feed(data, source), new_etag, new_modified)
