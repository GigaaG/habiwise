from collections.abc import Callable

import pytest

from habiwise import (
    observation_archive_cli,
    solar_geometry,
    weather_forecast,
    weather_observations_cli,
    weather_stations_cli,
    wow_cli,
)

PRIVATE = (
    "fictional-key ZX12 Example Lane 52.3,5.1 /private/home.toml 雨\u202e\x1b[2J\n"
)


@pytest.mark.parametrize(
    ("main", "args", "diagnostic"),
    [
        (observation_archive_cli.main, [PRIVATE], "Unsupported choice for command."),
        (
            observation_archive_cli.main,
            ["query", "--as-of", PRIVATE],
            "Invalid timestamp for --as-of.",
        ),
        (
            observation_archive_cli.main,
            ["ingest-wow"],
            "Missing required arguments. Provide --station.",
        ),
        (
            observation_archive_cli.main,
            ["stations", "--limit", PRIVATE],
            "Invalid number for --limit. Use a whole number.",
        ),
        (
            observation_archive_cli.main,
            ["ingest-knmi", "--station", "fictional", "--hours", "25"],
            "Choose between 1 and 24 hours for --hours.",
        ),
        (
            weather_stations_cli.main,
            ["private.toml", "--provider", PRIVATE],
            "Unsupported choice for --provider.",
        ),
        (
            weather_stations_cli.main,
            ["private.toml", "--include", "fictional-id"],
            "Invalid station identity for --include. Use PROVIDER:STATION_ID.",
        ),
        (
            weather_stations_cli.main,
            ["private.toml", "--max", PRIVATE],
            "Invalid command or arguments. See --help for usage.",
        ),
        (
            weather_forecast.main,
            [],
            "Missing required arguments. Provide config.",
        ),
        (
            weather_observations_cli.main,
            ["--station", PRIVATE, "--hours"],
            "Missing value for --hours.",
        ),
        (
            weather_observations_cli.main,
            [],
            "Choose one of --list-stations or --station.",
        ),
        (wow_cli.main, ["--" + PRIVATE], "Unknown arguments. See --help for usage."),
        (
            solar_geometry.main,
            ["private.toml", "--instant=2026-03-20T12:00:00+00:60"],
            "Invalid timestamp for --instant.",
        ),
    ],
)
def test_argument_diagnostics_are_actionable_and_private(
    main: Callable[[list[str]], int],
    args: list[str],
    diagnostic: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status: object
    try:
        status = main(args)
    except SystemExit as error:
        status = error.code
    assert status == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert diagnostic in captured.err
    for private in (
        "fictional-key",
        "Example Lane",
        "52.3,5.1",
        "/private/home.toml",
        "private.toml",
        "fictional-id",
        "2026-03-20T12:00:00+00:60",
        "雨",
        "\u202e",
        "\x1b",
    ):
        assert private not in captured.err
    assert all(char == "\n" or 32 <= ord(char) <= 126 for char in captured.err)


@pytest.mark.parametrize(
    ("main", "args", "option"),
    [
        (observation_archive_cli.main, ["query"], "--as-of"),
        (weather_stations_cli.main, [], "--provider"),
        (weather_observations_cli.main, [], "--hours"),
        (wow_cli.main, [], "--station"),
    ],
)
def test_help_stays_on_stdout(
    main: Callable[[list[str]], int],
    args: list[str],
    option: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as error:
        main([*args, "--help"])
    assert error.value.code == 0
    captured = capsys.readouterr()
    assert option in captured.out
    assert captured.err == ""
