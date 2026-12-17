"""Provider-neutral news: the article model, local source configuration and selection.

Nothing here knows a publisher or a feed format. An adapter (`rss_news`) turns a
feed into `Article` values; this module checks and keeps the user's sources and
chooses a small, balanced and deterministic set of recent articles from them.

Only what a publisher supplies is kept: headline, link, time, and optionally an
introduction. Nothing is invented, categorised or summarised.
"""

import re
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_SELECTED: Final = 10
"""Articles in the carousel."""
DEFAULT_PER_SOURCE: Final = 4
NATIONAL_MAX_AGE_HOURS: Final = 24
REGIONAL_MAX_AGE_HOURS: Final = 48
"""Age limits by scope: national 24 hours, regional and local 48 hours."""
MAX_SOURCES: Final = 8
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_TRACKING = re.compile(r"(utm_.*|fbclid|gclid|ref|cmp)", re.IGNORECASE)


@dataclass(frozen=True)
class Image:
    """An image reference as the publisher gave it. Never fetched or displayed here."""

    url: str
    credit: str | None = None


@dataclass(frozen=True)
class Article:
    """One article as a publisher announced it."""

    id: str
    source: str
    headline: str
    url: str
    published: datetime | None = None
    introduction: str | None = None
    image: Image | None = None


@dataclass(frozen=True)
class Source:
    """One configured feed. `priority` orders sources (lower first)."""

    id: str
    name: str
    url: str
    language: str = "nl"
    region: str = "NL"
    scope: str = "national"
    priority: int = 1
    enabled: bool = True
    per_source: int = DEFAULT_PER_SOURCE
    max_age: timedelta = timedelta(hours=REGIONAL_MAX_AGE_HOURS)
    introductions: bool = False
    photos: bool = False
    photo_credit: str | None = None
    logo: Path | None = field(default=None, compare=False)


def _text(table: dict[str, object], key: str, default: str | None = None) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError(f"News source: {key} must be a short text.")
    return value.strip()


def _number(
    table: dict[str, object], key: str, default: int, low: int, high: int
) -> int:
    value = table.get(key, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not low <= value <= high
    ):
        raise ValueError(f"News source: {key} must be a whole number {low} to {high}.")
    return value


def _flag(table: dict[str, object], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"News source: {key} must be true or false.")
    return value


def load_sources(path: Path) -> tuple[Source, ...]:
    """Read the private news file. Disabled sources are returned too."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ValueError("The news file cannot be read as TOML.") from None
    entries = data.get("sources")
    if not isinstance(entries, list) or not entries or len(entries) > MAX_SOURCES:
        raise ValueError(f"The news file needs 1 to {MAX_SOURCES} [[sources]] tables.")
    sources: list[Source] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Each [[sources]] entry must be a table.")
        identifier = _text(entry, "id")
        url = _text(entry, "url")
        if _ID.fullmatch(identifier) is None:
            raise ValueError(
                "News source: id uses a-z, 0-9 and '-', up to 32 characters."
            )
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise ValueError("News source: url must be an https address without login.")
        if any(source.id == identifier for source in sources):
            raise ValueError("News source: ids must be unique.")
        logo = entry.get("logo")
        if logo is not None and not isinstance(logo, str):
            raise ValueError("News source: logo must be a file path.")
        scope = _text(entry, "scope", "national")
        sources.append(
            Source(
                id=identifier,
                name=_text(entry, "name"),
                url=url,
                language=_text(entry, "language", "nl"),
                region=_text(entry, "region", "NL"),
                scope=scope,
                priority=_number(entry, "priority", 1, 1, 99),
                enabled=_flag(entry, "enabled", True),
                per_source=_number(
                    entry, "max_articles", DEFAULT_PER_SOURCE, 1, MAX_SELECTED
                ),
                max_age=timedelta(
                    hours=_number(
                        entry,
                        "max_age_hours",
                        NATIONAL_MAX_AGE_HOURS
                        if scope == "national"
                        else REGIONAL_MAX_AGE_HOURS,
                        1,
                        24 * 30,
                    )
                ),
                introductions=_flag(entry, "introductions", False),
                photos=_flag(entry, "photos", False),
                photo_credit=_text(entry, "photo_credit")
                if "photo_credit" in entry
                else None,
                logo=(path.parent / logo) if logo else None,
            )
        )
    return tuple(sources)


# -- selection --


def canonical_url(url: str) -> str:
    """The address without fragment, tracking parameters and trailing slash."""
    parts = urlsplit(url.strip())
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.fullmatch(k)]
    )
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(
        (parts.scheme.lower(), (parts.hostname or "").lower(), path, query, "")
    )


def _headline_key(headline: str) -> str:
    return re.sub(r"\W+", " ", headline.casefold()).strip()


def _age_key(article: Article) -> tuple[int, float]:
    if article.published is None:
        return (1, 0.0)
    return (0, -article.published.timestamp())


def select(
    articles: Iterable[Article],
    sources: Sequence[Source],
    now: datetime,
) -> list[Article]:
    """A balanced, recent, duplicate-free selection, the same for the same input.

    Sources take turns in priority order (then configured order), each offering its
    newest article first, so one busy feed cannot fill the list. An article counts
    as dated only when its time is not in the future; older than the source's
    `max_age` it is left out. Undated articles come after dated ones.
    """
    by_source = {source.id: source for source in sources}
    order = {
        source.id: (source.priority, index) for index, source in enumerate(sources)
    }
    seen_urls: set[str] = set()
    seen_headlines: set[str] = set()
    queues: dict[str, list[Article]] = {}
    fresh: list[Article] = []
    for article in articles:
        source = by_source.get(article.source)
        if source is None:
            continue
        published = article.published
        if published is not None and published > now + timedelta(minutes=10):
            article = replace(article, published=None)
        elif published is not None and now - published > source.max_age:
            continue
        fresh.append(article)
    # Higher-priority sources claim duplicates first.
    fresh.sort(key=lambda a: (order[a.source], _age_key(a), a.id))
    for article in fresh:
        queue = queues.setdefault(article.source, [])
        if len(queue) >= by_source[article.source].per_source:
            continue
        url_key, headline_key = (
            canonical_url(article.url),
            _headline_key(article.headline),
        )
        if url_key in seen_urls or headline_key in seen_headlines:
            continue
        seen_urls.add(url_key)
        seen_headlines.add(headline_key)
        queue.append(article)
    chosen: list[Article] = []
    turn = 0
    ranked = sorted(queues, key=lambda identifier: order[identifier])
    while len(chosen) < MAX_SELECTED and any(len(q) > turn for q in queues.values()):
        for identifier in ranked:
            if len(queues[identifier]) > turn and len(chosen) < MAX_SELECTED:
                chosen.append(queues[identifier][turn])
        turn += 1
    return chosen
