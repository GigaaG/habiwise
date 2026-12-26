"""The optional private credential file: loading, KNMI compatibility, atomic updates."""

import os
import stat
import sys
from pathlib import Path

import pytest

from habiwise import _credentials, local_credentials
from habiwise.local_credentials import CredentialFileError

EDR = "HABIWISE_KNMI_EDR_API_KEY"
NOTIFICATION = "HABIWISE_KNMI_NOTIFICATION_API_KEY"


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode())
    return path


def test_the_file_is_configurable_and_can_be_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert local_credentials.credentials_file(tmp_path / "x") == tmp_path / "x"
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, str(tmp_path / "env"))
    assert local_credentials.credentials_file() == tmp_path / "env"
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, "")
    assert local_credentials.credentials_file() is None  # how tests stay isolated
    monkeypatch.delenv(local_credentials.CREDENTIALS_FILE_ENV)
    assert local_credentials.credentials_file() == Path(".local.env")


def test_the_example_file_has_only_empty_placeholders() -> None:
    example = Path(__file__).parents[1] / ".local.env.example"
    values = local_credentials.read_values(example)
    assert set(values) == {
        EDR,
        NOTIFICATION,
        "HABIWISE_KNMI_OPEN_DATA_API_KEY",
        "HABIWISE_HERE_API_KEY",
        "HABIWISE_ZONNEPLAN_ACCESS_TOKEN",
        "HABIWISE_ZONNEPLAN_REFRESH_TOKEN",
        "HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT",
        "HABIWISE_GROWATT_TOKEN",
        "HABIWISE_GROWATT_SERVER",
        "HABIWISE_MODEM_PASSWORD",
    }
    assert not any(values.values())


def test_reading_accepts_common_dotenv_forms(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "c.env",
        "﻿# comment\n\nA=1\nexport B = two # note\nC='x y'\nD=\"#q\"\nE=\n",
    )
    assert local_credentials.read_values(path) == {
        "A": "1",
        "B": "two",
        "C": "x y",
        "D": "#q",
        "E": "",
    }
    assert local_credentials.read_values(tmp_path / "missing.env") == {}


def test_a_malformed_line_is_named_without_its_content(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.env", "A=1\nthis-is-secret-looking-text\n")
    with pytest.raises(CredentialFileError, match="Line 2") as caught:
        local_credentials.read_values(path)
    assert "secret" not in str(caught.value)


def test_the_environment_wins_and_only_named_variables_load(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = _write(
        tmp_path / "c.env", f"{EDR}=from-file\n{NOTIFICATION}=file-two\nOTHER=x\n"
    )
    monkeypatch.setenv(EDR, "from-environment")
    monkeypatch.setenv(NOTIFICATION, "")  # empty counts as unset
    monkeypatch.delenv("OTHER", raising=False)
    local_credentials.load_environment((EDR, NOTIFICATION), path)
    assert os.environ[EDR] == "from-environment"
    assert os.environ[NOTIFICATION] == "file-two"
    assert "OTHER" not in os.environ


def test_knmi_commands_keep_their_variables_and_gain_the_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The existing variable names still work, and file-supplied keys are redacted."""
    path = _write(tmp_path / "c.env", f"{EDR}=file-edr-key-1234\n")
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, str(path))
    monkeypatch.setenv(EDR, "")  # unset for the command; undone after the test
    monkeypatch.setenv(NOTIFICATION, "env-notification-key-5678")
    with _credentials.protected_output():
        print(os.environ[EDR], os.environ[NOTIFICATION])
    assert capsys.readouterr().out == "[redacted] [redacted]\n"


def test_an_unreadable_file_is_reported_and_ignored(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _write(tmp_path / "c.env", "not an assignment\n")
    monkeypatch.setenv(local_credentials.CREDENTIALS_FILE_ENV, str(path))
    with _credentials.protected_output():
        pass
    assert "Line 1" in capsys.readouterr().err


def test_registered_secrets_are_redacted_but_short_values_are_not(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _credentials.register_secret("session-token-abcdef")
    _credentials.register_secret("123456")  # too short to redact safely
    with _credentials.protected_output():
        print("token session-token-abcdef at 123456")
    assert capsys.readouterr().out == "token [redacted] at 123456\n"


def test_updates_keep_unrelated_lines_and_replace_atomically(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "c.env",
        "# KNMI\r\nHABIWISE_KNMI_EDR_API_KEY=keep-me\r\n\r\n"
        "export A=old\r\nOTHER=1\r\nA=duplicate\r\n",
    )
    local_credentials.update_values(path, {"A": "new", "B": "added"})
    assert path.read_bytes().decode() == (
        "# KNMI\r\nHABIWISE_KNMI_EDR_API_KEY=keep-me\r\n\r\n"
        "A=new\r\nOTHER=1\r\nB=added\r\n"
    )
    assert [p.name for p in tmp_path.iterdir()] == ["c.env"]  # no temporary file


def test_updating_creates_the_file_and_its_directory(tmp_path: Path) -> None:
    path = tmp_path / "private" / "c.env"
    local_credentials.update_values(path, {"A": "1"})
    assert path.read_text() == "A=1\n"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_updated_files_are_private_even_when_they_were_not(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.env", "A=1\n")
    path.chmod(0o644)
    local_credentials.update_values(path, {"A": "2"})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need privileges")
def test_a_symbolic_link_keeps_pointing_at_its_file(tmp_path: Path) -> None:
    real = _write(tmp_path / "real.env", "A=1\n")
    link = tmp_path / "link.env"
    link.symlink_to(real)
    local_credentials.update_values(link, {"A": "2"})
    assert link.is_symlink()
    assert real.read_text() == "A=2\n"


def test_a_failed_write_leaves_the_original_and_no_temporary_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = _write(tmp_path / "c.env", "A=original\n")

    def refuse(source: object, target: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(CredentialFileError):
        local_credentials.update_values(path, {"A": "new"})
    assert path.read_text() == "A=original\n"
    assert [p.name for p in tmp_path.iterdir()] == ["c.env"]


@pytest.mark.parametrize("value", ["has space", "quo'te", "new\nline", "a#b", "back\\"])
def test_values_that_would_not_read_back_are_refused_without_echo(
    tmp_path: Path, value: str
) -> None:
    path = tmp_path / "c.env"
    with pytest.raises(CredentialFileError) as caught:
        local_credentials.update_values(path, {"A": value})
    assert value not in str(caught.value)
    assert not path.exists()
