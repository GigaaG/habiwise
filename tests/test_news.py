"""News model, RSS adapter, selection and bounded refresh, all on fictional feeds."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from _news_support import (
    NATIONAL,
    NOW,
    REGIONAL,
    Opener,
    feed,
    item,
    source,
    write_sources,
)

from habiwise import news_briefing
from habiwise.news import Article, canonical_url, load_sources, select
from habiwise.rss_news import FeedUnavailable, fetch_feed, parse_feed


def article(
    identifier: str,
    origin: str,
    minutes: int | None,
    url: str | None = None,
    headline: str | None = None,
) -> Article:
    from datetime import datetime

    published = (
        None
        if minutes is None
        else datetime.fromtimestamp(NOW.timestamp() - minutes * 60, NOW.tzinfo)
    )
    return Article(
        identifier,
        origin,
        headline or f"Headline {identifier}",
        url or f"https://n.example/{identifier}",
        published,
    )


# -- configuration --


def test_sources_load_with_defaults_and_overrides(tmp_path: Path) -> None:
    path = write_sources(
        tmp_path / "news.toml",
        '[[sources]]\nid = "belga"\nname = "Belga"\nurl = "https://feeds.example.be/rss"\n'
        'language = "fr"\nregion = "BE"\nscope = "national"\npriority = 2\nmax_age_hours = 12\n'
        '[[sources]]\nid = "town"\nname = "Town"\nurl = "https://town.example/rss"\nenabled = false\n',
    )
    belga, town = load_sources(path)
    assert (belga.language, belga.region, belga.priority, belga.max_age) == (
        "fr",
        "BE",
        2,
        timedelta(hours=12),
    )
    assert belga.introductions is False and town.enabled is False


@pytest.mark.parametrize(
    "fields",
    [
        'url = "http://plain.example/rss"',
        'url = "https://user:pw@feed.example/rss"',
        'url = "https://feed.example/rss"\nid = "Bad Id"',
        'url = "https://feed.example/rss"\nmax_articles = 0',
        'url = "https://feed.example/rss"\nenabled = "yes"',
    ],
)
def test_invalid_sources_are_rejected_without_echoing_values(
    tmp_path: Path, fields: str
) -> None:
    path = write_sources(
        tmp_path / "n.toml", f'[[sources]]\nid = "a"\nname = "A"\n{fields}\n'
    )
    with pytest.raises(ValueError) as error:
        load_sources(path)
    assert "pw" not in str(error.value) and "plain.example" not in str(error.value)


def test_duplicate_ids_and_unreadable_files_are_rejected(tmp_path: Path) -> None:
    entry = '[[sources]]\nid = "a"\nname = "A"\nurl = "https://f.example/r"\n'
    with pytest.raises(ValueError):
        load_sources(write_sources(tmp_path / "d.toml", entry * 2))
    with pytest.raises(ValueError):
        load_sources(write_sources(tmp_path / "b.toml", "not toml ["))


# -- feed parsing --


def test_parse_keeps_only_supplied_fields_and_never_markup() -> None:
    body = feed(
        item(
            "Brug blijft dicht",
            30,
            description="&lt;p&gt;Eerste &lt;em&gt;alinea&lt;/em&gt; &amp;amp; meer.&lt;/p&gt;&lt;p&gt;Het hele artikel.&lt;/p&gt;",
            guid="g-1",
            extra='<enclosure url="https://img.example/a.jpg" type="image/jpeg" length="0"/>',
        ),
        item("Zonder datum", None, description=""),
    )
    plain = parse_feed(body, source())
    assert [a.headline for a in plain] == ["Brug blijft dicht", "Zonder datum"]
    assert plain[0].introduction is None and plain[1].published is None
    assert plain[0].image is not None and plain[0].image.credit is None
    allowed = parse_feed(body, source(introductions=True))
    assert allowed[0].introduction == "Eerste alinea & meer."
    assert allowed[1].introduction is None
    assert (
        allowed[0].id != allowed[1].id
        and allowed[0].id == parse_feed(body, source())[0].id
    )


def test_parse_shortens_long_introductions_at_a_word() -> None:
    long = "woord " * 100
    parsed = parse_feed(
        feed(item("T", 1, description=f"&lt;p&gt;{long}&lt;/p&gt;")),
        source(introductions=True),
    )
    assert parsed[0].introduction is not None
    assert len(parsed[0].introduction) <= 241 and parsed[0].introduction.endswith(
        "woord…"
    )


def test_parse_skips_items_without_a_safe_link_or_headline() -> None:
    body = feed(
        item("Gevaarlijk", 1, link="javascript:alert(1)"),
        item("", 1),
        item("Goed", 1),
    )
    assert [a.headline for a in parse_feed(body, source())] == ["Goed"]


@pytest.mark.parametrize(
    "data",
    [
        b'<!DOCTYPE rss [<!ENTITY a "x">]><rss version="2.0"><channel/></rss>',
        b"<html></html>",
        b"not xml",
        b"<rss>" + b"x" * (1024 * 1024 + 1),
    ],
)
def test_parse_rejects_unsafe_or_foreign_documents(data: bytes) -> None:
    with pytest.raises(FeedUnavailable):
        parse_feed(data, source())


def test_naive_publication_times_are_not_guessed() -> None:
    body = feed(
        "<item><title>T</title><link>https://a.example/1</link><pubDate>Tue, 15 Dec 2026 06:00:00</pubDate></item>"
    )
    assert parse_feed(body, source())[0].published is None


# -- selection --


def test_selection_removes_duplicates_across_sources_and_urls() -> None:
    sources = [source("nat", priority=1), source("reg", priority=2)]
    chosen = select(
        [
            article("1", "reg", 5, url="https://n.example/x?utm_source=feed#top"),
            article("2", "nat", 9, url="https://n.example/x/"),
            article("3", "reg", 8, headline="Zelfde  kop!"),
            article("4", "nat", 7, headline="zelfde kop"),
        ],
        sources,
        NOW,
    )
    assert [a.id for a in chosen] == ["4", "2"]  # higher priority claims duplicates
    assert (
        canonical_url("HTTPS://N.example/x/?utm_a=1&k=v#f") == "https://n.example/x?k=v"
    )


def test_one_busy_source_cannot_fill_the_carousel() -> None:
    sources = [
        source("nat", priority=1, per_source=4),
        source("reg", priority=2, per_source=4),
    ]
    busy = [article(f"n{i}", "nat", i + 1) for i in range(20)]
    quiet = [article("r1", "reg", 600), article("r2", "reg", 900)]
    chosen = select(busy + quiet, sources, NOW)
    assert [a.id for a in chosen] == ["n0", "r1", "n1", "r2", "n2", "n3"]


def test_selection_is_recent_deterministic_and_handles_odd_times() -> None:
    sources = [source("nat", max_age=timedelta(hours=48))]
    items = [
        article("old", "nat", 49 * 60),
        article("future", "nat", -120),
        article("undated", "nat", None),
        article("new", "nat", 10),
    ]
    first = select(items, sources, NOW)
    assert [a.id for a in first] == [
        "new",
        "future",
        "undated",
    ]  # a future time is dropped, not trusted
    assert first[1].published is None
    assert select(list(reversed(items)), sources, NOW) == first
    assert (
        select(items, [replace(sources[0], enabled=False)], NOW) != []
    )  # selection ignores flags
    assert select([article("x", "elsewhere", 1)], sources, NOW) == []


# -- bounded refresh --


def test_refresh_requests_each_enabled_source_once_and_honours_the_interval() -> None:
    sources = [
        source("national", NATIONAL),
        source("regional", REGIONAL),
        source("off", "https://o.example/r", enabled=False),
    ]
    opener = Opener()
    opener.reply(NATIONAL, feed(item("Landelijk", 20)))
    opener.reply(REGIONAL, feed(item("Regionaal", 25)))
    first = news_briefing.refresh(sources, [], NOW, opener=opener)
    assert (first.requested, len(opener.requests), first.problems) == (2, 2, [])
    again = news_briefing.refresh(
        sources, first.records, NOW + timedelta(minutes=29), opener=opener
    )
    assert (again.requested, again.skipped, len(opener.requests)) == (0, 2, 2)
    later = news_briefing.refresh(
        sources, again.records, NOW + timedelta(minutes=30), opener=opener
    )
    assert later.requested == 2
    sent = opener.requests[-1]
    assert sent.get_header("If-none-match") == '"v1"' and sent.get_header(
        "If-modified-since"
    )


def test_a_failed_attempt_also_starts_the_interval_and_keeps_the_last_result() -> None:
    sources = [source("national", NATIONAL)]
    opener = Opener()
    opener.reply(NATIONAL, feed(item("Landelijk", 20)))
    stored = news_briefing.refresh(sources, [], NOW, opener=opener).records
    opener.reply(NATIONAL, 503)
    failed = news_briefing.refresh(
        sources, stored, NOW + timedelta(minutes=40), opener=opener
    )
    assert failed.problems and failed.records[0]["lastRefresh"]["result"] == "http-503"
    assert failed.records[0]["articles"] == stored[0]["articles"]
    assert failed.records[0]["retrievedAt"] == stored[0]["retrievedAt"]
    retry = news_briefing.refresh(
        sources, failed.records, NOW + timedelta(minutes=50), opener=opener
    )
    assert retry.requested == 0  # no automatic retry within 30 minutes of the failure


def test_not_modified_confirms_the_stored_articles_are_current() -> None:
    sources = [source("national", NATIONAL)]
    opener = Opener()
    opener.reply(NATIONAL, feed(item("Landelijk", 20)))
    stored = news_briefing.refresh(sources, [], NOW, opener=opener).records
    opener.reply(NATIONAL, 304)
    later = NOW + timedelta(minutes=45)
    kept = news_briefing.refresh(sources, stored, later, opener=opener).records[0]
    assert (
        kept["lastRefresh"]["result"] == "not-modified"
        and kept["articles"] == stored[0]["articles"]
    )
    assert kept["retrievedAt"] == later.isoformat()


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (301, "redirect"),
        (404, "http-404"),
        (OSError("down"), "network"),
        (b"<x/>", "not-a-feed"),
    ],
)
def test_each_failure_is_reported_as_a_short_code(answer: object, reason: str) -> None:
    opener = Opener()
    opener.reply(NATIONAL, answer)  # type: ignore[arg-type]
    with pytest.raises(FeedUnavailable) as error:
        fetch_feed(source("national", NATIONAL), opener=opener)
    assert error.value.reason == reason


def test_a_changed_feed_address_never_reuses_old_articles() -> None:
    opener = Opener()
    opener.reply(NATIONAL, feed(item("Oud", 20)))
    stored = news_briefing.refresh(
        [source("national", NATIONAL)], [], NOW, opener=opener
    ).records
    moved = news_briefing.reconcile(
        [source("national", "https://other.example/r")], stored
    )
    assert moved[0]["articles"] == [] and moved[0]["lastRefresh"] is None


# -- labelled block --


def _records(minutes_old: dict[str, int]) -> list[dict[str, object]]:
    sources = [
        source("national", NATIONAL, priority=1),
        source("regional", REGIONAL, priority=2),
    ]
    opener = Opener()
    opener.reply(NATIONAL, feed(item("Landelijk één", 20), item("Landelijk twee", 40)))
    opener.reply(REGIONAL, feed(item("Regionaal één", 30)))
    records = news_briefing.refresh(sources, [], NOW, opener=opener).records
    for record in records:
        record["retrievedAt"] = (
            NOW - timedelta(minutes=minutes_old[record["id"]])
        ).isoformat()
    return records


def test_block_labels_real_stale_and_partial_sources() -> None:
    block = news_briefing.build(
        _records({"national": 10, "regional": 180}), NOW, missing="x"
    )
    assert block["provenance"] == "real" and block["partial"] is False
    by_source = {a["source"]: a["provenance"] for a in block["articles"]}
    assert by_source == {"national": "real", "regional": "stale"}
    expired = news_briefing.build(
        _records({"national": 10, "regional": 13 * 60}), NOW, missing="x"
    )
    assert expired["partial"] is True and {
        a["source"] for a in expired["articles"]
    } == {"national"}
    stale = news_briefing.build(
        _records({"national": 90, "regional": 120}), NOW, missing="x"
    )
    assert stale["provenance"] == "stale"


def test_block_is_honestly_unavailable_without_usable_sources() -> None:
    assert news_briefing.build([], NOW, missing="not-configured") == {
        "provenance": "unavailable",
        "reason": "not-configured",
    }
    gone = news_briefing.build(
        _records({"national": 13 * 60, "regional": 13 * 60}), NOW, missing="x"
    )
    assert (gone["provenance"], gone["reason"]) == (
        "unavailable",
        "sources-unavailable",
    ) and "articles" not in gone
    quiet = news_briefing.build(
        _records({"national": 1, "regional": 1}), NOW + timedelta(days=4), missing="x"
    )
    assert quiet["reason"] in ("no-recent-articles", "sources-unavailable")


def test_stored_records_validate_before_use() -> None:
    assert news_briefing.stored_records(
        {"stored": _records({"national": 1, "regional": 1})}
    )
    with pytest.raises(ValueError):
        news_briefing.stored_records({"stored": [{"id": "a"}]})


# -- age limits and photographs --


def test_default_age_limits_follow_the_scope_and_can_be_overridden(
    tmp_path: Path,
) -> None:
    entry = '[[sources]]\nid = "{}"\nname = "N"\nurl = "https://f.example/{}"\n{}\n'
    path = write_sources(
        tmp_path / "age.toml",
        entry.format("a", "a", "")
        + entry.format("b", "b", 'scope = "regional"')
        + entry.format("c", "c", 'scope = "local"')
        + entry.format("d", "d", 'scope = "regional"\nmax_age_hours = 168'),
    )
    ages = [source.max_age for source in load_sources(path)]
    assert ages == [timedelta(hours=h) for h in (24, 48, 48, 168)]


def test_old_articles_are_left_out_rather_than_padding_the_carousel() -> None:
    sources = [
        source("nat", max_age=timedelta(hours=24), priority=1),
        source("reg", max_age=timedelta(hours=48), priority=2),
    ]
    chosen = select(
        [
            article("fresh", "nat", 60),
            article("old-national", "nat", 25 * 60),
            article("regional", "reg", 47 * 60),
            article("old-regional", "reg", 49 * 60),
        ],
        sources,
        NOW,
    )
    assert [a.id for a in chosen] == ["fresh", "regional"]


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _photo_item(title: str, minutes: int, photo: str) -> str:
    return item(
        title,
        minutes,
        extra=f'<enclosure url="{photo}" type="image/png" length="0"/>',
    )


def test_photographs_are_requested_only_when_allowed_once_and_for_shown_articles(
    tmp_path: Path,
) -> None:
    one, two = "https://img.example/1.png", "https://img.example/2.png"
    body = feed(_photo_item("Eerste", 10, one), _photo_item("Tweede", 20, two))
    opener = Opener()
    opener.reply(NATIONAL, body)
    opener.reply(one, PNG)
    opener.reply(two, b"not an image")
    # Not allowed: no photograph request, nothing about images is stored.
    plain = news_briefing.refresh(
        [source("national", NATIONAL)], [], NOW, opener=opener, snapshot_dir=tmp_path
    )
    assert plain.photos == 0 and len(opener.requests) == 1
    assert "imageUrl" not in plain.records[0]["articles"][0]
    # Allowed: one request per shown article; an unusable image falls back, once.
    allowed = [
        source("national", NATIONAL, photos=True, photo_credit="Foto: Voorbeeld")
    ]
    later = NOW + timedelta(minutes=31)
    first = news_briefing.refresh(
        allowed, [], later, opener=opener, snapshot_dir=tmp_path
    )
    assert first.photos == 2
    shown = {a["headline"]: a for a in first.records[0]["articles"]}
    assert (
        shown["Eerste"]["imageFile"].startswith("news/")
        and (tmp_path / shown["Eerste"]["imageFile"]).read_bytes() == PNG
    )
    assert shown["Tweede"]["imageFailed"] and "imageFile" not in shown["Tweede"]
    block = news_briefing.build(first.records, later, missing="x")
    by_headline = {a["headline"]: a for a in block["articles"]}
    assert by_headline["Eerste"]["photo"] == shown["Eerste"]["imageFile"]
    assert (
        by_headline["Eerste"]["photoCredit"] == "Foto: Voorbeeld"
        and "photo" not in by_headline["Tweede"]
    )
    sent = len(opener.requests)
    again = news_briefing.refresh(
        allowed,
        first.records,
        later + timedelta(minutes=31),
        opener=opener,
        snapshot_dir=tmp_path,
    )
    assert again.photos == 0 and len(opener.requests) == sent + 1  # the feed only


def test_disabling_photographs_removes_them_and_missing_files_are_not_shown(
    tmp_path: Path,
) -> None:
    url = "https://img.example/1.png"
    opener = Opener()
    opener.reply(NATIONAL, feed(_photo_item("Eerste", 10, url)))
    opener.reply(url, PNG)
    allowed = [source("national", NATIONAL, photos=True)]
    stored = news_briefing.refresh(
        allowed, [], NOW, opener=opener, snapshot_dir=tmp_path
    ).records
    (file,) = (tmp_path / "news").iterdir()
    file.unlink()
    assert (
        "imageFile"
        not in news_briefing.reconcile(allowed, stored, tmp_path)[0]["articles"][0]
    )
    stored = news_briefing.refresh(
        allowed, [], NOW, opener=opener, snapshot_dir=tmp_path
    ).records
    off = news_briefing.reconcile([source("national", NATIONAL)], stored, tmp_path)
    assert {"imageUrl", "imageFile"}.isdisjoint(off[0]["articles"][0])
    news_briefing.refresh(
        [source("national", NATIONAL)],
        off,
        NOW + timedelta(minutes=31),
        opener=opener,
        snapshot_dir=tmp_path,
    )
    assert list((tmp_path / "news").iterdir()) == []  # unreferenced files are pruned


def test_photograph_requests_are_capped_per_refresh(tmp_path: Path) -> None:
    urls = [f"https://img.example/{i}.png" for i in range(12)]
    opener = Opener()
    opener.reply(
        NATIONAL,
        feed(*[_photo_item(f"Bericht {i}", i + 1, u) for i, u in enumerate(urls)]),
    )
    for u in urls:
        opener.reply(u, PNG)
    allowed = [source("national", NATIONAL, photos=True, per_source=10)]
    result = news_briefing.refresh(
        allowed, [], NOW, opener=opener, snapshot_dir=tmp_path
    )
    assert result.photos == 10 and len(opener.requests) == 11
