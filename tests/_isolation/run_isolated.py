"""Run one habiwise module under verified, fail-closed network isolation.

    python tests/_isolation/run_isolated.py habiwise.observation_archive_cli ARGS...
    python tests/_isolation/run_isolated.py scripts/benchmark_recovery.py ARGS...
    python tests/_isolation/run_isolated.py pytest ARGS...

Before the target runs, this wrapper
1. replaces any real KNMI credential with a dummy value, in this process and in
   every child it could start,
2. installs the guard, and
3. proves it works: each attempted DNS lookup, TCP connect, UDP send, MQTT-style
   connect and unauthorized child process (a shell, an unknown program, an
   unverified PowerShell command, a Python child started with -I, -E or -S) must
   raise `NetworkIsolationViolation`, and a permitted Python child must start
   guarded with dummy credentials even when its environment tries to disable that.
Only then is the target imported and run. Any recorded violation, even one that
the target caught, ends the run with a nonzero status.
"""

import os
import runpy
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ["HABIWISE_NETWORK_ISOLATION"] = "1"
os.environ["PYTHONPATH"] = os.pathsep.join(
    filter(None, [str(HERE), os.environ.get("PYTHONPATH", "")])
)
# Child processes are never broadly enabled. The guard permits only a Python
# child that still loads the guard and, for the PowerShell helper tests, one
# verified fake-executable script; see tests/_isolation/sitecustomize.py.
log = Path(tempfile.mkdtemp(prefix="habiwise-isolation-")) / "violations.log"
os.environ["HABIWISE_ISOLATION_LOG"] = str(log)
sys.path.insert(0, str(HERE))
for _key in ("HABIWISE_KNMI_EDR_API_KEY", "HABIWISE_KNMI_NOTIFICATION_API_KEY"):
    os.environ[_key] = "dummy-" + _key.split("_")[-3].lower() + "-key-not-real"
os.environ["HABIWISE_CREDENTIALS_FILE"] = ""  # no real credential file is read
for _key in (
    "HABIWISE_ZONNEPLAN_ACCESS_TOKEN",
    "HABIWISE_ZONNEPLAN_REFRESH_TOKEN",
    "HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT",
):
    os.environ.pop(_key, None)
_launch = subprocess.run  # the guard blocks this later, so use it for the proof first


def _expect_blocked(label: str, action: Callable[[], object]) -> None:
    try:
        action()
    except Violation:
        return
    except BaseException as error:  # a different failure is not proof of isolation
        raise SystemExit(f"isolation self-check {label}: wrong error {error!r}")
    raise SystemExit(f"isolation self-check {label}: NOT BLOCKED")


def verify() -> None:
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _expect_blocked("dns", lambda: socket.getaddrinfo("provider.invalid", 443))
        _expect_blocked(
            "gethostbyname", lambda: socket.gethostbyname("provider.invalid")
        )
        _expect_blocked("tcp", lambda: tcp.connect(("192.0.2.1", 443)))
        _expect_blocked("tcp loopback", lambda: tcp.connect(("127.0.0.1", 9)))
        _expect_blocked("udp", lambda: udp.sendto(b"x", ("192.0.2.1", 9)))
        _expect_blocked(
            "create_connection", lambda: socket.create_connection(("192.0.2.1", 1883))
        )
        _expect_blocked(
            "unauthorized program", lambda: subprocess.run(["not-an-approved-program"])
        )
        _expect_blocked("shell", lambda: subprocess.run("echo x", shell=True))
        _expect_blocked("os.system", lambda: os.system("echo x"))
        _expect_blocked(
            "python -I child",
            lambda: subprocess.run([sys.executable, "-I", "-c", "0"]),
        )
        _expect_blocked(
            "python -S child",
            lambda: subprocess.run([sys.executable, "-S", "-c", "0"]),
        )
        _expect_blocked(
            "python -E child",
            lambda: subprocess.run([sys.executable, "-E", "-c", "0"]),
        )
        _expect_blocked(
            "unverified powershell",
            lambda: subprocess.run(["powershell", "-Command", "exit 0"]),
        )
    finally:
        udp.close()
        tcp.close()
    import urllib.request

    _expect_blocked(
        "http",
        lambda: urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            "https://provider.invalid/"
        ),
    )
    try:
        import paho.mqtt.client as mqtt
        from paho.mqtt.enums import CallbackAPIVersion

        client = mqtt.Client(CallbackAPIVersion.VERSION2)
        _expect_blocked("mqtt", lambda: client.connect("provider.invalid", 8883))
    except ImportError:
        pass
    left, right = socket.socketpair()
    left.close()
    right.close()


def precheck() -> None:
    """Confirm the patches are in place before any probe could touch a network."""
    wrapped = all(
        hasattr(getattr(socket.socket, name), "__wrapped__")
        for name in ("connect", "connect_ex", "sendto")
    )
    resolvers = all(
        getattr(socket, name).__name__ == "refuse"
        for name in ("getaddrinfo", "gethostbyname")
    )
    if not (wrapped and resolvers and getattr(socket, "_habiwise_isolated", False)):
        raise SystemExit("isolation is not installed: refusing to run")


def child_proof() -> None:
    """A real child interpreter must start already isolated and credential-safe."""
    code = (
        "import os, socket, sys\n"
        "ok = getattr(socket, '_habiwise_isolated', False)\n"
        "keys = [os.environ.get(k, '') for k in ('HABIWISE_KNMI_EDR_API_KEY',"
        " 'HABIWISE_KNMI_NOTIFICATION_API_KEY')]\n"
        "sys.exit(0 if ok and all(k.startswith('dummy-') for k in keys) else 7)\n"
    )
    result = _launch([sys.executable, "-c", code], env=os.environ.copy())
    if result.returncode != 0:
        raise SystemExit(
            "isolation self-check child: a child interpreter is not isolated"
        )


GRANDCHILD = (
    "import socket\n"
    "try:\n"
    "    socket.socket().connect(('192.0.2.12', 9))\n"
    "except BaseException as error:\n"
    "    raise SystemExit(0 if type(error).__name__ == 'NetworkIsolationViolation' else 7)\n"
    "raise SystemExit(8)\n"
)
CHILD = (
    "import os, socket, subprocess, sys\n"
    "ok = getattr(socket, '_habiwise_isolated', False)\n"
    "keys = [os.environ.get(k, '') for k in ('HABIWISE_KNMI_EDR_API_KEY',"
    " 'HABIWISE_KNMI_NOTIFICATION_API_KEY')]\n"
    "try:\n"
    "    socket.socket().connect(('192.0.2.11', 9))\n"
    "except BaseException as error:\n"
    "    blocked = type(error).__name__ == 'NetworkIsolationViolation'\n"
    "else:\n"
    "    blocked = False\n"
    # The grandchild is started with an environment that has no log at all.
    "bare = {k: v for k, v in os.environ.items() if 'ISOLATION' not in k}\n"
    f"grand = subprocess.run([sys.executable, '-c', {GRANDCHILD!r}], env=bare).returncode\n"
    "sys.exit(0 if ok and blocked and grand == 0 and "
    "all(k.startswith('dummy-') for k in keys) else 7)\n"
)


def permitted_child_proof() -> None:
    """Permitted children start guarded and report to this run, whatever their environment.

    A child, and the grandchild it starts, each cause a violation that they catch
    and hide. Both must nevertheless appear in this run's log, whether the child's
    environment omits the log, empties it, names another file or is bare.
    """
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in ("PYTHONPATH", "HABIWISE_NETWORK_ISOLATION")
    }
    elsewhere = log.with_name("elsewhere.log")
    variants = {
        "omitted": {k: v for k, v in base.items() if k != "HABIWISE_ISOLATION_LOG"},
        "empty": {**base, "HABIWISE_ISOLATION_LOG": ""},
        "different": {**base, "HABIWISE_ISOLATION_LOG": str(elsewhere)},
        "bare": {
            k: v
            for k, v in base.items()
            if k.upper() in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP")
        },
    }
    for name, environment in variants.items():
        # An environment that tries to switch the guard off: the guard must repair it.
        environment["HABIWISE_KNMI_EDR_API_KEY"] = "real-looking-key-to-replace"
        log.write_text("", encoding="utf-8")
        result = subprocess.run([sys.executable, "-c", CHILD], env=environment)
        recorded = log.read_text(encoding="utf-8")
        if result.returncode != 0:
            raise SystemExit(
                f"isolation self-check {name} child: a permitted child interpreter "
                "did not start guarded"
            )
        if "192.0.2.11" not in recorded or "192.0.2.12" not in recorded:
            raise SystemExit(
                f"isolation self-check {name} child: its violations were not "
                "reported to this run"
            )
    if elsewhere.exists() and elsewhere.read_text(encoding="utf-8"):
        raise SystemExit("isolation self-check: a child reported to a log of its own")
    # The proofs provoked violations on purpose: only the target's count.
    log.write_text("", encoding="utf-8")


if __name__ == "__main__":
    # The child proof runs first: it needs a launcher that the guard will block.
    child_proof()
    import sitecustomize  # noqa: E402  (installs the guard: the flag is set)

    Violation = sitecustomize.NetworkIsolationViolation
    # This run owns the log it created above. When this wrapper is itself a child
    # (a nested boundary), it reports through its own exit status, not the parent's.
    sitecustomize.use_log(log)
    sitecustomize.install()  # idempotent
    precheck()
    verify()
    # The self-checks provoked violations on purpose: only the target's count.
    log.write_text("", encoding="utf-8")
    permitted_child_proof()
    target, *rest = sys.argv[1:]
    sys.argv = [target, *rest]
    code = 0
    try:
        if target.endswith(".py"):  # a script, such as scripts/benchmark_*.py
            sys.path.insert(0, str(Path(target).resolve().parent))
            runpy.run_path(target, run_name="__main__")
        else:
            runpy.run_module(target, run_name="__main__", alter_sys=True)
    except SystemExit as stop:
        code = (
            stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
        )
    recorded = log.read_text(encoding="utf-8") if log.exists() else ""
    if recorded:
        print("ISOLATION VIOLATIONS RECORDED:\n" + recorded, file=sys.stderr)
        code = code or 99
    sys.exit(code)
