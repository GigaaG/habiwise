"""Bounded, one-time look at news feeds: one request per feed, nothing saved.

    uv run --locked python scripts/news_discovery.py news.local.toml

Prints per feed: status, validators, size, item count, the fields an item carries,
the newest and oldest publication time and how many descriptions look like full
articles. It sends one request per enabled source from the given news file and
stores nothing. No article pages are requested.
"""

import sys
import xml.etree.ElementTree as ET  # noqa: S405
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, build_opener

from habiwise._provider_http import NoRedirects
from habiwise.news import load_sources
from habiwise.rss_news import USER_AGENT, parse_feed


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: news_discovery.py NEWS.toml", file=sys.stderr)
        return 2
    opener = build_opener(NoRedirects())
    status = 0
    for source in load_sources(Path(argv[1])):
        if not source.enabled:
            continue
        print(f"== {source.id} ({source.name})")
        try:
            with opener.open(
                Request(source.url, headers={"User-Agent": USER_AGENT}), timeout=10
            ) as response:
                data = response.read(1024 * 1024 + 1)
                headers = {k.lower(): v for k, v in response.headers.items()}
                print(
                    f"status {response.status}, {len(data)} bytes, type {headers.get('content-type')}"
                )
                print(
                    "validators:",
                    {
                        k: headers.get(k)
                        for k in ("etag", "last-modified", "cache-control")
                    },
                )
        except Exception as error:  # noqa: BLE001 - report the class only
            print(f"request failed: {type(error).__name__}")
            status = 1
            continue
        try:
            items = ET.fromstring(data).findall("./channel/item")  # noqa: S314
            fields = Counter(
                child.tag.rsplit("}", 1)[-1] for item in items for child in item
            )
            full = sum(len(item.findtext("description") or "") > 1500 for item in items)
            articles = parse_feed(data, source)
        except Exception as error:  # noqa: BLE001
            print(f"not usable: {type(error).__name__}")
            status = 1
            continue
        times = sorted(a.published for a in articles if a.published)
        print(f"items {len(items)}, usable {len(articles)}, fields {dict(fields)}")
        print(f"descriptions over 1500 characters (likely full articles): {full}")
        if times:
            print(
                f"newest {times[-1].astimezone(UTC):%Y-%m-%d %H:%M}Z, oldest {times[0].astimezone(UTC):%Y-%m-%d %H:%M}Z, now {datetime.now(UTC):%Y-%m-%d %H:%M}Z"
            )
    return status


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
