"""One supported delivery limit across parsing, session budgets and reception."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import (
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive_cli,
)
from habiwise.collection_session import SessionBudget, SessionBudgetError
from habiwise.knmi_notifications import NotificationError, SessionLimits

LIMIT = knmi_notifications.MAX_MESSAGES
VALID = [1, LIMIT]
INVALID = [0, LIMIT + 1, 1_000, -1]
COMMANDS = ("collect-knmi", "receive-knmi")


def test_the_authoritative_limit_keeps_the_effective_maximum() -> None:
    assert LIMIT == 100


@pytest.mark.parametrize("count", VALID)
def test_programmatic_limits_accept_the_supported_range(count: int) -> None:
    assert SessionLimits(30, count).messages == count
    assert SessionBudget(messages=count).messages == count


@pytest.mark.parametrize("count", INVALID)
def test_programmatic_limits_reject_everything_else_with_the_same_range(
    count: int,
) -> None:
    with pytest.raises(NotificationError, match=rf"1 to {LIMIT}\."):
        SessionLimits(30, count)
    with pytest.raises(SessionBudgetError, match=rf"1 to {LIMIT}\."):
        SessionBudget(messages=count)


def test_the_defaults_stay_inside_the_limit() -> None:
    assert 1 <= SessionLimits().messages <= LIMIT
    assert 1 <= SessionBudget().messages <= LIMIT


@pytest.fixture
def guarded(monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = Mock(side_effect=AssertionError("unexpected provider access"))
    monkeypatch.setattr(knmi_edr, "_request", forbidden)
    monkeypatch.setattr(knmi_notifications, "collect", forbidden)
    monkeypatch.setattr(knmi_notifications, "receive", forbidden)
    monkeypatch.setattr(knmi_refresh, "acquire_ticks", forbidden)


@pytest.mark.usefixtures("guarded")
@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("count", INVALID)
@pytest.mark.parametrize("flags", [(), ("--live",)])
def test_the_cli_rejects_an_unsupported_count_before_anything_happens(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    count: int,
    flags: tuple[str, ...],
) -> None:
    path = tmp_path / "archive.sqlite3"
    with pytest.raises(SystemExit) as stop:
        observation_archive_cli.main(
            ["--database", str(path), command, "--station", "station-a"]
            + ["--parameters", "ta", "--max-messages", str(count), *flags]
        )
    captured = capsys.readouterr()
    assert stop.value.code == 2 and captured.out == ""
    assert f"Use a whole number from 1 to {LIMIT}." in captured.err
    assert "Invalid number for --max-messages." in captured.err
    assert not path.exists()


@pytest.mark.usefixtures("guarded")
@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("count", VALID)
def test_the_cli_accepts_the_boundaries_as_a_preview(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    count: int,
) -> None:
    path = tmp_path / "archive.sqlite3"
    assert (
        observation_archive_cli.main(
            ["--database", str(path), command, "--station", "station-a"]
            + ["--parameters", "ta", "--max-messages", str(count)]
        )
        == 0
    )
    assert f"{count} deliveries" in capsys.readouterr().out
    assert not path.exists()
