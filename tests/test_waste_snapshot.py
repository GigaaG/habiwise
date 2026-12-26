"""The waste block in the Morning Studio snapshot: opt-in requests, honest states."""

import json
import socket
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from habiwise.home import DutchAddress
from habiwise.hvc import ServiceUnavailable
from habiwise.morning_studio import main
from habiwise.waste import WasteCollection, WasteSchedule

PREFIX = "window.HABIWISE_LIVE = "
HOME = '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
ADDRESS = '[home.address]\npostal_code = "1234ZX"\nhouse_number = 27\n'
NOW = datetime(2026, 12, 26, 11, 0, tzinfo=UTC)


def schedule() -> WasteSchedule:
    return WasteSchedule(
        (
            WasteCollection(date(2026, 12, 29), "GFT", "hvc", "2"),
            WasteCollection(date(2026, 12, 29), "Papier en karton", "hvc", "5"),
            WasteCollection(date(2027, 1, 5), "Restafval", "hvc", "3"),
        ),
        date(2026, 12, 31),
    )


class Fetcher:
    def __init__(self, *results: WasteSchedule | Exception) -> None:
        self.results = list(results)
        self.calls: list[DutchAddress] = []

    def __call__(self, address: DutchAddress, today: date) -> WasteSchedule:
        self.calls.append(address)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def write_config(directory: Path, body: str = ADDRESS) -> Path:
    config = directory / "household.local.toml"
    config.write_text(HOME + body, encoding="utf-8")
    return config


def snapshot(directory: Path) -> dict[str, Any]:
    text = (directory / "live.local.js").read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text[len(PREFIX) : -2])
    return loaded


def run(
    directory: Path,
    config: Path,
    *args: str,
    fetch: Fetcher,
    hours: float = 0,
    minutes_later: int = 0,
) -> int:
    return main(
        [str(config), "--output-dir", str(directory), *args],
        now=NOW + timedelta(hours=hours, minutes=minutes_later),
        waste_fetch=fetch,
    )


def test_nothing_is_requested_and_waste_is_not_configured_without_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("network"))
    fetch = Fetcher()
    assert run(tmp_path, write_config(tmp_path), fetch=fetch) == 0
    assert fetch.calls == []
    assert snapshot(tmp_path)["waste"] == {
        "provenance": "unavailable",
        "reason": "not-configured",
    }


def test_refresh_stores_the_calendar_and_later_runs_use_it_without_requests(
    tmp_path: Path,
) -> None:
    config = write_config(tmp_path)
    fetch = Fetcher(schedule())
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch) == 0
    assert len(fetch.calls) == 1
    block = snapshot(tmp_path)["waste"]
    assert block["provenance"] == "real"
    assert [d["date"] for d in block["days"]] == ["2026-12-29", "2027-01-05"]
    assert block["endsSoon"] is True and block["coveredUntil"] == "2026-12-31"

    # A plain run, hours later, shows the stored calendar and asks for nothing.
    assert run(tmp_path, config, fetch=fetch, hours=5) == 0
    assert len(fetch.calls) == 1
    assert snapshot(tmp_path)["waste"]["days"] == block["days"]

    # The cooldown also holds when the flag is given again.
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch, hours=11) == 0
    assert len(fetch.calls) == 1


def test_a_failed_first_attempt_is_unreachable_and_retried_after_two_hours(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    fetch = Fetcher(ServiceUnavailable("calendar for 2026"), schedule())
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch) == 1
    assert "HVC calendar for 2026 is unavailable" in capsys.readouterr().err
    assert snapshot(tmp_path)["waste"]["reason"] == "unreachable"
    # A later run without the flag still says so, instead of "not refreshed yet".
    assert run(tmp_path, config, fetch=fetch, minutes_later=30) == 0
    assert snapshot(tmp_path)["waste"]["reason"] == "unreachable"
    run(tmp_path, config, "--refresh-waste", fetch=fetch, hours=1)
    assert len(fetch.calls) == 1
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch, hours=2) == 0
    assert snapshot(tmp_path)["waste"]["provenance"] == "real"


def test_a_failure_keeps_the_stored_calendar_on_screen(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    fetch = Fetcher(schedule(), ServiceUnavailable("calendar for 2026"))
    run(tmp_path, config, "--refresh-waste", fetch=fetch)
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch, hours=13) == 1
    block = snapshot(tmp_path)["waste"]
    assert block["provenance"] == "real" and len(block["days"]) == 2
    assert block["lastRefresh"]["result"] == "error"


def test_another_home_never_inherits_the_stored_calendar(tmp_path: Path) -> None:
    fetch = Fetcher(schedule())
    run(tmp_path, write_config(tmp_path), "--refresh-waste", fetch=fetch)
    moved = write_config(
        tmp_path, '[home.address]\npostal_code = "9999AB"\nhouse_number = 1\n'
    )
    assert run(tmp_path, moved, fetch=fetch, hours=1) == 0
    block = snapshot(tmp_path)["waste"]
    assert (block["provenance"], block["reason"]) == ("unavailable", "home-changed")


@pytest.mark.parametrize(
    "header",
    [
        HOME,  # a Dutch home without an address
        '[home]\ncountry_code = "BE"\ntimezone = "Europe/Brussels"\n' + ADDRESS,
    ],
    ids=["no-address", "not-dutch"],
)
def test_refresh_needs_a_dutch_home_address(tmp_path: Path, header: str) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(header, encoding="utf-8")
    fetch = Fetcher()
    assert run(tmp_path, config, "--refresh-waste", fetch=fetch) == 2
    assert fetch.calls == []


def test_the_snapshot_never_contains_the_address(tmp_path: Path) -> None:
    run(tmp_path, write_config(tmp_path), "--refresh-waste", fetch=Fetcher(schedule()))
    text = (tmp_path / "live.local.js").read_text(encoding="utf-8")
    assert "1234ZX" not in text and "1234" not in text


def test_every_bin_kind_has_its_own_symbol_and_colour_in_the_studio() -> None:
    """The kind shows by shape and colour; an unknown kind keeps the plain bin."""
    from pathlib import Path

    from habiwise.waste import KINDS

    studio = Path(__file__).parent.parent / "prototypes" / "morning-studio"
    symbols = (studio / "js" / "symbols.js").read_text(encoding="utf-8")
    styles = (studio / "styles" / "studio.css").read_text(encoding="utf-8")
    for kind in KINDS:
        assert f'"waste-{kind}"' in symbols, kind
        assert f".bin-{kind} " in styles, kind
    # Only the plain bin may be shared (residual and unknown streams); the others differ.
    assert 'waste-gft": { sf: "leaf.fill"' in symbols
    assert 'waste-paper": { sf: "shippingbox.fill"' in symbols
    assert 'waste-packaging": { sf: "waterbottle.fill"' in symbols
    assert 'waste-rest": { sf: "bag.fill"' in symbols
