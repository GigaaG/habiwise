"""The isolation used for reproductions and child processes fails closed."""

import importlib.util
import os
import shutil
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
        "subprocess.run(['not-an-approved-program'])",
        "subprocess.run([sys.executable, '-I', '-c', '0'])",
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
    env["HABIWISE_ISOLATION_LOG"] = str(tmp_path / "child.log")
    child = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )

    assert child.returncode == 0, child.stderr


# --- Child processes: fail closed, with narrow verified exceptions ------------------------------


def guarded_child(tmp_path: Path, code: str, env: dict[str, str] | None = None) -> str:
    """Run `code` in a guarded Python child and return its standard output."""
    environment = dict(os.environ if env is None else env)
    environment["HABIWISE_ISOLATION_LOG"] = str(tmp_path / "child.log")
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize(
    "command",
    [
        "['not-an-approved-program']",
        "[sys.executable, '-I', '-c', '0']",
        "[sys.executable, '-E', '-c', '0']",
        "[sys.executable, '-S', '-c', '0']",
        "[sys.executable, '-Ic', '0']",
        "[sys.executable, '-Xutf8', '-I', '-c', '0']",
        "[sys.executable, '-X', 'utf8', '-S', '-c', '0']",
        "['powershell', '-Command', 'exit 0']",
        "['powershell', '-NoProfile', '-NonInteractive', '-File', 'missing.ps1']",
    ],
)
def test_an_unauthorized_or_unguarded_child_is_refused_before_it_starts(
    tmp_path: Path, command: str
) -> None:
    code = (
        "import subprocess, sys\n"
        "try:\n"
        f"    subprocess.run({command})\n"
        "except BaseException as error:\n"
        "    print(type(error).__name__)\n"
        "else:\n"
        "    print('STARTED')\n"
    )
    assert guarded_child(tmp_path, code).strip() == "NetworkIsolationViolation"
    assert "refused" in (tmp_path / "child.log").read_text(encoding="utf-8")


def test_shell_command_lines_and_positional_options_are_refused(tmp_path: Path) -> None:
    code = (
        "import subprocess\n"
        "for attempt in (\n"
        "    lambda: subprocess.run('echo x', shell=True),\n"
        "    lambda: subprocess.run(['x'], executable='y'),\n"
        "    lambda: subprocess.Popen(['x'], -1, 'y'),\n"
        "):\n"
        "    try:\n"
        "        attempt()\n"
        "    except BaseException as error:\n"
        "        print(type(error).__name__)\n"
    )
    names = guarded_child(tmp_path, code).split()
    assert names == ["NetworkIsolationViolation"] * 3


def test_a_permitted_child_starts_guarded_even_if_its_environment_tries_to_disable_that(
    tmp_path: Path,
) -> None:
    """The parent repairs the child's environment rather than trusting it."""
    child = (
        "import os, socket, sys\n"
        "keys = [os.environ.get(k, '') for k in ('HABIWISE_KNMI_EDR_API_KEY',"
        " 'HABIWISE_KNMI_NOTIFICATION_API_KEY')]\n"
        "print(getattr(socket, '_habiwise_isolated', False),"
        " all(k.startswith('dummy-') for k in keys),"
        " os.environ.get('HABIWISE_ISOLATION_PROCESSES'))\n"
    )
    parent = (
        "import subprocess, sys\n"
        "tampered = {'HABIWISE_NETWORK_ISOLATION': '0', 'HABIWISE_ISOLATION_PROCESSES': '0',"
        " 'HABIWISE_KNMI_EDR_API_KEY': 'looks-like-a-real-key',"
        " 'HABIWISE_KNMI_NOTIFICATION_API_KEY': 'another-real-looking-key',"
        " 'PYTHONPATH': ''}\n"
        "import os\n"
        "env = {**os.environ, **tampered}\n"
        f"out = subprocess.run([sys.executable, '-c', {child!r}], env=env,"
        " capture_output=True, text=True)\n"
        "print(out.stdout.strip() or out.stderr)\n"
    )
    assert guarded_child(tmp_path, parent).strip() == "True True None"


def test_a_child_cannot_start_the_programs_the_guard_refuses_either(
    tmp_path: Path,
) -> None:
    """A permitted child is guarded in the same way, grandchildren included."""
    child = (
        "import subprocess\n"
        "try:\n"
        "    subprocess.run(['not-an-approved-program'])\n"
        "except BaseException as error:\n"
        "    print(type(error).__name__)\n"
    )
    parent = (
        "import subprocess, sys\n"
        f"print(subprocess.run([sys.executable, '-c', {child!r}],"
        " capture_output=True, text=True).stdout.strip())\n"
    )
    assert guarded_child(tmp_path, parent).strip() == "NetworkIsolationViolation"


POWERSHELL = shutil.which("powershell")


@pytest.mark.parametrize(
    ("script", "refused"),
    [
        ("# habiwise-isolation-allow: fake-uv\nfunction uv { 'x' }\nexit 0\n", False),
        ("# habiwise-isolation-allow: policy-probe\nexit 0\n", False),
        ("function uv { 'x' }\nexit 0\n", True),  # no marker
        ("# habiwise-isolation-allow: fake-uv\nuv.exe run\n", True),  # no fake function
        ("# habiwise-isolation-allow: policy-probe\n" + "x\n" * 5, True),  # not a probe
        ("# habiwise-isolation-allow: anything-else\nexit 0\n", True),
    ],
    ids=["fake-uv", "probe", "unmarked", "no-fake", "long-probe", "other-purpose"],
)
@pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell needed")
def test_powershell_runs_only_a_verified_fake_executable_script(
    tmp_path: Path, script: str, refused: bool
) -> None:
    path = tmp_path / "check.ps1"
    path.write_text(script, encoding="utf-8")
    code = (
        "import subprocess\n"
        "try:\n"
        f"    result = subprocess.run([{POWERSHELL!r}, '-NoProfile', '-NonInteractive',"
        f" '-File', {str(path)!r}], capture_output=True)\n"
        "except BaseException as error:\n"
        "    print(type(error).__name__)\n"
        "else:\n"
        "    print('STARTED', result.returncode)\n"
    )
    # An execution policy may stop the script itself; the guard decision (started
    # or refused) is what is under test, so the script's exit status is not.
    output = guarded_child(tmp_path, code).strip()
    if refused:
        assert output == "NetworkIsolationViolation"
    else:
        assert output.startswith("STARTED")
