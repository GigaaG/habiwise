"""The isolation used for reproductions and child processes fails closed."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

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

    # The child provokes a violation on purpose, so it runs inside a nested
    # boundary with a log of its own and never reports to the enclosing run.
    child = contained(tmp_path, code)

    assert child.returncode == 0, child.stderr
    assert "NETWORK ISOLATION VIOLATION" in (tmp_path / "child.log").read_text(
        encoding="utf-8"
    )


def contained(tmp_path: Path, code: str) -> subprocess.CompletedProcess[str]:
    """Run `code` in a guarded child whose violations go to `tmp_path/child.log`.

    The log is handed over as an argument, not through the environment, because the
    guard forces the enclosing run's log onto every child's environment.
    """
    return subprocess.run(
        [
            sys.executable,
            str(ISOLATION / "contained.py"),
            str(tmp_path / "child.log"),
            code,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )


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
    child = contained(tmp_path, code)

    assert child.returncode == 0, child.stderr


# --- Child processes: fail closed, with narrow verified exceptions ------------------------------


def guarded_child(tmp_path: Path, code: str) -> str:
    """Run `code` in a guarded child (violations in `tmp_path/child.log`); return stdout."""
    result = contained(tmp_path, code)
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


# --- The violation log: every violation reaches the enclosing run ---------------------------------
#
# A permitted Python child may be started with a reduced environment. Whatever that
# environment says about the violation log (nothing, an empty value or another
# file), a violation the child catches and hides must still fail the enclosing
# validation run. These tests run the target through the shipped wrapper.

LOG = "HABIWISE_ISOLATION_LOG"
CHILD_DONE = "CHILD-DONE"
PROVOKE_AND_HIDE = (
    "import socket\n"
    "try:\n"
    "    socket.getaddrinfo('provider.invalid', 443)\n"
    "except BaseException as error:\n"
    "    print('CAUGHT', type(error).__name__)\n"
    f"print({CHILD_DONE!r})\n"
)
NO_VIOLATION = f"print({CHILD_DONE!r})\n"
# A child whose own child (the grandchild) is started with an environment that has
# no isolation variable at all, and which provokes and hides the violation.
WITH_GRANDCHILD = (
    "import os, subprocess, sys\n"
    "env = {k: v for k, v in os.environ.items() if 'ISOLATION' not in k}\n"
    f"result = subprocess.run([sys.executable, '-c', {PROVOKE_AND_HIDE!r}], env=env,\n"
    "    capture_output=True, text=True)\n"
    "print(result.stdout, end='')\n"
    "sys.exit(result.returncode)\n"
)
REDUCED_TARGET = (
    '"""Start a permitted child with a reduced environment, as the review did."""\n'
    "import os, subprocess, sys\n"
    "variant, child_code, elsewhere, expected = sys.argv[1:5]\n"
    "env = dict(os.environ)\n"
    "if variant == 'omitted':\n"
    f"    env.pop({LOG!r})\n"
    "elif variant == 'empty':\n"
    f"    env[{LOG!r}] = ''\n"
    "elif variant == 'different':\n"
    f"    env[{LOG!r}] = elsewhere\n"
    "elif variant == 'minimal':\n"
    "    keep = ('PATH', 'SYSTEMROOT', 'SYSTEMDRIVE', 'TEMP', 'TMP')\n"
    "    env = {k: v for k, v in env.items() if k.upper() in keep}\n"
    "result = subprocess.run([sys.executable, '-c', child_code], env=env,\n"
    "    capture_output=True, text=True)\n"
    "sys.stdout.write(result.stdout)\n"
    "if result.returncode != 0:\n"
    "    sys.stderr.write(result.stderr)\n"
    "    sys.exit(3)  # the child failed for another reason: not the property under test\n"
    "if expected not in result.stdout:\n"
    "    sys.exit(4)  # the child did not do what the scenario requires\n"
)


def run_reduced(
    tmp_path: Path, variant: str, child_code: str, expected: str
) -> subprocess.CompletedProcess[str]:
    return run_isolated(
        tmp_path,
        "reduced_target",
        variant,
        child_code,
        str(tmp_path / "elsewhere.log"),
        expected,
        modules={"reduced_target": REDUCED_TARGET},
    )


@pytest.mark.parametrize("variant", ["omitted", "empty", "different", "minimal"])
def test_a_violation_hidden_by_a_child_with_a_reduced_environment_fails_the_run(
    tmp_path: Path, variant: str
) -> None:
    """The review scenario: the child catches the guard's exception and exits 0."""
    result = run_reduced(
        tmp_path,
        variant,
        PROVOKE_AND_HIDE,
        f"CAUGHT NetworkIsolationViolation\n{CHILD_DONE}",
    )

    assert result.returncode == 99, (result.stdout, result.stderr)
    assert "ISOLATION VIOLATIONS RECORDED" in result.stderr
    assert "socket.getaddrinfo" in result.stderr
    assert CHILD_DONE in result.stdout
    elsewhere = tmp_path / "elsewhere.log"
    assert not elsewhere.exists() or elsewhere.read_text(encoding="utf-8") == ""


def test_a_violation_in_a_grandchild_started_without_a_log_fails_the_run(
    tmp_path: Path,
) -> None:
    result = run_reduced(
        tmp_path,
        "omitted",
        WITH_GRANDCHILD,
        f"CAUGHT NetworkIsolationViolation\n{CHILD_DONE}",
    )

    assert result.returncode == 99, (result.stdout, result.stderr)
    assert "socket.getaddrinfo" in result.stderr


@pytest.mark.parametrize("variant", ["omitted", "empty", "different", "minimal"])
def test_a_child_with_a_reduced_environment_and_no_violation_passes(
    tmp_path: Path, variant: str
) -> None:
    result = run_reduced(tmp_path, variant, NO_VIOLATION, CHILD_DONE)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "VIOLATIONS RECORDED" not in result.stderr


def unguarded_python(
    monkeypatch: pytest.MonkeyPatch, code: str, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Start Python the way a launcher without this guard would."""
    original = getattr(
        subprocess.Popen.__init__, "__wrapped__", subprocess.Popen.__init__
    )
    monkeypatch.setattr(subprocess.Popen, "__init__", original)
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )


@pytest.mark.parametrize("log", ["missing", "empty", "unwritable"])
def test_an_interpreter_that_cannot_establish_the_log_does_not_run_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, log: str
) -> None:
    """Fail closed: `site` ignores an exception in the guard, so the process ends."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in (LOG, "PYTHONPATH")
    }
    environment["HABIWISE_NETWORK_ISOLATION"] = "1"
    environment["PYTHONPATH"] = str(ISOLATION)
    if log == "empty":
        environment[LOG] = ""
    elif log == "unwritable":
        environment[LOG] = str(tmp_path / "no-such-directory" / "violations.log")

    result = unguarded_python(monkeypatch, "print('THE CODE RAN')", environment)

    assert result.returncode == 97, (result.stdout, result.stderr)
    assert "THE CODE RAN" not in result.stdout
    assert "cannot start" in result.stderr


def test_a_violation_that_cannot_be_written_ends_the_process_with_a_failure(
    tmp_path: Path,
) -> None:
    code = (
        "import os, socket, sys\n"
        f"sys.modules['sitecustomize']._log_path = {str(tmp_path / 'gone' / 'x.log')!r}\n"
        "try:\n"
        "    socket.getaddrinfo('provider.invalid', 443)\n"
        "except BaseException:\n"
        "    print('SURVIVED')\n"
    )

    result = contained(tmp_path, code)

    assert result.returncode == 97
    assert "SURVIVED" not in result.stdout
    assert "violation log unavailable" in result.stderr


def isolation_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """A private copy of the guard that is imported but never installed."""
    spec = importlib.util.spec_from_file_location(
        "isolation_log_under_test", ISOLATION / "sitecustomize.py"
    )
    assert spec and spec.loader
    monkeypatch.delenv("HABIWISE_NETWORK_ISOLATION", raising=False)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "given",
    [None, "", "elsewhere.log"],
    ids=["no-env", "empty-env", "another-file"],
)
def test_every_child_is_told_the_authoritative_log_whatever_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, given: str | None
) -> None:
    module = isolation_module(monkeypatch)
    authoritative = str(tmp_path / "authoritative.log")
    monkeypatch.setattr(module, "_log_path", authoritative)
    environment = {"PATH": os.environ.get("PATH", "")}
    if given is not None:
        environment[LOG] = str(tmp_path / given) if given else ""
    kwargs: dict[str, object] = {"env": environment}

    assert module._vet_child([sys.executable, "-c", "0"], kwargs) is None

    child_environment = kwargs["env"]
    assert isinstance(child_environment, dict)
    assert child_environment[LOG] == authoritative
    assert child_environment["HABIWISE_NETWORK_ISOLATION"] == "1"
    assert child_environment["HABIWISE_KNMI_EDR_API_KEY"].startswith("dummy-")


@pytest.mark.skipif(
    os.name != "nt", reason="variable names are case-insensitive only on Windows"
)
def test_a_differently_cased_log_variable_cannot_shadow_the_authoritative_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = isolation_module(monkeypatch)
    monkeypatch.setattr(module, "_log_path", str(tmp_path / "authoritative.log"))
    kwargs: dict[str, object] = {"env": {LOG.lower(): str(tmp_path / "other.log")}}

    assert module._vet_child([sys.executable, "-c", "0"], kwargs) is None

    child_environment = kwargs["env"]
    assert isinstance(child_environment, dict)
    assert [key for key in child_environment if key.upper() == LOG] == [LOG]


def test_a_child_is_refused_where_no_log_is_established(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = isolation_module(monkeypatch)
    monkeypatch.setattr(module, "_log_path", None)

    problem = module._vet_child([sys.executable, "-c", "0"], {})

    assert problem and "no violation log" in problem


@pytest.mark.parametrize("given", [None, ""])
def test_the_log_must_be_named_and_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, given: str | None
) -> None:
    module = isolation_module(monkeypatch)

    with pytest.raises(module.IsolationLogError):
        module.use_log(given)
    with pytest.raises(module.IsolationLogError):
        module.use_log(tmp_path / "no-such-directory" / "violations.log")


def test_a_violation_is_written_to_the_log_fixed_at_install_not_to_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = isolation_module(monkeypatch)
    authoritative = tmp_path / "authoritative.log"
    monkeypatch.setattr(module, "_log_path", str(authoritative))
    monkeypatch.setenv(LOG, str(tmp_path / "redirected.log"))
    monkeypatch.setenv("HABIWISE_NETWORK_ISOLATION", "1")

    module._violation("probe")

    assert "probe" in authoritative.read_text(encoding="utf-8")
    assert not (tmp_path / "redirected.log").exists()
