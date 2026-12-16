"""The shipped benchmark scripts stay compatible with the archive they trace.

The benchmarks subclass `ObservationArchive` to capture query plans. A new option on
`_connect` once made all three fail at their first call; no test noticed because the
scripts run for minutes. This guard checks the contract that broke, without running a
workload.
"""

import importlib.util
import inspect
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from habiwise.observation_archive import ObservationArchive

SCRIPTS = Path(__file__).parent.parent / "scripts"


def load(name: str) -> ModuleType:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))  # the scripts import a sibling helper
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "script",
    [
        "benchmark_event_collection",
        "benchmark_observation_archive",
        "benchmark_recovery",
    ],
)
def test_the_tracing_archive_accepts_every_option_of_the_connection(
    script: str,
) -> None:
    tracer = load(script).ExplainingArchive
    base = inspect.signature(ObservationArchive._connect)
    options = {name: None for name in base.parameters if name != "self"}
    # Binding fails with TypeError when the override cannot take an option.
    inspect.signature(tracer._connect).bind(None, **options)


def test_the_environment_label_starts_no_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`platform.platform()` may run a Windows version query; the label must not."""

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("a process was started to label the environment")

    monkeypatch.setattr(subprocess.Popen, "__init__", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    label = load("_benchmark_environment").platform_label()
    assert label and "\n" not in label


@pytest.mark.parametrize(
    "script",
    [
        "benchmark_event_collection",
        "benchmark_historical_wow",
        "benchmark_observation_archive",
        "benchmark_recovery",
        "benchmark_time_integrity",
    ],
)
def test_every_benchmark_script_imports_under_the_isolation_guard(
    script: str, tmp_path: Path
) -> None:
    """Importing needs no process, network or exception for either."""
    code = (
        "import importlib.util, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
        "spec = importlib.util.spec_from_file_location("
        f"'s', {str(SCRIPTS / (script + '.py'))!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "print('imported')\n"
    )
    env = {**os.environ, "HABIWISE_ISOLATION_LOG": str(tmp_path / "log")}
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "imported"
