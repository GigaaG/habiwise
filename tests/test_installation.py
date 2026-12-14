import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import habiwise


def test_installed_distribution_exposes_habiwise_package() -> None:
    assert habiwise.__package__ == distribution("habiwise").metadata["Name"]


def test_installed_simulator_runs_as_a_module(tmp_path: Path) -> None:
    config = Path(__file__).resolve().parents[1] / "integrations.example.toml"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "habiwise.example", str(config)],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )

    assert result.stderr == ""
    assert result.stdout.splitlines()[0] == (
        "cedar-main/multisensor/indoor (living room, temperature) available 21.5 °C "
        "at 2026-01-01T12:00:00+00:00"
    )
    assert (
        "cedar-annex/attic-sensor/indoor (annex attic, temperature) unavailable"
        in result.stdout
    )
