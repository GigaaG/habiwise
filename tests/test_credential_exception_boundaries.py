"""Structured exceptions and diagnostics cannot carry a configured key out.

Dummy keys only. Every case injects a key into the message of a structured
exception raised from inside a command, then checks every application-controlled
channel: standard output, standard error and logging.
"""

import io
import logging
import sys
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from habiwise import (
    _credentials as credentials,
)
from habiwise import (
    knmi_edr,
    knmi_notification_cli,
    knmi_notifications,
    observation_archive_cli,
    weather_observations_cli,
    wow_history,
)
from habiwise.observation_archive import ArchiveError, ObservationArchive

EDR_KEY = "dummy-edr-key-for-boundary-tests"
NOTIFICATION_KEY = "dummy-notification-key-for-boundary-tests"
KEYS = {
    credentials.EDR_API_KEY_ENV: EDR_KEY,
    credentials.NOTIFICATION_API_KEY_ENV: NOTIFICATION_KEY,
}
SELECTION = ["--station", "0-20000-0-06249", "--parameters", "ta"]
HISTORICAL = ["--start", "2025-01-01T00:00:00Z", "--end", "2025-01-01T01:00:00Z"]

# Which keys appear in the exception message: each alone, embedded, and both.
LEAKS = {
    "edr": lambda: EDR_KEY,
    "notification": lambda: NOTIFICATION_KEY,
    "embedded": lambda: f"prefix-{NOTIFICATION_KEY}-suffix",
    "both": lambda: f"{EDR_KEY} and {NOTIFICATION_KEY}",
}


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)


def run(
    main: Callable[[list[str]], int], argv: list[str], caplog: pytest.LogCaptureFixture
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with caplog.at_level(logging.DEBUG), redirect_stdout(out), redirect_stderr(err):
        status = main(argv)
    assert not any(key in caplog.text for key in KEYS.values())
    return status, out.getvalue(), err.getvalue()


def assert_no_key(*streams: str) -> None:
    for text in streams:
        for key in KEYS.values():
            assert key not in text


def raiser(error: BaseException) -> Callable[..., None]:
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    return fail


@pytest.fixture
def archive_path(tmp_path: Path) -> Path:
    path = tmp_path / "archive.sqlite3"
    ObservationArchive(path).initialize()
    return path


@pytest.mark.parametrize("leak", LEAKS)
def test_a_notification_error_from_reception_is_redacted(
    leak: str,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    message = f"broker rejected {LEAKS[leak]()}"
    monkeypatch.setattr(
        knmi_notifications,
        "collect",
        raiser(knmi_notifications.NotificationError(message)),
    )

    status, out, err = run(
        observation_archive_cli.main,
        ["--database", str(archive_path), "receive-knmi", *SELECTION, "--live"],
        caplog,
    )

    assert status != 0
    assert "broker rejected" in err
    assert credentials.REDACTED in err
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
def test_reception_printer_records_are_redacted(
    leak: str,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def collect(
        limits: object,
        client_id: str,
        key: str,
        receiver: object,
        emit: Callable[..., None],
    ) -> None:
        emit({"status": "failed", "kind": "transient", "reason": LEAKS[leak]()})
        emit({"status": "rejected", "qos": 1, "reason": LEAKS[leak]()})

    monkeypatch.setattr(knmi_notifications, "collect", collect)

    status, out, err = run(
        observation_archive_cli.main,
        ["--database", str(archive_path), "receive-knmi", *SELECTION, "--live"],
        caplog,
    )

    assert status == 0
    assert credentials.REDACTED in out
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
def test_the_standalone_notification_command_redacts_its_error(
    leak: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        knmi_notifications,
        "receive",
        raiser(knmi_notifications.NotificationError(f"refused {LEAKS[leak]()}")),
    )

    status, out, err = run(
        knmi_notification_cli.main,
        ["--live", "--client-id", "7d444840-9dc0-4f1d-9fce-1b8e1b0c2d11"],
        caplog,
    )

    assert status == 1
    assert credentials.REDACTED in err
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
def test_structured_records_emitted_during_reception_are_redacted(
    leak: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def receive(
        limits: object,
        client_id: str,
        key: str,
        emit: Callable[[dict[str, object]], None],
    ) -> None:
        emit({"status": "error", "reason": LEAKS[leak]()})

    monkeypatch.setattr(knmi_notifications, "receive", receive)

    status, out, err = run(
        knmi_notification_cli.main,
        ["--live", "--client-id", "7d444840-9dc0-4f1d-9fce-1b8e1b0c2d11"],
        caplog,
    )

    assert status == 0
    assert credentials.REDACTED in out
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
@pytest.mark.parametrize(
    ("error", "patch_target", "command"),
    [
        (
            knmi_edr.KnmiConfigurationError,
            (observation_archive_cli, "_historical_plan"),
            ["import-knmi", *SELECTION, *HISTORICAL],
        ),
        (
            wow_history.WowHistoryError,
            (wow_history, "selection"),
            [
                "import-wow",
                "--file",
                "x.csv.gz",
                "--month",
                "2025-05",
                "--station",
                "10000000-0000-4000-8000-000000000001",
                "--variables",
                "temperature",
            ],
        ),
        (
            ArchiveError,
            (ObservationArchive, "completed_chunks"),
            ["import-knmi", *SELECTION, *HISTORICAL],
        ),
    ],
    ids=["configuration", "wow-history", "archive"],
)
def test_structured_archive_and_import_errors_are_redacted(
    leak: str,
    error: type[Exception],
    patch_target: tuple[object, str],
    command: list[str],
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner, name = patch_target
    monkeypatch.setattr(owner, name, raiser(error(f"detail {LEAKS[leak]()}")))

    status, out, err = run(
        observation_archive_cli.main,
        ["--database", str(archive_path), *command],
        caplog,
    )

    assert status != 0
    assert "detail" in err
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
@pytest.mark.parametrize("failure", ["configuration", "provider"])
def test_the_observation_inspector_redacts_structured_errors(
    leak: str,
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cls = (
        knmi_edr.KnmiConfigurationError
        if failure == "configuration"
        else knmi_edr.KnmiProviderError
    )
    monkeypatch.setattr(
        knmi_edr, "list_stations", raiser(cls(f"unusable {LEAKS[leak]()}"))
    )

    status, out, err = run(weather_observations_cli.main, ["--list-stations"], caplog)

    assert status != 0
    assert "unusable" in err
    assert_no_key(out, err)


@pytest.mark.parametrize("leak", LEAKS)
def test_an_unclassified_failure_prints_only_its_type(
    leak: str,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        ObservationArchive, "collection_summary", raiser(RuntimeError(LEAKS[leak]()))
    )

    status, out, err = run(
        observation_archive_cli.main,
        ["--database", str(archive_path), "event-status"],
        caplog,
    )

    assert status == 1
    assert "Unexpected RuntimeError" in err
    assert_no_key(out, err)


def test_assertions_and_interrupts_still_pass_through_the_handler(
    archive_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ObservationArchive, "collection_summary", raiser(AssertionError("guard"))
    )
    with pytest.raises(AssertionError):
        observation_archive_cli.main(["--database", str(archive_path), "event-status"])

    monkeypatch.setattr(
        ObservationArchive, "collection_summary", raiser(KeyboardInterrupt())
    )
    with pytest.raises(KeyboardInterrupt):
        observation_archive_cli.main(["--database", str(archive_path), "event-status"])


class IsolationViolation(BaseException):
    """Stands in for a network-guard failure, which is not an Exception."""


def test_a_network_guard_failure_cannot_be_swallowed_by_the_command_handler(
    archive_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ObservationArchive, "collection_summary", raiser(IsolationViolation("blocked"))
    )

    with pytest.raises(IsolationViolation):
        observation_archive_cli.main(["--database", str(archive_path), "event-status"])


def test_the_output_protection_restores_the_streams_and_redacts_both_keys() -> None:
    original = sys.stdout, sys.stderr
    out = io.StringIO()
    with redirect_stdout(out):
        wrapped_before = sys.stdout
        with credentials.protected_output():
            print(f"a {EDR_KEY} b {NOTIFICATION_KEY} c")
            sys.stdout.writelines([f"x{EDR_KEY}\n"])
        assert sys.stdout is wrapped_before
    assert (sys.stdout, sys.stderr) == original
    assert_no_key(out.getvalue())
    assert out.getvalue().count(credentials.REDACTED) == 3


def test_a_key_split_across_two_writes_is_a_documented_limit() -> None:
    out = io.StringIO()
    with redirect_stdout(out), credentials.protected_output():
        sys.stdout.write(EDR_KEY[:10])
        sys.stdout.write(EDR_KEY[10:])
    # Application code writes whole messages. This pins the stated limit.
    assert EDR_KEY in out.getvalue()
