"""The shipped benchmark scripts stay compatible with the archive they trace.

The benchmarks subclass `ObservationArchive` to capture query plans. A new option on
`_connect` once made all three fail at their first call; no test noticed because the
scripts run for minutes. This guard checks the contract that broke, without running a
workload.
"""

import importlib.util
import inspect
from pathlib import Path
from types import ModuleType

import pytest

from habiwise.observation_archive import ObservationArchive

SCRIPTS = Path(__file__).parent.parent / "scripts"


def load(name: str) -> ModuleType:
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
