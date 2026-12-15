"""Configured KNMI credentials never reach output, errors or the archive."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import (
    _credentials as credentials,
)
from habiwise import (
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive_cli,
    wow,
)
from habiwise._weather_cli import safe_label
from habiwise.event_collection import ProviderEvent
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import RefreshScope
from habiwise.weather_observations import StationIdentity

EDR_KEY = "dummy-edr-key-for-regression"
NOTIFICATION_KEY = "dummy-notification-key-for-regression"
KEYS = {
    knmi_edr.API_KEY_ENV: EDR_KEY,
    knmi_notifications.API_KEY_ENV: NOTIFICATION_KEY,
}
NOW = datetime(2026, 12, 15, 15, 3, 40, tzinfo=UTC)
SELECTION = ("--parameters", "ta")
HISTORICAL = ("--start", "2025-01-01T00:00:00Z", "--end", "2025-01-01T01:00:00Z")
FIXED = "Check the KNMI EDR API key and station options."


@pytest.fixture(autouse=True)
def keys_and_network_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    forbidden = Mock(side_effect=AssertionError("unexpected provider access"))
    monkeypatch.setattr(knmi_edr, "_request", forbidden)
    monkeypatch.setattr(wow, "_request", forbidden)
    monkeypatch.setattr(knmi_notifications, "collect", forbidden)
    monkeypatch.setattr(knmi_notifications, "receive", forbidden)
    monkeypatch.setattr(knmi_refresh, "acquire", forbidden)
    monkeypatch.setattr(knmi_refresh, "acquire_ticks", forbidden)


def snapshot(path: Path) -> dict[str, bytes]:
    """Capture the database and its write-ahead log and shared-memory files."""
    return {
        suffix: Path(f"{path}{suffix}").read_bytes()
        for suffix in ("", "-wal", "-shm")
        if Path(f"{path}{suffix}").exists()
    }


def assert_clean(path: Path) -> None:
    for content in snapshot(path).values():
        for key in KEYS.values():
            assert key.encode() not in content


COMMANDS: list[tuple[str, ...]] = [
    ("refresh-knmi",),
    ("refresh-knmi", "--execute"),
    ("refresh-status",),
    ("receive-knmi",),
    ("receive-knmi", "--live"),
    ("recover-knmi",),
    ("recover-knmi", "--admit"),
    ("collect-knmi",),
    ("collect-knmi", "--live"),
    ("collect-knmi", "--execute"),
    ("collect-knmi", "--live", "--execute"),
    ("import-knmi", *HISTORICAL),
    ("import-knmi", "--execute", *HISTORICAL),
]
EMBEDDINGS: list[Callable[[str], str]] = [
    lambda key: key,
    lambda key: f"prefix-{key}-suffix",
]


@pytest.mark.parametrize("credential_env", list(KEYS))
@pytest.mark.parametrize("embed", EMBEDDINGS)
@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("existing", [False, True])
def test_every_knmi_selection_command_rejects_an_embedded_key_untouched(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    credential_env: str,
    embed: Callable[[str], str],
    command: tuple[str, ...],
    existing: bool,
) -> None:
    path = tmp_path / "archive.sqlite3"
    if existing:
        ObservationArchive(path).initialize()
    before = snapshot(path)
    station = embed(KEYS[credential_env])
    assert (
        observation_archive_cli.main(
            ["--database", str(path), *command, "--station", station, *SELECTION]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(FIXED)
    for key in KEYS.values():
        assert key not in captured.err
    assert snapshot(path) == before
    assert existing or not path.exists()


@pytest.mark.parametrize("credential_env", list(KEYS))
@pytest.mark.parametrize(
    "template",
    [
        ["--station", "station-a", "--parameters", "ta,{key}"],
        ["--station", "station-a", "--parameters", "{key}"],
        ["--station", "station-a", "--parameters", "ta", "--since", "{key}"],
        ["--station", "station-a", "--parameters", "ta", "--sweep-hours", "{key}"],
    ],
)
def test_a_key_in_any_other_option_is_never_echoed_and_creates_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    credential_env: str,
    template: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    key = KEYS[credential_env]
    command = ["--database", "archive.sqlite3", "recover-knmi", "--admit"]
    command += [argument.format(key=key) for argument in template]
    try:
        result = observation_archive_cli.main(command)
    except SystemExit as stop:  # the argument parser rejected the value
        result = int(stop.code or 0)
    captured = capsys.readouterr()
    assert result == 2
    assert key not in captured.out + captured.err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("credential_env", list(KEYS))
def test_a_key_in_the_database_path_is_rejected_before_anything_is_created(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    credential_env: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    key = KEYS[credential_env]
    command = ["--database", f"{key}.sqlite3", "init"]
    assert observation_archive_cli.main(command) == 2
    captured = capsys.readouterr()
    assert key not in captured.out + captured.err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("credential_env", list(KEYS))
@pytest.mark.parametrize(
    "command",
    [
        (
            "query",
            "--start",
            "2025-01-01T00:00:00Z",
            "--end",
            "2025-01-02T00:00:00Z",
            "--provider",
            "KNMI",
            "--station",
        ),
        ("ingest-wow", "--station"),
    ],
)
def test_other_commands_reject_an_embedded_key_before_the_archive(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    credential_env: str,
    command: tuple[str, ...],
) -> None:
    path = tmp_path / "archive.sqlite3"
    assert (
        observation_archive_cli.main(
            ["--database", str(path), *command, f"x{KEYS[credential_env]}"]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert captured.out == "" and KEYS[credential_env] not in captured.err
    assert not path.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--station", "station-a", "--parameters", "ta", "--bogus", "{key}"],
        ["--station", "station-a", "--parameters", "ta", "--sweep-hours", "{key}"],
        ["--station", "station-a", "--parameters", "ta", "--since", "{key}"],
        ["--station", "{key}"],
        ["{key}"],
    ],
)
def test_malformed_arguments_never_echo_a_key_from_the_parser(
    capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    key = NOTIFICATION_KEY
    with pytest.raises(SystemExit) as exit_info:
        observation_archive_cli.main(
            ["recover-knmi", *(argument.format(key=key) for argument in arguments)]
        )
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert key not in captured.out + captured.err


@pytest.mark.parametrize("command", ["refresh-knmi", "refresh-status"])
def test_legitimate_stations_keep_their_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    path = tmp_path / "archive.sqlite3"
    ObservationArchive(path).initialize()
    assert (
        observation_archive_cli.main(
            ["--database", str(path), command, "--station", "station-a", *SELECTION]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "KNMI station-a  decision eligible" in out and "[redacted]" not in out
    assert_clean(path)


@pytest.mark.parametrize("credential_env", list(KEYS))
def test_stored_station_labels_are_redacted_in_event_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], credential_env: str
) -> None:
    """An archive written before the guard may hold a key in a station ID."""
    key = KEYS[credential_env]
    path = tmp_path / "legacy.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    event = ProviderEvent(
        knmi_notifications.SOURCE,
        "a" * 64,
        "created",
        "KMDS__OPER_P___10M_OBS_L2_202612151450.nc",
        NOW.replace(minute=40),
        NOW.replace(minute=50),
        None,
    )
    legacy = RefreshScope(
        knmi_refresh.SOURCE,
        StationIdentity(knmi_edr.PROVIDER, f"legacy-{key}"),
        ("ta",),
        knmi_refresh.variables(("ta",)),
    )
    archive.record_event(event, NOW, (legacy,), knmi_refresh.EVENT_POLICY)
    assert observation_archive_cli.main(["--database", str(path), "event-status"]) == 0
    out = capsys.readouterr().out
    assert "legacy-[redacted]" in out and key not in out


@pytest.mark.parametrize("credential_env", list(KEYS))
def test_unclassified_provider_failures_show_only_the_exception_type(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    credential_env: str,
) -> None:
    key = KEYS[credential_env]
    path = tmp_path / "archive.sqlite3"
    ObservationArchive(path).initialize()
    monkeypatch.setattr(
        knmi_edr,
        "fetch_station_catalogue",
        Mock(side_effect=RuntimeError(f"transport said {key}")),
    )
    result = observation_archive_cli.main(
        ["--database", str(path), "ingest-knmi", "--station", "station-a", *SELECTION]
    )
    captured = capsys.readouterr()
    assert result == 1
    assert "Unexpected" in captured.err
    assert key not in captured.out + captured.err
    assert_clean(path)


def test_the_label_helper_redacts_both_keys_and_any_substring_embedding() -> None:
    text = f"a {EDR_KEY} b {NOTIFICATION_KEY}x {EDR_KEY}{NOTIFICATION_KEY}"
    label = safe_label(text)
    assert EDR_KEY not in label and NOTIFICATION_KEY not in label
    assert label.count("[redacted]") == 4


def test_the_redaction_prefers_the_longest_key_when_one_contains_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "shared")
    monkeypatch.setenv(knmi_notifications.API_KEY_ENV, "shared-longer")
    assert credentials.redact("x shared-longer y") == "x [redacted] y"


def test_without_configured_keys_nothing_is_rejected_or_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in KEYS:
        monkeypatch.delenv(name)
    assert credentials.configured_secrets() == ()
    assert not credentials.contains_secret(["anything"])
    assert credentials.redact("anything") == "anything"


def test_the_database_and_wal_stay_free_of_keys_after_legitimate_work(
    tmp_path: Path,
) -> None:
    path = tmp_path / "archive.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
    selection = knmi_refresh.scopes(["station-a"], ["ta"])
    archive.plan_recovery(
        selection,
        NOW,
        knmi_refresh.RECOVERY_POLICY,
        knmi_refresh.EVENT_POLICY,
        session=knmi_notifications.SOURCE,
        since=None,
        admit=True,
    )
    assert_clean(path)
