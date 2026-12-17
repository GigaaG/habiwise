"""The news block of the Morning Studio snapshot.

Turns stored feed results into display-neutral data: a balanced selection of
articles with a label for each source (real, stale or unavailable). Nothing is
requested while a block is built; `refresh` makes at most one feed request per
enabled source, and none for a source asked less than 30 minutes ago, whatever
the outcome of that attempt. A failed request keeps the last stored result.

Only headlines, links, times and (when a source allows it) a short introduction are
stored. Images are never fetched or stored; a logo is a local file the user chose.
"""

import base64
import hashlib
import mimetypes
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from habiwise.news import Article, Source, select
from habiwise.rss_news import FeedUnavailable, fetch_feed

MIN_REFRESH_INTERVAL = timedelta(minutes=30)
"""Per source, counted from the last attempt including failed ones."""
FRESH = timedelta(minutes=60)
STALE_LIMIT = timedelta(hours=12)
MAX_LOGO_BYTES = 100 * 1024
_LOGO_TYPES = {"image/png", "image/svg+xml", "image/jpeg", "image/webp"}

type Block = dict[str, Any]


def unavailable(reason: str) -> Block:
    return {"provenance": "unavailable", "reason": reason}


def feed_key(source: Source) -> str:
    """Identifies the feed so that a changed address never reuses old articles."""
    return hashlib.sha256(source.url.encode()).hexdigest()[:12]


def _logo(source: Source) -> str | None:
    """The configured local logo as a data address, or None when unusable."""
    if source.logo is None:
        return None
    kind = mimetypes.guess_type(source.logo.name)[0]
    try:
        content = source.logo.read_bytes()
    except OSError:
        return None
    if kind not in _LOGO_TYPES or not 0 < len(content) <= MAX_LOGO_BYTES:
        return None
    return f"data:{kind};base64,{base64.b64encode(content).decode()}"


def _article_record(article: Article) -> Block:
    record: Block = {
        "id": article.id,
        "headline": article.headline,
        "url": article.url,
        "publishedAt": article.published.astimezone(UTC).isoformat()
        if article.published
        else None,
    }
    if article.introduction:
        record["introduction"] = article.introduction
    return record


def _article(source: str, record: Mapping[str, Any]) -> Article:
    published = record.get("publishedAt")
    return Article(
        id=record["id"],
        source=source,
        headline=record["headline"],
        url=record["url"],
        published=datetime.fromisoformat(published) if published else None,
        introduction=record.get("introduction"),
    )


def _metadata(source: Source) -> Block:
    meta: Block = {
        "id": source.id,
        "name": source.name,
        "language": source.language,
        "region": source.region,
        "scope": source.scope,
        "priority": source.priority,
        "maxArticles": source.per_source,
        "maxAgeHours": int(source.max_age.total_seconds() // 3600),
        "feedKey": feed_key(source),
    }
    logo = _logo(source)
    if logo:
        meta["logo"] = logo
    return meta


def reconcile(
    sources: Sequence[Source], stored: Sequence[Mapping[str, Any]]
) -> list[Block]:
    """Records for the enabled sources, keeping stored articles of the same feed only."""
    previous = {record["id"]: record for record in stored}
    records: list[Block] = []
    for source in sources:
        if not source.enabled:
            continue
        record: Block = {"articles": [], "lastRefresh": None}
        old = previous.get(source.id)
        if old is not None and old.get("feedKey") == feed_key(source):
            record.update(
                {
                    k: old[k]
                    for k in ("articles", "lastRefresh", "retrievedAt")
                    if k in old
                }
            )
        record.update(_metadata(source))
        records.append(record)
    return records


def _next_attempt(record: Mapping[str, Any]) -> datetime | None:
    last = record.get("lastRefresh")
    attempted = last.get("attemptedAt") if last else None
    return (
        datetime.fromisoformat(attempted) + MIN_REFRESH_INTERVAL if attempted else None
    )


@dataclass(frozen=True)
class Refreshed:
    records: list[Block]
    requested: int
    skipped: int
    problems: list[str]


def refresh(
    sources: Sequence[Source],
    stored: Sequence[Mapping[str, Any]],
    now: datetime,
    *,
    opener: Callable[..., Any] | None = None,
) -> Refreshed:
    """At most one request per due source; each source succeeds or fails alone."""
    records = reconcile(sources, stored)
    by_id = {source.id: source for source in sources}
    requested = 0
    skipped = 0
    problems: list[str] = []
    for record in records:
        allowed = _next_attempt(record)
        if allowed is not None and now < allowed:
            skipped += 1
            continue
        last = record.get("lastRefresh") or {}
        attempt: Block = {"attemptedAt": now.astimezone(UTC).isoformat()}
        requested += 1
        try:
            feed = fetch_feed(
                by_id[record["id"]],
                etag=last.get("etag"),
                last_modified=last.get("lastModified"),
                opener=opener,
            )
        except FeedUnavailable as error:
            attempt["result"] = error.reason
            if last.get("etag"):
                attempt["etag"] = last["etag"]
            if last.get("lastModified"):
                attempt["lastModified"] = last["lastModified"]
            problems.append(
                f"{record['name']}: unavailable ({error.reason}); kept the stored result"
            )
        else:
            attempt["result"] = (
                "stored" if feed.articles is not None else "not-modified"
            )
            if feed.etag:
                attempt["etag"] = feed.etag
            if feed.last_modified:
                attempt["lastModified"] = feed.last_modified
            if feed.articles is not None:
                record["articles"] = [_article_record(a) for a in feed.articles]
            if feed.articles is not None or record.get("retrievedAt"):
                record["retrievedAt"] = now.astimezone(UTC).isoformat()
        record["lastRefresh"] = attempt
    return Refreshed(records, requested, skipped, problems)


def _source_status(record: Mapping[str, Any], now: datetime) -> Block:
    status: Block = {
        key: record[key]
        for key in ("id", "name", "language", "region", "scope", "priority", "logo")
        if key in record
    }
    last = record.get("lastRefresh")
    problem = (
        last["result"]
        if last and last["result"] not in ("stored", "not-modified")
        else None
    )
    if problem:
        status["problem"] = problem
    retrieved = record.get("retrievedAt")
    if not retrieved:
        return {
            **status,
            "provenance": "unavailable",
            "reason": problem or "not-refreshed",
        }
    age = now - datetime.fromisoformat(retrieved)
    if age < timedelta(minutes=-2):
        return {**status, "provenance": "unavailable", "reason": "clock"}
    status["retrievedAt"] = retrieved
    if age > STALE_LIMIT:
        return {**status, "provenance": "unavailable", "reason": "expired"}
    return {**status, "provenance": "real" if age <= FRESH else "stale"}


def build(
    records: Sequence[Mapping[str, Any]], now: datetime, *, missing: str
) -> Block:
    """Label each source real, stale or unavailable at `now` and select articles."""
    if not records:
        return unavailable(missing)
    statuses = [_source_status(record, now) for record in records]
    config = [
        Source(
            id=r["id"],
            name=r["name"],
            url="",
            priority=r["priority"],
            per_source=r["maxArticles"],
            max_age=timedelta(hours=r["maxAgeHours"]),
        )
        for r in records
    ]
    usable = {
        s["id"]: s["provenance"] for s in statuses if s["provenance"] != "unavailable"
    }
    articles = [
        _article(r["id"], a)
        for r in records
        if r["id"] in usable
        for a in r["articles"]
    ]
    chosen = select(articles, config, now)
    block: Block = {
        "freshMinutes": int(FRESH.total_seconds() // 60),
        "staleMinutes": int(STALE_LIMIT.total_seconds() // 60),
        "sources": statuses,
    }
    if not usable:
        return {**block, "provenance": "unavailable", "reason": "sources-unavailable"}
    if not chosen:
        return {**block, "provenance": "unavailable", "reason": "no-recent-articles"}
    block["provenance"] = "real" if "real" in usable.values() else "stale"
    block["partial"] = len(usable) < len(statuses)
    block["articles"] = [
        {**_article_record(a), "source": a.source, "provenance": usable[a.source]}
        for a in chosen
    ]
    return block


def stored_records(block: object) -> list[Block]:
    """The source records of a stored snapshot block; raises ValueError when damaged."""
    if not isinstance(block, dict):
        raise ValueError("news block")
    records = block.get("stored")
    if records is None:
        return []
    if not isinstance(records, list):
        raise ValueError("news block")
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("news record")
        for key in ("id", "name", "feedKey"):
            if not isinstance(record.get(key), str):
                raise ValueError("news record")
        for key in ("priority", "maxArticles", "maxAgeHours"):
            if not isinstance(record.get(key), int):
                raise ValueError("news record")
        for article in record.get("articles", []):
            _article(record["id"], article)
        if record.get("retrievedAt"):
            datetime.fromisoformat(record["retrievedAt"])
        _next_attempt(record)
    return records
