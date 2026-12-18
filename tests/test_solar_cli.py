import json
import socket
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _solar_support import DECEMBER, JUNE, clear, forecast, household, store_weather

from habiwise._solar_cli import main
from habiwise.solar_forecast import weather_from_forecast, weather_from_record
from habiwise.solar_geometry import SolarGeometry
from habiwise.startup import load_home_profile

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "solar.example.toml"


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail("The solar forecast must not use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _stored(tmp_path: Path, retrieved_at: datetime = JUNE) -> tuple[Path, Path]:
    config = household(tmp_path)
    profile = load_home_profile(config)
    assert profile is not None and profile.coordinates is not None
    geometry = SolarGeometry(profile.coordinates, profile.timezone)
    data = forecast(retrieved_at, geometry, clear(0.5))
    directory = tmp_path / "data"
    store_weather(config, directory, data)
    return config, directory


def _run(
    capsys: pytest.CaptureFixture[str],
    config: Path,
    directory: Path,
    *flags: str,
    solar: Path | None = EXAMPLE,
    later: timedelta = timedelta(minutes=10),
    retrieved_at: datetime = JUNE,
) -> tuple[int, str, str]:
    arguments = [str(config), "--output-dir", str(directory), *flags]
    if solar is not None:
        arguments += ["--solar", str(solar)]
    capsys.readouterr()  # discard what storing the weather printed
    status = main(arguments, clock=lambda: retrieved_at + later)
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_the_stored_snapshot_carries_hourly_irradiance_for_the_forecast(
    tmp_path: Path,
) -> None:
    config, directory = _stored(tmp_path)
    stored = json.loads((directory / "live.local.json").read_text(encoding="utf-8"))
    hour = stored["weather"]["hourly"][12]
    assert {
        "globalHorizontalIrradianceWm2",
        "directNormalIrradianceWm2",
        "diffuseHorizontalIrradianceWm2",
    } <= hour.keys()
    profile = load_home_profile(config)
    assert profile is not None and profile.coordinates is not None
    geometry = SolarGeometry(profile.coordinates, profile.timezone)
    original = weather_from_forecast(forecast(JUNE, geometry, clear(0.5)))
    restored = weather_from_record(stored["weather"])
    assert restored.hours == original.hours
    assert restored.retrieved_at == JUNE
    assert restored.model == "knmi_harmonie_arome_netherlands"


def test_report_shows_totals_peak_clear_sky_and_assumptions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    before = (directory / "live.local.json").read_bytes()
    status, out, err = _run(capsys, config, directory)
    assert (status, err) == (0, "")
    assert "modelled gross PV production, not measured output" in out
    assert "3 array(s), 6.28 kWp DC · 2 inverter(s), 4.48 kW AC" in out
    assert "Status: available" in out and "fresh" in out
    assert "Today 2026-06-21 · forecast covers every daylight hour" in out
    assert "Tomorrow 2026-06-22 · forecast covers" in out
    assert "Estimate from now to midnight:" in out and "Peak:" in out
    assert "Next peak:" in out and "Modelled, not measured" in out
    assert "Clear-sky reference:" in out and "(comparison only)" in out
    assert "tilt: 35° [estimated] (typical pitched roof, not measured)" in out
    assert "azimuth: 200° [derived]" in out
    assert "Open-Meteo" in out and "CC BY 4.0" in out
    assert "does not supply the model run time" in out
    assert "Accuracy has not been validated" in out
    assert "Hour (local)" not in out
    assert (directory / "live.local.json").read_bytes() == before


def test_hourly_option_lists_every_interval_with_its_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    _, out, _ = _run(capsys, config, directory, "--hourly")
    lines = [
        line
        for line in out.splitlines()
        if " · night · " in line or " · estimated · " in line
    ]
    assert len(lines) == 48
    assert "2026-06-21 00:00 +0200 · night · 0 · 0 · 0 · 0" in out


def test_partly_elapsed_day_is_reported_as_a_lower_bound(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    now = JUNE + timedelta(hours=14)
    config, directory = _stored(tmp_path, retrieved_at=now)
    status, out, _ = _run(capsys, config, directory, retrieved_at=now)
    assert status == 0
    assert "partial coverage:" in out and "without forecast data" in out
    assert "Full-day estimate: unavailable. Covered hours only:" in out
    assert "not a bound on the day's output" in out
    assert "Estimate from now to midnight:" in out and "later hours unknown" not in out
    assert "at least" not in out


def test_stale_weather_is_labelled_and_still_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    status, out, _ = _run(capsys, config, directory, later=timedelta(hours=3))
    assert status == 0
    assert "stale" in out and "WARNING: the stored weather is stale" in out


@pytest.mark.parametrize(
    ("later", "message"),
    [(timedelta(hours=60), "the stored weather forecast has expired")],
)
def test_expired_weather_is_unavailable_but_keeps_the_clear_sky_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], later: timedelta, message: str
) -> None:
    config, directory = _stored(tmp_path)
    status, out, _ = _run(capsys, config, directory, later=later)
    assert status == 1
    assert f"Status: unavailable: {message}" in out
    assert "Full-day estimate: unavailable" in out and "Clear-sky reference:" in out


def test_without_a_stored_forecast_nothing_is_invented(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, _ = _run(capsys, household(tmp_path), tmp_path / "empty")
    assert status == 1
    assert "no weather forecast is stored yet" in out
    assert "Full-day estimate: unavailable" in out


def test_without_an_installation_the_forecast_is_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    status, out, _ = _run(capsys, config, directory, solar=None)
    assert status == 1
    assert "no solar installation is configured" in out
    assert "Today" not in out


def test_another_homes_forecast_is_never_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "latitude = 52.1", "latitude = 51.9"
        ),
        encoding="utf-8",
    )
    status, out, _ = _run(capsys, config, directory)
    assert status == 1 and "belongs to another home" in out


def test_a_snapshot_from_before_irradiance_was_stored_is_not_guessed_at(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    path = directory / "live.local.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    for hour in document["weather"]["hourly"]:
        for key in [key for key in hour if key.endswith("IrradianceWm2")]:
            del hour[key]
    path.write_text(json.dumps(document), encoding="utf-8")
    status, out, _ = _run(capsys, config, directory)
    assert status == 1
    assert "has no solar irradiance" in out and "Full-day estimate: unavailable" in out


def test_damaged_snapshot_and_invalid_installation_are_configuration_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, directory = _stored(tmp_path)
    bad = tmp_path / "solar.local.toml"
    bad.write_text("[[arrays]]\n", encoding="utf-8")
    status, out, err = _run(capsys, config, directory, solar=bad)
    assert (status, out) == (2, "") and err.startswith("Configuration error:")
    (directory / "live.local.json").write_text("{not json", encoding="utf-8")
    status, out, err = _run(capsys, config, directory)
    assert (status, out) == (2, "") and "left unchanged" in err
    assert (directory / "live.local.json").read_text(encoding="utf-8") == "{not json"


def test_household_without_coordinates_is_a_configuration_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n', encoding="utf-8"
    )
    status, _, err = _run(capsys, config, tmp_path)
    assert status == 2 and "manual home coordinates" in err


def test_december_report_is_much_smaller_than_the_june_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    config, directory = _stored(tmp_path / "a")
    config_dec, directory_dec = _stored(tmp_path / "b", retrieved_at=DECEMBER)
    _, june, _ = _run(capsys, config, directory)
    _, december, _ = _run(capsys, config_dec, directory_dec, retrieved_at=DECEMBER)

    def today_kwh(text: str) -> float:
        line = next(x for x in text.splitlines() if "Full-day estimate:" in x)
        number, unit = line.split()[-2:]
        return float(number) * (1 if unit == "kWh" else 0.001)

    assert today_kwh(june) > 4 * today_kwh(december)


def test_small_values_are_shown_in_watts_and_watt_hours_never_as_zero_kilowatts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = household(tmp_path)
    profile = load_home_profile(config)
    assert profile is not None and profile.coordinates is not None
    geometry = SolarGeometry(profile.coordinates, profile.timezone)
    now = DECEMBER
    store_weather(config, tmp_path / "data", forecast(now, geometry, clear(0.02)))
    _, out, _ = _run(capsys, config, tmp_path / "data", retrieved_at=now)
    assert "0.00 kW" not in out and "0.00 kWh" not in out
    assert " W AC (" in out and " Wh" in out
