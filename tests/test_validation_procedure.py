"""The documented Windows validation helper, run against canned offline output.

The helper is extracted from docs/weather-data-recovery.md and executed by Windows
PowerShell with `uv` replaced by a function that prints fixtures and records its
arguments. Nothing here starts Python, the application, a provider or a network
connection.
"""

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

GUIDE = Path(__file__).parent.parent / "docs" / "weather-data-recovery.md"
POWERSHELL = shutil.which("powershell")
MARKER = "# habiwise-isolation-allow:"  # lets the isolation guard verify the script


def _script_files_blocked_by_host_policy() -> str:
    """Why the host's execution policy refuses a script file, or an empty string.

    The tests run a temporary script file. Where the host policy forbids that, the
    tests are skipped with this reason: the policy is respected, never bypassed, and
    the same tests run in CI where script files are permitted.
    """
    if POWERSHELL is None:
        return ""
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / "probe.ps1"
        probe.write_text(
            MARKER + " policy-probe" + chr(10) + "exit 0" + chr(10), encoding="utf-8"
        )
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(probe)],
            capture_output=True,
            text=True,
            timeout=60,
        )
    refused = (
        "running scripts is disabled",
        "not digitally signed",
        "UnauthorizedAccess",
    )
    if result.returncode != 0 and any(text in result.stderr for text in refused):
        return "the host execution policy does not allow script files"
    return ""


_BLOCKED = _script_files_blocked_by_host_policy()
pytestmark = [
    pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell needed"),
    pytest.mark.skipif(bool(_BLOCKED), reason=_BLOCKED or "script files allowed"),
]

GATE = "Shared KNMI request gate eligible  Source health unknown  Next request allowed none"
GROUP = "0123456789abcdef"


def planned(
    station: str = "0-20000-0-06249",
    parameters: str = "ff,ta",
    span: str = "2026-12-15T14:50:00Z to 2026-12-15T15:00:00Z",
    ticks: int = 2,
    origin: str = "event",
    group: str = GROUP,
) -> str:
    return (
        f"Planned request 1 (priority)  {station}  {parameters}  {span}  ticks {ticks}"
        f"  priority current  waiting since 2026-12-15T15:03:39Z"
        f"  origin {origin}  group {group}"
    )


def preview(*lines: str, gate: str = GATE) -> str:
    return "\n".join(
        [
            "Provider requests 0  Preview only. Use --execute to run one cycle.",
            gate,
            *lines,
            "Eligible groups 1  Budget 1",
        ]
    )


EXECUTED = "Provider requests 1\nRequest  0-20000-0-06249  result stored"


def documented_call(origin: str, first: str, last: str, ticks: int) -> str:
    """The guide's own example invocation with its placeholders filled in."""
    text = GUIDE.read_text(encoding="utf-8")
    match = re.search(
        rf"^# (Invoke-ValidationRequest .*-Origin {origin} .*)$", text, re.M
    )
    assert match, origin
    return (
        match.group(1)
        .replace("<first tick>", first)
        .replace("<last tick>", last)
        .replace("<count>", str(ticks))
    )


CALL = documented_call("event", "2026-12-15T14:50:00Z", "2026-12-15T15:00:00Z", 2)


def guide_helper() -> str:
    """The documented helper functions, verbatim from the guide."""
    text = GUIDE.read_text(encoding="utf-8")
    archive = re.search(r"function Invoke-Archive \{.*?\n\}\n", text, re.S)
    helpers = re.search(
        r"\$script:EdrRequests = 0.*?(?=\n# 0\. Clock check)", text, re.S
    )
    assert archive and helpers
    return archive.group(0) + "\n" + helpers.group(0)


def run_helper(
    tmp_path: Path,
    calls: str,
    preview_text: str,
    *,
    executed: str = EXECUTED,
    execute_status: int = 0,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    (tmp_path / "preview.txt").write_text(preview_text, encoding="utf-8")
    (tmp_path / "executed.txt").write_text(executed, encoding="utf-8")
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    script = tmp_path / "check.ps1"
    mock = f"""{MARKER} fake-uv
$ErrorActionPreference = 'Stop'
$cli = @('run', '--locked', 'python', '-m', 'habiwise.observation_archive_cli', '--database', 'archive.sqlite3')
function uv {{
    Add-Content -LiteralPath '{log}' -Value ($args -join ' ')
    if (($args -join ' ') -match '--execute') {{
        $global:LASTEXITCODE = {execute_status}
        Get-Content -LiteralPath '{tmp_path / "executed.txt"}'
    }} else {{
        $global:LASTEXITCODE = 0
        Get-Content -LiteralPath '{tmp_path / "preview.txt"}'
    }}
}}
"""
    script.write_text(mock + guide_helper() + "\n" + calls + "\n", encoding="utf-8")
    assert POWERSHELL is not None
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, log.read_text(encoding="utf-8").splitlines()


def executions(calls: list[str]) -> list[str]:
    return [line for line in calls if "--execute" in line]


def test_the_documented_example_accepts_the_preview_order_of_parameters(
    tmp_path: Path,
) -> None:
    # The guide asks for `ta,ff`; the preview prints `ff,ta`.
    result, calls = run_helper(tmp_path, CALL, preview(planned()))

    assert result.returncode == 0, result.stderr
    (execution,) = executions(calls)
    assert execution.endswith(f"--max-requests 1 --expect-group {GROUP}")
    assert "process-knmi --execute" in execution


def test_the_visible_preview_is_printed_before_anything_is_requested(
    tmp_path: Path,
) -> None:
    result, _ = run_helper(tmp_path, CALL, preview(planned()))

    assert "Planned request 1" in result.stdout
    assert f"group {GROUP}" in result.stdout


def test_a_single_tick_group_is_verified_without_a_range(tmp_path: Path) -> None:
    call = documented_call(
        "recovery", "2026-12-15T15:00:00Z", "2026-12-15T15:00:00Z", 1
    )
    line = planned(span="2026-12-15T15:00:00Z", ticks=1, origin="recovery")

    result, calls = run_helper(tmp_path, call, preview(line))

    assert result.returncode == 0, result.stderr
    assert len(executions(calls)) == 1


@pytest.mark.parametrize(
    ("replacement", "what"),
    [
        ({"station": "0-20000-0-06260"}, "Station"),
        ({"parameters": "ta"}, "Parameters"),
        ({"parameters": "ff,ta,td"}, "Parameters"),
        ({"origin": "recovery"}, "Origin"),
        ({"span": "2026-12-15T14:40:00Z to 2026-12-15T15:00:00Z"}, "First"),
        ({"span": "2026-12-15T14:50:00Z to 2026-12-15T15:10:00Z"}, "Last"),
        ({"ticks": 3}, "Ticks"),
    ],
    ids=lambda value: str(value),
)
def test_a_different_group_is_never_requested(
    tmp_path: Path, replacement: dict[str, object], what: str
) -> None:
    result, calls = run_helper(tmp_path, CALL, preview(planned(**replacement)))  # type: ignore[arg-type]

    assert result.returncode != 0
    assert f"differs in {what}" in result.stderr
    assert executions(calls) == []


def test_the_station_must_match_exactly_including_case(tmp_path: Path) -> None:
    """PowerShell's `-ne` ignores case: a different station must still be refused."""
    call = CALL.replace("0-20000-0-06249", "abc")
    result, calls = run_helper(tmp_path, call, preview(planned(station="Abc")))

    assert result.returncode != 0
    assert "differs in Station" in result.stderr
    assert executions(calls) == []


def test_the_identical_station_is_still_accepted_in_any_case(tmp_path: Path) -> None:
    call = CALL.replace("0-20000-0-06249", "Abc")
    result, calls = run_helper(tmp_path, call, preview(planned(station="Abc")))

    assert result.returncode == 0, result.stderr
    assert len(executions(calls)) == 1


def test_a_closed_gate_is_never_requested_through(tmp_path: Path) -> None:
    gate = (
        "Shared KNMI request gate spacing  Source health ok  Next request allowed later"
    )
    result, calls = run_helper(tmp_path, CALL, preview(planned(), gate=gate))

    assert result.returncode != 0
    assert "ineligible" in result.stderr and executions(calls) == []


def test_more_than_one_planned_group_stops_the_step(tmp_path: Path) -> None:
    result, calls = run_helper(
        tmp_path, CALL, preview(planned(), planned(group="fedcba9876543210"))
    )

    assert result.returncode != 0 and executions(calls) == []


def test_a_refused_confirmation_stops_validation(tmp_path: Path) -> None:
    result, calls = run_helper(
        tmp_path,
        CALL,
        preview(planned()),
        executed="Provider requests 0\nConfirmation refused",
        execute_status=1,
    )

    assert result.returncode != 0
    assert "group changed" in result.stderr and len(executions(calls)) == 1


def test_a_response_without_exactly_one_request_is_incomplete(tmp_path: Path) -> None:
    result, _ = run_helper(
        tmp_path, CALL, preview(planned()), executed="Provider requests 2"
    )

    assert result.returncode != 0 and "incomplete" in result.stderr


def test_the_cumulative_ceiling_of_three_requests_is_enforced(tmp_path: Path) -> None:
    result, calls = run_helper(tmp_path, "\n".join([CALL] * 4), preview(planned()))

    assert result.returncode != 0
    assert "ceiling of 3 EDR requests" in result.stderr
    assert len(executions(calls)) == 3
