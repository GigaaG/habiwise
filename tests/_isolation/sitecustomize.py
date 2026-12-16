"""Fail-closed network isolation for test children and ad-hoc reproductions.

Python imports this module at start-up when its directory is on PYTHONPATH, so a
child process of the test suite is isolated before any application code runs.
The guard raises `NetworkIsolationViolation`, a `BaseException`, so a handler
written as `except Exception` cannot swallow it. Every violation is also
recorded in the file named by HABIWISE_ISOLATION_LOG, so a violation that was
caught by a bare handler is still visible afterwards.

The guard blocks, in this process:
* DNS resolution (the `socket` module and `_socket`),
* socket connections, connectionless sends and message sends (TCP, UDP, TLS,
  HTTP and MQTT clients all end here),
* creation of new processes, except the narrow, verified cases below. A child
  could be a program without a guard, so everything else is refused.
  The platform query that could start one is resolved, without a process, before
  the guard starts (see `_warm_platform_cache`).

Permitted children (see `_vet_child`), and nothing else:
* a Python interpreter, the one running this process, started in a mode that
  still loads this guard. `-I`, `-E` and `-S` (also inside a short-option
  cluster) are refused, because they skip `PYTHONPATH` or `site` and the child
  would start unguarded. The child's environment is rewritten so the guard is
  enabled, `PYTHONPATH` leads with this directory and the KNMI keys are dummies.
  The child blocks processes in the same way: it may start only these cases too.
* Windows PowerShell running one script file whose first line is a marker
  `# habiwise-isolation-allow: fake-uv` (a script that defines a fake `uv`
  function and starts nothing else) or `policy-probe` (a script that only exits).
  PowerShell itself is not guarded: this case is allowed because the script is
  verified before it runs, not because the child is isolated.

This is a test harness that prevents accidental provider contact. It is not an
operating-system sandbox: native code in the process, or a program it starts that
this module does not know about, is outside it. Do not run provider-capable code
outside the harness.

Loopback pairs made by `socket.socketpair` stay available: Windows implements
them with a temporary loopback connection.
"""

import _socket
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any, NoReturn

ENABLE = "HABIWISE_NETWORK_ISOLATION"
LOG = "HABIWISE_ISOLATION_LOG"
HERE = Path(__file__).resolve().parent
MARKER = "# habiwise-isolation-allow:"
POWERSHELL = frozenset({"powershell", "powershell.exe", "pwsh", "pwsh.exe"})
KEYS = ("HABIWISE_KNMI_EDR_API_KEY", "HABIWISE_KNMI_NOTIFICATION_API_KEY")
_pair = ContextVar("habiwise_socketpair", default=False)


class NetworkIsolationViolation(BaseException):
    """Raised for any attempted network use. Not an `Exception` on purpose."""


def _violation(what: str) -> NetworkIsolationViolation:
    message = f"NETWORK ISOLATION VIOLATION: {what}"
    path = os.environ.get(LOG)
    if path:
        with open(path, "a", encoding="utf-8") as log:
            log.write(message + "\n")
    return NetworkIsolationViolation(message)


def _blocked(name: str) -> Callable[..., NoReturn]:
    def refuse(*args: object, **kwargs: object) -> NoReturn:
        raise _violation(name)

    return refuse


def _guard_connect(name: str, operation: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(operation)
    def guarded(client: socket.socket, /, *args: Any, **kwargs: Any) -> Any:
        if client.family in (socket.AF_INET, socket.AF_INET6):
            address = args[0] if args else None
            loopback = (
                _pair.get()
                and name == "connect"
                and isinstance(address, tuple)
                and address
                and address[0] in ("127.0.0.1", "::1")
            )
            if not loopback:
                raise _violation(f"socket.{name} {address!r}")
        return operation(client, *args, **kwargs)

    return guarded


def _allow_pair(operation: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(operation)
    def pair(*args: Any, **kwargs: Any) -> Any:
        token = _pair.set(True)
        try:
            return operation(*args, **kwargs)
        finally:
            _pair.reset(token)

    return pair


def _warm_platform_cache() -> None:
    """Resolve `platform.uname()` once, without starting any process.

    `paho.mqtt.client` asks `platform.system()` when it is imported. Where the
    Windows WMI query fails, the standard library falls back to starting `cmd /c
    ver`, which the guard forbids, so the import itself would end in a violation.
    The answer is cached before the guard installs. The fallback is replaced by a
    stub while the cache is filled, so no process is started even on such a host
    (the version text is then simply unknown, which nothing here uses).
    """
    import platform

    fallback = getattr(platform, "_syscmd_ver", None)
    if fallback is not None:
        platform._syscmd_ver = lambda system="", release="", version="", *a, **k: (  # type: ignore[attr-defined]
            system,
            release,
            version,
        )
    try:
        platform.uname()
    finally:
        if fallback is not None:
            platform._syscmd_ver = fallback  # type: ignore[attr-defined]


def _same_program(first: str, second: str) -> bool:
    def normal(value: str) -> str:
        return os.path.normcase(os.path.realpath(shutil.which(value) or value))

    return normal(first) == normal(second)


def _python_options_are_safe(argv: list[str]) -> str | None:
    """Why a Python command line would start without this guard, or None."""
    index = 1
    while index < len(argv):
        option = argv[index]
        if option.startswith("--") or not option.startswith("-") or option == "-":
            break  # a long option, the script, or standard input
        for position, letter in enumerate(option[1:], start=1):
            if letter in "IES":
                return f"python option -{letter} would skip the isolation guard"
            if letter in "cm":
                return None  # the rest is the program: no more interpreter options
            if letter in "XW":  # takes a value: rest of the cluster or next argument
                if position == len(option) - 1:
                    index += 1
                break
        index += 1
    return None


def _powershell_script_is_verified(argv: list[str]) -> str | None:
    """Why a PowerShell command line is not the verified fake-executable case."""
    shape = ["-NoProfile", "-NonInteractive", "-File"]
    if argv[1:4] != shape or len(argv) != 5:
        return "powershell may only run `-NoProfile -NonInteractive -File <script>`"
    try:
        lines = Path(argv[4]).read_text(encoding="utf-8").splitlines()
    except OSError:
        return "the powershell script cannot be read for verification"
    first = lines[0].strip() if lines else ""
    if not first.startswith(MARKER):
        return "the powershell script does not carry the isolation marker"
    purpose = first[len(MARKER) :].strip()
    if purpose == "policy-probe":
        return None if len(lines) <= 3 else "a policy probe must only exit"
    if purpose == "fake-uv" and any(
        line.lstrip().startswith("function uv") for line in lines
    ):
        return None
    return "the powershell script is not a verified fake executable"


def _vet_child(command: object, kwargs: dict[str, Any]) -> str | None:
    """Return why this child process is refused, or None after fixing its environment."""
    if kwargs.get("shell"):
        return "a shell command line is never permitted"
    if not isinstance(command, (list, tuple)) or not command:
        return "a child process needs an explicit argument list"
    argv = [os.fspath(item) for item in command]
    program = argv[0]
    if kwargs.get("executable") is not None:
        return "an explicit executable override is not permitted"
    if _same_program(program, sys.executable):
        problem = _python_options_are_safe(argv)
        if problem:
            return problem
        env = dict(os.environ if kwargs.get("env") is None else kwargs["env"])
        env[ENABLE] = "1"
        env.pop("HABIWISE_ISOLATION_PROCESSES", None)  # no setting weakens the guard
        env["PYTHONPATH"] = os.pathsep.join(
            [str(HERE), *[p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]]
        )
        scrub_credentials(env)
        kwargs["env"] = env
        return None
    if os.path.basename(program).lower() in POWERSHELL:
        return _powershell_script_is_verified(argv)
    return f"unauthorized child process {os.path.basename(program)!r}"


def _guarded_popen(original: Callable[..., None]) -> Callable[..., None]:
    @wraps(original)
    def popen(self: Any, args: Any, *rest: Any, **kwargs: Any) -> None:
        if rest:
            raise _violation("subprocess.Popen with positional options")
        problem = _vet_child(args, kwargs)
        if problem:
            raise _violation(f"subprocess.Popen refused: {problem}")
        original(self, args, **kwargs)

    return popen


def install() -> None:
    """Install the guard in this process. Idempotent."""
    if getattr(socket, "_habiwise_isolated", False):
        return
    _warm_platform_cache()
    socket._habiwise_isolated = True  # type: ignore[attr-defined]
    socket.socketpair = _allow_pair(socket.socketpair)
    for name in ("connect", "connect_ex", "sendto", "sendmsg", "sendmsg_afalg"):
        operation = getattr(socket.socket, name, None)
        if operation is not None:
            setattr(socket.socket, name, _guard_connect(name, operation))
    for module in (socket, _socket):
        for name in (
            "getaddrinfo",
            "gethostbyname",
            "gethostbyname_ex",
            "gethostbyaddr",
            "getnameinfo",
        ):
            if hasattr(module, name):
                setattr(module, name, _blocked(f"{module.__name__}.{name}"))
    subprocess.Popen.__init__ = _guarded_popen(subprocess.Popen.__init__)  # type: ignore[method-assign]
    for name in ("system", "startfile", "popen"):
        if hasattr(os, name):
            setattr(os, name, _blocked(f"os.{name}"))
    for name in dir(os):
        if name.startswith(("exec", "spawn", "posix_spawn")):
            setattr(os, name, _blocked(f"os.{name}"))


def scrub_credentials(environment: dict[str, str] | None = None) -> None:
    """Replace configured KNMI keys with obviously fake values."""
    target = os.environ if environment is None else environment
    for key in KEYS:
        target[key] = "dummy-" + key.split("_")[-3].lower() + "-key-not-real"


if os.environ.get(ENABLE) == "1":
    install()
    scrub_credentials()
    sys.modules.setdefault("habiwise_isolation", sys.modules[__name__])
