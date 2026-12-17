"""The news block in the Morning Studio snapshot: opt-in requests, honest states."""

import json
import socket
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from _news_support import NATIONAL, NOW, REGIONAL, Opener, feed, item, write_sources

from habiwise.morning_studio import main

PREFIX = "window.HABIWISE_LIVE = "
HOME = '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
SOURCES = (
    '[[sources]]\nid = "national"\nname = "Landelijk"\nurl = "{}"\npriority = 1\n'
    '[[sources]]\nid = "regional"\nname = "Regio"\nurl = "{}"\nscope = "regional"\n'
    'priority = 2\nlogo = "regio.svg"\n'
).format(NATIONAL, REGIONAL)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME, encoding="utf-8")
    (tmp_path / "regio.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8"
    )
    return config, write_sources(tmp_path / "news.local.toml", SOURCES)


def snapshot(directory: Path) -> dict[str, Any]:
    text = (directory / "live.local.js").read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text[len(PREFIX) : -2])
    return loaded


def run(
    directory: Path,
    config: Path,
    *args: str,
    opener: Opener | None = None,
    minutes: int = 0,
) -> int:
    return main(
        [str(config), "--output-dir", str(directory), *args],
        now=NOW + timedelta(minutes=minutes),
        news_opener=opener,
    )


def opener() -> Opener:
    result = Opener()
    result.reply(
        NATIONAL,
        feed(
            item(
                "Landelijk bericht",
                20,
                description="&lt;p&gt;Volledige tekst&lt;/p&gt;",
            )
        ),
    )
    result.reply(REGIONAL, feed(item("Regionaal bericht", 30)))
    return result


def test_without_news_options_nothing_is_requested_and_news_is_not_configured(
    tmp_path: Path, files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("network"))
    assert run(tmp_path, files[0]) == 0
    assert snapshot(tmp_path)["news"] == {
        "provenance": "unavailable",
        "reason": "not-configured",
    }


def test_refresh_requires_a_news_file(tmp_path: Path, files: tuple[Path, Path]) -> None:
    assert run(tmp_path, files[0], "--refresh-news") == 2


def test_refresh_stores_headlines_links_and_a_local_logo_but_no_text_or_images(
    tmp_path: Path, files: tuple[Path, Path]
) -> None:
    served = opener()
    assert (
        run(
            tmp_path, files[0], "--news", str(files[1]), "--refresh-news", opener=served
        )
        == 0
    )
    assert len(served.requests) == 2
    news = snapshot(tmp_path)["news"]
    assert news["provenance"] == "real" and news["partial"] is False
    assert {a["headline"] for a in news["articles"]} == {
        "Landelijk bericht",
        "Regionaal bericht",
    }
    assert all("introduction" not in a and "image" not in a for a in news["articles"])
    logos = {s["id"]: s.get("logo") for s in news["sources"]}
    assert logos["national"] is None and logos["regional"].startswith(
        "data:image/svg+xml;base64,"
    )
    assert "Volledige tekst" not in (tmp_path / "live.local.js").read_text(
        encoding="utf-8"
    )


def test_later_runs_reuse_stored_news_and_age_it_honestly_without_requests(
    tmp_path: Path, files: tuple[Path, Path]
) -> None:
    served = opener()
    run(tmp_path, files[0], "--news", str(files[1]), "--refresh-news", opener=served)
    run(
        tmp_path,
        files[0],
        "--refresh-news",
        "--news",
        str(files[1]),
        opener=served,
        minutes=10,
    )
    assert len(served.requests) == 2  # inside 30 minutes: no new requests
    run(tmp_path, files[0], opener=served, minutes=90)  # no news options at all
    stale = snapshot(tmp_path)["news"]
    assert stale["provenance"] == "stale" and len(served.requests) == 2
    run(tmp_path, files[0], opener=served, minutes=13 * 60)
    gone = snapshot(tmp_path)["news"]
    assert (gone["provenance"], gone["reason"]) == (
        "unavailable",
        "sources-unavailable",
    )


def test_one_failing_source_is_partial_and_all_failing_is_unavailable(
    tmp_path: Path, files: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    served = opener()
    served.reply(REGIONAL, 500)
    assert (
        run(
            tmp_path, files[0], "--news", str(files[1]), "--refresh-news", opener=served
        )
        == 1
    )
    news = snapshot(tmp_path)["news"]
    assert news["provenance"] == "real" and news["partial"] is True
    assert "Regio: unavailable (http-500)" in capsys.readouterr().err
    broken = Opener()
    broken.reply(NATIONAL, 503)
    broken.reply(REGIONAL, 503)
    other = tmp_path / "other"
    assert (
        run(other, files[0], "--news", str(files[1]), "--refresh-news", opener=broken)
        == 1
    )
    news = snapshot(other)["news"]
    assert (news["provenance"], news["reason"]) == (
        "unavailable",
        "sources-unavailable",
    )
    assert {s["problem"] for s in news["sources"]} == {"http-503"}


def test_a_damaged_stored_news_block_is_never_overwritten(
    tmp_path: Path, files: tuple[Path, Path]
) -> None:
    run(tmp_path, files[0], "--news", str(files[1]), "--refresh-news", opener=opener())
    document = json.loads((tmp_path / "live.local.json").read_text(encoding="utf-8"))
    document["news"]["stored"] = [{"id": 3}]
    (tmp_path / "live.local.json").write_text(json.dumps(document), encoding="utf-8")
    before = (tmp_path / "live.local.json").read_text(encoding="utf-8")
    assert run(tmp_path, files[0]) == 2
    assert (tmp_path / "live.local.json").read_text(encoding="utf-8") == before


def test_photographs_reach_the_snapshot_only_for_sources_that_allow_them(
    tmp_path: Path, files: tuple[Path, Path]
) -> None:
    photo = "https://img.example/1.png"
    served = Opener()
    served.reply(
        NATIONAL,
        feed(
            item(
                "Met foto",
                5,
                extra=f'<enclosure url="{photo}" type="image/png" length="0"/>',
            )
        ),
    )
    served.reply(photo, b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    served.reply(
        REGIONAL,
        feed(
            item(
                "Zonder toestemming",
                6,
                extra=f'<enclosure url="{photo}" type="image/png" length="0"/>',
            )
        ),
    )
    config = (
        files[1]
        .read_text(encoding="utf-8")
        .replace(
            "priority = 1\n",
            'priority = 1\nphotos = true\nphoto_credit = "Foto: Voorbeeld"\n',
            1,
        )
    )
    files[1].write_text(config, encoding="utf-8")
    assert (
        run(
            tmp_path, files[0], "--news", str(files[1]), "--refresh-news", opener=served
        )
        == 0
    )
    articles = {a["headline"]: a for a in snapshot(tmp_path)["news"]["articles"]}
    assert articles["Met foto"]["photo"].startswith("news/")
    assert (tmp_path / articles["Met foto"]["photo"]).is_file()
    assert "photo" not in articles["Zonder toestemming"]
    assert [r.full_url for r in served.requests].count(photo) == 1
