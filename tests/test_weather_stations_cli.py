from datetime import UTC, datetime
from pathlib import Path

import pytest

from habiwise import knmi_edr, weather_stations_cli, wow
from habiwise.home import Coordinates
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    StationClassification,
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)

NOW = datetime(2026, 12, 14, 15, tzinfo=UTC)
TOKEN = "fictional-secret-token"


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "household.toml"
    path.write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        "[home.coordinates]\nlatitude = 0.012345\nlongitude = 0.067891\n"
        '[home.address]\npostal_code = "1234 AB"\nhouse_number = 32\n',
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(("knmi_fails", "verbose"), [(False, False), (True, True)])
def test_combined_cli_uses_bounded_requests_and_sanitizes_output(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    knmi_fails: bool,
    verbose: bool,
) -> None:
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, TOKEN)
    official = WeatherStation(
        StationIdentity(knmi_edr.PROVIDER, "fictional-edr"),
        "Reference",
        Coordinates(0.01, 0.066666),
        StationClassification.OFFICIAL,
    )
    community = WeatherStation(
        StationIdentity(wow.PROVIDER, f"site-{TOKEN}\n"),
        f"Community {TOKEN}\x1b[2J\u202e",
        Coordinates(0.03, 0.066666),
        StationClassification.COMMUNITY,
    )
    denied = WeatherStation(
        StationIdentity(wow.PROVIDER, "denied"),
        "Excluded fiction",
        Coordinates(0.03, 0.02),
    )
    seen = []

    def catalogue() -> tuple[WeatherStation, ...]:
        seen.append("catalogue")
        if knmi_fails:
            raise knmi_edr.KnmiProviderError(f"untrusted provider response {TOKEN}\x1b")
        return (official,)

    def snapshot() -> wow.WowSnapshot:
        seen.append("snapshot")
        measurements = (
            WeatherObservation(
                community.identity, WeatherVariable.TEMPERATURE, 0, NOW, NOW
            ),
            WeatherObservation(
                community.identity, WeatherVariable.PRECIPITATION, None, NOW, NOW
            ),
        )
        return wow.WowSnapshot(
            NOW, (community, denied), measurements, 2, 0, 0, 0, 1, 0, 0
        )

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("Station discovery must not request individual measurements")

    monkeypatch.setattr(knmi_edr, "list_stations", catalogue)
    monkeypatch.setattr(wow, "fetch_snapshot", snapshot)
    monkeypatch.setattr(knmi_edr, "fetch_observations", unexpected)
    monkeypatch.setattr(weather_stations_cli, "_utc_now", lambda: NOW)
    flags = ["--verbose"] if verbose else []
    assert (
        weather_stations_cli.main(
            [str(config), "--include", "WOW:absent", "--exclude", "WOW:denied", *flags]
        )
        == 0
    )
    assert seen == ["catalogue", "snapshot"]
    output, errors = capsys.readouterr()
    assert "Community [redacted]" in output
    assert "WOW:site-[redacted]\\n" in output
    assert "recent 1, missing 1" in output
    assert ("temperature fresh" in output and "bucket start" in output) == verbose
    assert ("Excluded candidates" in output) == verbose
    assert ("WOW:denied" in output and "manually excluded" in output) == verbose
    assert "Effective search radius 15 km" in output
    assert "Geographic coverage" in output
    assert "Confirmed recent measurement coverage" in output
    assert "No matching station for manual preference WOW:absent" in output
    assert (
        "station measurements and availability are separate from weather at home"
        in output
    )
    if knmi_fails:
        assert "KNMI catalogue unavailable" in errors
        assert "Partial provider availability" in errors
        assert "fictional-edr" not in output
    else:
        assert errors == ""
        assert "KNMI:fictional-edr" in output
        assert "recent 0, missing 0, availability unknown" in output
    for secret in (
        TOKEN,
        "\x1b",
        "\u202e",
        "0.012345",
        "0.067891",
        "0.066666",
        "1234 AB",
        "untrusted provider",
    ):
        assert secret not in output + errors


def test_provider_choice_and_total_failure(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unexpected() -> None:
        pytest.fail("Provider was not requested")

    def fail() -> wow.WowSnapshot:
        raise wow.WowProviderError("untrusted response")

    monkeypatch.setattr(knmi_edr, "list_stations", unexpected)
    monkeypatch.setattr(wow, "fetch_snapshot", fail)
    assert weather_stations_cli.main([str(config), "--provider", "wow"]) == 1
    _, errors = capsys.readouterr()
    assert "WOW snapshot unavailable" in errors
    assert "No requested station provider was available" in errors
    assert "untrusted response" not in errors


@pytest.mark.parametrize(
    "flags", [("--radius-km", "nan"), ("--max-age-minutes", "inf")]
)
def test_invalid_options_fail_before_provider_calls(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    flags: tuple[str, str],
) -> None:
    def unexpected() -> None:
        pytest.fail("Configuration must be validated before network requests")

    for module, attribute in [(knmi_edr, "list_stations"), (wow, "fetch_snapshot")]:
        monkeypatch.setattr(module, attribute, unexpected)
    assert weather_stations_cli.main([str(config), *flags]) == 2


def test_cached_home_and_wow_failure_allow_knmi_discovery(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from habiwise.home import DutchAddress, ResolvedAddress
    from habiwise.home_cache import save_resolution

    config.write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        '[home.address]\npostal_code = "1234 AB"\nhouse_number = 32\n',
        encoding="utf-8",
    )
    point = Coordinates(0.012345, 0.067891)
    save_resolution(
        config,
        DutchAddress("1234AB", 32),
        ResolvedAddress("fake", NOW, coordinates=point),
    )
    station = WeatherStation(
        StationIdentity(knmi_edr.PROVIDER, "fictional"),
        "Reference",
        point,
        StationClassification.OFFICIAL,
    )

    def fail() -> wow.WowSnapshot:
        raise wow.WowProviderError("untrusted response")

    monkeypatch.setattr(knmi_edr, "list_stations", lambda: (station,))
    monkeypatch.setattr(wow, "fetch_snapshot", fail)
    assert (
        weather_stations_cli.main(
            [str(config), "--radius-km", "15", "--max-radius-km", "15"]
        )
        == 0
    )
    output, errors = capsys.readouterr()
    assert "WOW snapshot unavailable" in errors
    assert "Partial provider availability" in errors
    assert "KNMI:fictional" in output and "0.00 km undefined sector" in output
    assert "0.012345" not in output and "1234AB" not in output


def test_configuration_errors_dont_echo_exception_details(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from habiwise.startup import ConfigurationError

    def reject(path: Path) -> None:
        raise ConfigurationError(f"1234 AB at 0.012345 in {path} with {TOKEN}\x1b")

    def unexpected() -> None:
        pytest.fail("Configuration must be validated before network requests")

    monkeypatch.setattr(weather_stations_cli, "load_home_profile", reject)
    monkeypatch.setattr(knmi_edr, "list_stations", unexpected)
    monkeypatch.setattr(wow, "fetch_snapshot", unexpected)
    assert weather_stations_cli.main([str(config)]) == 2
    assert capsys.readouterr().err == (
        "Cannot load the home profile. Check the configuration file path, permissions and TOML settings.\n"
    )


def test_knmi_configuration_error_has_fixed_diagnostic(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def reject() -> None:
        raise knmi_edr.KnmiConfigurationError(TOKEN)

    monkeypatch.setattr(knmi_edr, "list_stations", reject)
    assert weather_stations_cli.main([str(config), "--provider", "knmi"]) == 1
    _, errors = capsys.readouterr()
    assert (
        "KNMI catalogue unavailable. Check your KNMI EDR credentials in the environment."
        in errors
    )
    assert TOKEN not in errors
