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
* creation of new processes, because a child could be a program without a guard.
  The platform query that could start one is resolved, without a process, before
  the guard starts (see `_warm_platform_cache`).

Loopback pairs made by `socket.socketpair` stay available: Windows implements
them with a temporary loopback connection.
"""

import _socket
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from typing import Any, NoReturn

ENABLE = "HABIWISE_NETWORK_ISOLATION"
LOG = "HABIWISE_ISOLATION_LOG"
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


def install(*, block_processes: bool = True) -> None:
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
    if block_processes:
        subprocess.Popen.__init__ = _blocked("subprocess.Popen")  # type: ignore[method-assign]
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
    install(block_processes=os.environ.get("HABIWISE_ISOLATION_PROCESSES", "1") == "1")
    scrub_credentials()
    sys.modules.setdefault("habiwise_isolation", sys.modules[__name__])
