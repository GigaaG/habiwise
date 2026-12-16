"""Fail-closed network isolation for test children and ad-hoc reproductions.

Python imports this module at start-up when its directory is on PYTHONPATH, so a
child process of the test suite is isolated before any application code runs.
The guard raises `NetworkIsolationViolation`, a `BaseException`, so a handler
written as `except Exception` cannot swallow it. Every violation is also
recorded in a violation log, so a violation that was caught by a bare handler is
still visible afterwards.

The violation log is established once, when the guard installs, from
HABIWISE_ISOLATION_LOG, and is held in this module from then on. The guard never
installs without a named, writable log (it ends the process with status 97 instead,
because `site` would ignore an ordinary exception and leave the interpreter
unguarded). Every permitted child is started with that log forced into its
environment, whatever environment the caller passed: a missing, empty or different
value is replaced, so the report reaches the enclosing run through any number of
child generations. A violation that cannot be written ends the process with 97.
Only the nested validation boundaries (`run_isolated.py`, `contained.py`) re-point
the log with `use_log`, and report through their own exit status.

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
ZONNEPLAN_KEYS = (
    "HABIWISE_ZONNEPLAN_ACCESS_TOKEN",
    "HABIWISE_ZONNEPLAN_REFRESH_TOKEN",
    "HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT",
)
CREDENTIALS_FILE = "HABIWISE_CREDENTIALS_FILE"  # empty disables the credential file
REPORT_FAILED = 97  # exit status when the guard cannot establish or write its log
_pair = ContextVar("habiwise_socketpair", default=False)


class NetworkIsolationViolation(BaseException):
    """Raised for any attempted network use. Not an `Exception` on purpose."""


class IsolationLogError(BaseException):
    """The violation log required to report a violation cannot be established."""


# The authoritative violation log of this process and every Python descendant. It is
# fixed here, once, and is never re-read from the environment afterwards, so code
# that edits `os.environ` cannot redirect or silence the report. Only `use_log`
# changes it (see there).
_log_path: str | None = None


def use_log(path: str | os.PathLike[str] | None) -> None:
    """Make `path` the one violation log of this process and its descendants.

    The log must be named and appendable, or `IsolationLogError` is raised: a guard
    that cannot report is not allowed to run. This is called once from the
    environment at start-up (`install`). The only other callers are the nested
    validation boundaries, `run_isolated.py` and `contained.py`, which own a log of
    their own and report a violation through their own exit status.
    """
    target = os.fspath(path) if path else ""
    if not target:
        raise IsolationLogError(f"no violation log is named in {LOG}")
    target = os.path.abspath(target)
    try:
        with open(target, "a", encoding="utf-8"):
            pass
    except OSError as error:
        raise IsolationLogError(
            f"the violation log {target!r} cannot be written: {error}"
        ) from None
    global _log_path
    _log_path = target
    os.environ[LOG] = target


def _violation(what: str) -> NetworkIsolationViolation:
    message = f"NETWORK ISOLATION VIOLATION: {what}"
    try:
        if _log_path is None:
            raise OSError("no violation log was established")
        with open(_log_path, "a", encoding="utf-8") as log:
            log.write(message + "\n")
    except OSError as error:
        # A violation that cannot be reported must not be survivable by a handler
        # that swallows the exception: end the process with a failing status.
        sys.stderr.write(f"{message}\nviolation log unavailable: {error}\n")
        sys.stderr.flush()
        os._exit(REPORT_FAILED)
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


def _drop_env(env: dict[str, str], name: str) -> str | None:
    """Remove `name` from `env` and return its value.

    Windows treats variable names case-insensitively, so a caller's `habiwise_x`
    must not survive beside the `HABIWISE_X` that is set afterwards.
    """
    found: str | None = None
    for key in list(env):
        if key == name or (os.name == "nt" and key.upper() == name.upper()):
            found = env.pop(key)
    return found


def _set_env(env: dict[str, str], name: str, value: str) -> None:
    _drop_env(env, name)
    env[name] = value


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
        if _log_path is None:
            return "no violation log is established, so a child could not report"
        env = dict(os.environ if kwargs.get("env") is None else kwargs["env"])
        _set_env(env, ENABLE, "1")
        _drop_env(env, "HABIWISE_ISOLATION_PROCESSES")  # nothing weakens the guard
        previous = _drop_env(env, "PYTHONPATH") or ""
        _set_env(
            env,
            "PYTHONPATH",
            os.pathsep.join([str(HERE), *[p for p in previous.split(os.pathsep) if p]]),
        )
        # Whatever the caller passed (nothing, empty or another file), the child
        # reports to this process's log, and so does every generation after it.
        _set_env(env, LOG, _log_path)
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
    """Install the guard in this process. Idempotent.

    The violation log is established first and the installation is refused without
    one: a guard that could not report would let a swallowed violation pass.
    """
    if _log_path is None:
        use_log(os.environ.get(LOG))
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
    """Replace configured KNMI keys with fake values and disable the credential file."""
    target = os.environ if environment is None else environment
    for key in ZONNEPLAN_KEYS:
        if isinstance(target, dict):
            _drop_env(target, key)
        else:
            target.pop(key, None)
    if isinstance(target, dict):
        _set_env(target, CREDENTIALS_FILE, "")
    else:
        target[CREDENTIALS_FILE] = ""
    for key in KEYS:
        value = "dummy-" + key.split("_")[-3].lower() + "-key-not-real"
        if isinstance(target, dict):
            _set_env(target, key, value)
        else:
            target[key] = value


def _start() -> None:
    """Install at interpreter start-up, or end the process if that is impossible.

    `site` ignores an ordinary exception raised here and goes on, which would leave
    the interpreter running unguarded. So a failure is reported on standard error
    and the process is ended before any other code can run.
    """
    try:
        install()
    except IsolationLogError as error:
        sys.stderr.write(f"habiwise isolation cannot start: {error}\n")
        sys.stderr.flush()
        os._exit(REPORT_FAILED)
    scrub_credentials()
    sys.modules.setdefault("habiwise_isolation", sys.modules[__name__])


if os.environ.get(ENABLE) == "1":
    _start()
