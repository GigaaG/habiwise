"""The isolation used for reproductions and child processes fails closed."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ISOLATION = Path(__file__).parent / "_isolation"
KEYS = ("HABIWISE_KNMI_EDR_API_KEY", "HABIWISE_KNMI_NOTIFICATION_API_KEY")


def test_the_test_process_holds_no_real_credential() -> None:
    assert all(not os.environ.get(name) for name in KEYS)


def test_a_child_python_process_starts_isolated_with_dummy_credentials(
    tmp_path: Path,
) -> None:
    code = (
        "import os, socket, sys\n"
        "assert getattr(socket, '_habiwise_isolated', False), 'not isolated'\n"
        "keys = [os.environ.get(k, '') for k in "
        "('HABIWISE_KNMI_EDR_API_KEY', 'HABIWISE_KNMI_NOTIFICATION_API_KEY')]\n"
        "assert all(k.startswith('dummy-') for k in keys), keys\n"
        "# The guard refuses before any packet could leave this process.\n"
        "try:\n"
        "    socket.create_connection(('192.0.2.1', 9))\n"
        "except BaseException as error:\n"
        "    assert type(error).__name__ == 'NetworkIsolationViolation', error\n"
        "    assert not isinstance(error, Exception)\n"
        "else:\n"
        "    sys.exit('connection was not blocked')\n"
    )

    # Use the interpreter directly: tests never start an unguarded program.
    # The child provokes a violation on purpose, so it logs to its own file and
    # never to the log of an enclosing wrapper run.
    env = os.environ.copy()
    env["HABIWISE_ISOLATION_LOG"] = str(tmp_path / "child.log")
    child = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )

    assert child.returncode == 0, child.stderr


def run_isolated(
    tmp_path: Path, *argv: str, modules: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    for name, source in (modules or {}).items():
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
    env = os.environ.copy()
    env.pop("HABIWISE_NETWORK_ISOLATION")  # the wrapper installs its own guard
    env["HABIWISE_ISOLATION_PROCESSES"] = "1"  # these runs test process blocking
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [sys.executable, str(ISOLATION / "run_isolated.py"), *argv],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def test_the_wrapper_verifies_isolation_then_runs_a_target(tmp_path: Path) -> None:
    result = run_isolated(
        tmp_path,
        "habiwise.observation_archive_cli",
        "--database",
        str(tmp_path / "absent.sqlite3"),
        "time-status",
    )

    assert result.returncode == 0, result.stderr
    assert "Clock" in result.stdout
    assert not (tmp_path / "absent.sqlite3").exists()


@pytest.mark.parametrize(
    "attempt",
    [
        "socket.getaddrinfo('provider.invalid', 443)",
        "socket.create_connection(('192.0.2.1', 443))",
        "socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 9))",
        "subprocess.run([sys.executable, '-c', '0'])",
        "__import__('urllib.request').request.urlopen('https://provider.invalid/')",
    ],
)
def test_a_violation_swallowed_by_the_target_still_fails_the_run(
    tmp_path: Path, attempt: str
) -> None:
    target = (
        "import socket, subprocess, sys\n"
        "try:\n"
        f"    {attempt}\n"
        "except BaseException:\n"
        "    pass  # a handler that hides the failure\n"
    )

    result = run_isolated(
        tmp_path, "swallowing_target", modules={"swallowing_target": target}
    )

    assert result.returncode == 99
    assert "ISOLATION VIOLATIONS RECORDED" in result.stderr


def test_an_exception_handler_cannot_catch_a_violation(tmp_path: Path) -> None:
    target = (
        "import socket\n"
        "try:\n"
        "    socket.getaddrinfo('provider.invalid', 443)\n"
        "except Exception:\n"
        "    print('SWALLOWED')\n"
    )

    result = run_isolated(tmp_path, "narrow_target", modules={"narrow_target": target})

    assert "SWALLOWED" not in result.stdout
    assert result.returncode != 0


def test_the_platform_cache_is_filled_without_a_process_on_a_failing_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warming the cache must not fall back to `cmd`, even where WMI fails."""
    import platform

    spec = importlib.util.spec_from_file_location(
        "isolation_under_test", ISOLATION / "sitecustomize.py"
    )
    assert spec and spec.loader
    monkeypatch.delenv("HABIWISE_NETWORK_ISOLATION")  # importing must not install
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def failing_query(*args: object, **kwargs: object) -> None:
        raise OSError("the WMI query is unavailable on this host")

    def no_process(*args: object, **kwargs: object) -> None:
        raise AssertionError("a process was started while warming the cache")

    monkeypatch.setattr(platform, "_uname_cache", None)
    monkeypatch.setattr(platform, "_wmi_query", failing_query, raising=False)
    monkeypatch.setattr(subprocess.Popen, "__init__", no_process)

    module._warm_platform_cache()

    assert getattr(platform, "_uname_cache") is not None
    assert platform.system()  # served from the cache, still no process


def test_a_child_with_a_warm_cache_imports_the_mqtt_client_and_still_blocks_processes(
    tmp_path: Path,
) -> None:
    """After start-up the cache is filled, so the import needs no process."""
    code = (
        "import platform, subprocess\n"
        "assert platform._uname_cache is not None, 'the cache was not warmed'\n"
        "import paho.mqtt.client\n"
        "try:\n"
        "    subprocess.run(['cmd', '/c', 'ver'])\n"
        "except BaseException as error:\n"
        "    assert type(error).__name__ == 'NetworkIsolationViolation', error\n"
        "else:\n"
        "    raise SystemExit('a process was started')\n"
    )
    env = os.environ.copy()
    env["HABIWISE_ISOLATION_PROCESSES"] = "1"  # this test is about process blocking
    env["HABIWISE_ISOLATION_LOG"] = str(tmp_path / "child.log")
    child = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )

    assert child.returncode == 0, child.stderr
