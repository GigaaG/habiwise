"""Growatt V1 adapter and local store, with fictional answers and no network."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from _growatt_support import (
    PLANT,
    SERIAL,
    TOKEN,
    Opener,
    devices,
    energy,
    http_error,
    ok,
    plants,
    power,
)

from habiwise import growatt, growatt_store
from habiwise.growatt import GrowattClient, GrowattUnavailable
from habiwise.growatt_store import StoreError

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 6, 21, 10, 10, tzinfo=UTC)  # 12:10 local


def client(opener: Opener, slept: list[float] | None = None) -> GrowattClient:
    sleeps = slept if slept is not None else []
    ticks = iter(range(0, 10_000, 1))
    return GrowattClient(
        TOKEN,
        opener=opener,
        sleep=sleeps.append,
        monotonic=lambda: float(next(ticks)) / 10,
    )


# -- adapter ----------------------------------------------------------------------


def test_requests_are_read_only_authenticated_by_header_and_spaced() -> None:
    opener = Opener(plant__list=plants(), device__list=devices())
    slept: list[float] = []
    api = client(opener, slept)
    assert [p.plant_id for p in api.plants()] == [PLANT]
    assert api.devices(PLANT)[0].serial_tail == SERIAL[-4:]
    assert {method for method, *_ in opener.requests} == {"GET"}
    assert all(h["token"] == TOKEN for *_, h in opener.requests)
    assert all(TOKEN not in endpoint for endpoint in opener.endpoints())
    assert all(TOKEN not in str(params) for _, _, params, _ in opener.requests)
    assert slept and slept[0] > 0  # the second request waited


def test_numeric_text_is_read_and_a_missing_power_reading_is_not_zero() -> None:
    body = ok(
        {
            "powers": [
                {"time": "2026-06-21 09:05", "power": "1250.5"},
                {"time": "09:10", "power": None},
                {"time": "09:00:00", "power": 0},
            ]
        }
    )
    points = growatt.parse_power(json.loads(body)["data"], date(2026, 6, 21))
    assert [(p.at.strftime("%H:%M"), p.watts) for p in points] == [
        ("09:00", 0.0),
        ("09:05", 1250.5),
    ]


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"powers": [{"time": "2026-06-20 09:05", "power": 5}]}, "malformed"),
        ({"powers": [{"time": "later", "power": 5}]}, "malformed"),
        ({"powers": [{"time": "09:05", "power": -4}]}, "implausible"),
        ({"powers": [{"time": "09:05", "power": "NaN"}]}, "implausible"),
        ({"powers": "none"}, "malformed"),
    ],
)
def test_unexpected_answers_are_refused_not_guessed(data: object, reason: str) -> None:
    with pytest.raises(GrowattUnavailable) as caught:
        growatt.parse_power(data, date(2026, 6, 21))
    assert caught.value.reason == reason


def test_implausible_daily_energy_is_refused() -> None:
    with pytest.raises(GrowattUnavailable):
        growatt.parse_energy({"energys": [{"date": "2026-06-21", "energy": "1e9"}]})


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (http_error(401), "credentials-rejected"),
        (http_error(429, {"Retry-After": "120"}), "rate-limited"),
        (http_error(503), "server-error"),
        (http_error(302), "redirect"),
    ],
)
def test_http_errors_stop_without_a_retry(error: object, reason: str) -> None:
    opener = Opener(plant__list=plants())
    opener.error = error  # type: ignore[assignment]
    with pytest.raises(GrowattUnavailable) as caught:
        client(opener).plants()
    assert caught.value.reason == reason
    assert len(opener.requests) == 1
    assert TOKEN not in growatt.describe(caught.value)


def test_api_level_errors_never_echo_provider_text() -> None:
    frequent = json.dumps({"error_code": 10012, "error_msg": "error_frequently_access"})
    other = json.dumps({"error_code": 10001, "error_msg": f"boom {TOKEN}"})
    for text, reason in ((frequent, "rate-limited"), (other, "api-error")):
        opener = Opener(plant__list=text.encode())
        with pytest.raises(GrowattUnavailable) as caught:
            client(opener).plants()
        assert caught.value.reason == reason
        assert TOKEN not in growatt.describe(caught.value)


def test_the_token_goes_only_to_known_growatt_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(GrowattUnavailable) as caught:
        GrowattClient(TOKEN, "example.invalid")
    assert caught.value.reason == "server-unknown"
    monkeypatch.setenv(growatt.SERVER_ENV, "example.invalid")
    with pytest.raises(GrowattUnavailable):
        growatt.configured_server()


def test_the_token_is_loaded_from_the_credential_file_and_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from habiwise import _credentials

    path = tmp_path / ".local.env"
    path.write_text(f"{growatt.TOKEN_ENV}={TOKEN}\n", encoding="utf-8")
    monkeypatch.delenv(growatt.TOKEN_ENV, raising=False)
    assert growatt.load_token(path) == TOKEN
    assert _credentials.REDACTED in _credentials.redact(f"x {TOKEN} y")
    monkeypatch.setenv(growatt.TOKEN_ENV, "short")
    with pytest.raises(GrowattUnavailable):
        growatt.load_token(path)


def test_energy_requests_are_limited_to_seven_days() -> None:
    api = client(Opener(plant__energy=energy()))
    with pytest.raises(ValueError):
        api.energy(PLANT, date(2026, 6, 1), date(2026, 6, 8))


# -- store and fetch policy ---------------------------------------------------------


def _answers(today_hours: dict[int, float] | None = None) -> Opener:
    hours = today_hours or {8: 1000.0, 9: 1000.0}
    return Opener(
        plant__list=plants(),
        plant__energy=lambda p: energy(
            ("2026-06-19", "9.1"), ("2026-06-20", "10.2"), ("2026-06-21", "3.3")
        ),
        plant__power=lambda p: power(p["date"], hours),
    )


def test_a_first_fetch_stores_energy_and_every_power_curve(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    opener = _answers()
    report = growatt_store.fetch(client(opener), store, NOW, AMSTERDAM)
    assert (report.requests, report.energy_days, report.power_days) == (5, 3, 3)
    stored = growatt_store.read(store)
    assert stored.energy_kwh[date(2026, 6, 21)] == 3.3
    assert len(stored.power_w[date(2026, 6, 21)]) == 24  # two hours of 5-minute points
    assert opener.endpoints().count("plant/energy") == 1


def test_nothing_is_requested_again_within_five_minutes(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    growatt_store.fetch(client(_answers()), store, NOW, AMSTERDAM)
    opener = _answers()
    report = growatt_store.fetch(
        client(opener), store, NOW + timedelta(minutes=4), AMSTERDAM
    )
    assert report.skipped == "recent" and not opener.requests


def test_finished_days_are_kept_and_only_today_is_asked_again(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    growatt_store.fetch(client(_answers()), store, NOW, AMSTERDAM)
    # the next evening: yesterday's curve was fetched on its own day, so fetch it
    # once more now that it is finished, then never again
    evening = NOW + timedelta(hours=10)
    first = _answers()
    growatt_store.fetch(client(first), store, evening, AMSTERDAM, days=1)
    second = _answers()
    growatt_store.fetch(
        client(second),
        store,
        evening + timedelta(days=1, minutes=10),
        AMSTERDAM,
        days=3,
    )
    asked = [p["date"] for _, e, p, _ in second.requests if e == "plant/power"]
    assert asked == ["2026-06-21", "2026-06-22"]  # not the day that finished long ago


def test_an_error_stops_the_run_and_blocks_further_requests(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    opener = _answers()
    opener.error = http_error(429)
    report = growatt_store.fetch(client(opener), store, NOW, AMSTERDAM)
    assert report.stopped is not None and report.stopped.reason == "rate-limited"
    assert len(opener.requests) == 1
    assert report.blocked_until == NOW + growatt_store.BLOCK_RATE_LIMITED
    later = _answers()
    blocked = growatt_store.fetch(
        client(later), store, NOW + timedelta(minutes=30), AMSTERDAM
    )
    assert blocked.skipped == "blocked" and not later.requests
    resumed = growatt_store.fetch(
        client(_answers()), store, NOW + timedelta(hours=1, minutes=1), AMSTERDAM
    )
    assert resumed.stopped is None


def test_a_partial_run_keeps_what_it_stored(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    opener = _answers()

    def fail_on_second_curve(params: dict[str, str]) -> bytes:
        if params["date"] != "2026-06-19":
            raise http_error(500)
        return power(params["date"], {8: 500.0})

    opener.answers["plant/power"] = fail_on_second_curve
    report = growatt_store.fetch(client(opener), store, NOW, AMSTERDAM)
    assert report.stopped is not None and report.power_days == 1
    assert date(2026, 6, 19) in growatt_store.read(store).power_w
    assert report.blocked_until is None  # a server error is not a rate limit


def test_several_plants_need_a_choice_and_the_choice_is_remembered(
    tmp_path: Path,
) -> None:
    store = tmp_path / "g.sqlite"
    opener = _answers()
    opener.answers["plant/list"] = plants(2)
    report = growatt_store.fetch(client(opener), store, NOW, AMSTERDAM)
    assert report.stopped is not None and report.stopped.reason == "plant-choice"
    later = NOW + timedelta(minutes=10)
    chosen = growatt_store.fetch(
        client(opener), store, later, AMSTERDAM, plant_id="9001"
    )
    assert chosen.stopped is None
    with pytest.raises(StoreError):
        growatt_store.fetch(
            client(opener),
            store,
            later + timedelta(hours=1),
            AMSTERDAM,
            plant_id="9002",
        )


def test_a_store_from_another_version_is_refused_and_left_unchanged(
    tmp_path: Path,
) -> None:
    store = tmp_path / "g.sqlite"
    with sqlite3.connect(store) as connection:
        connection.execute("CREATE TABLE other (x)")
        connection.execute("PRAGMA user_version = 7")
    before = store.read_bytes()
    with pytest.raises(StoreError):
        growatt_store.fetch(client(_answers()), store, NOW, AMSTERDAM)
    assert store.read_bytes() == before
    garbage = tmp_path / "x.sqlite"
    garbage.write_bytes(b"not a database" * 20)
    with pytest.raises(StoreError):
        growatt_store.read(garbage)


def test_the_store_never_holds_the_token(tmp_path: Path) -> None:
    store = tmp_path / "g.sqlite"
    growatt_store.fetch(client(_answers()), store, NOW, AMSTERDAM)
    assert TOKEN.encode() not in store.read_bytes()


# -- measured energy per hour -------------------------------------------------------


def test_an_hour_needs_ten_of_twelve_readings_and_no_clock_change(
    tmp_path: Path,
) -> None:
    store = tmp_path / "g.sqlite"
    opener = _answers({8: 1200.0})
    growatt_store.fetch(client(opener), store, NOW, AMSTERDAM, days=1)
    stored = growatt_store.read(store)
    start = datetime(2026, 6, 21, 8, tzinfo=AMSTERDAM)
    hour = timedelta(hours=1)
    assert growatt_store.measured_wh(
        stored, start, start + hour, AMSTERDAM
    ) == pytest.approx(1200)
    later = start + hour
    assert growatt_store.measured_wh(stored, later, later + hour, AMSTERDAM) is None
    del stored.power_w[date(2026, 6, 21)][datetime(2026, 6, 21, 8, 0).time()]
    del stored.power_w[date(2026, 6, 21)][datetime(2026, 6, 21, 8, 5).time()]
    assert growatt_store.measured_wh(
        stored, start, start + hour, AMSTERDAM
    ) == pytest.approx(1200)
    del stored.power_w[date(2026, 6, 21)][datetime(2026, 6, 21, 8, 10).time()]
    assert growatt_store.measured_wh(stored, start, start + hour, AMSTERDAM) is None
    change = datetime(2026, 3, 29, 8, tzinfo=AMSTERDAM)
    assert growatt_store.measured_wh(stored, change, change + hour, AMSTERDAM) is None
