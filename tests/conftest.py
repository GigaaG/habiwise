"""Keep automated tests offline from collection through teardown."""

import socket
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from typing import Concatenate, Never, ParamSpec, TypeVar

import pytest

_P = ParamSpec("_P")
_R = TypeVar("_R")
_socketpair_active = ContextVar("socketpair_active", default=False)


def _block_network(*args: object, **kwargs: object) -> Never:
    pytest.fail(
        "Network access is disabled during pytest. Mock the provider transport."
    )


def _guard_socket(
    operation: Callable[Concatenate[socket.socket, _P], _R],
) -> Callable[Concatenate[socket.socket, _P], _R]:
    @wraps(operation)
    def guarded(client: socket.socket, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        if client.family in (socket.AF_INET, socket.AF_INET6):
            address = args[0] if args else None
            if not (
                _socketpair_active.get()
                and operation.__name__ == "connect"
                and isinstance(address, tuple)
                and address
                and address[0] in ("127.0.0.1", "::1")
            ):
                _block_network()
        return operation(client, *args, **kwargs)

    return guarded


def _allow_socketpair(
    operation: Callable[_P, _R],
) -> Callable[_P, _R]:
    @wraps(operation)
    def create_pair(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        # Windows can implement socketpair with its own loopback listener.
        token = _socketpair_active.set(True)
        try:
            return operation(*args, **kwargs)
        finally:
            _socketpair_active.reset(token)

    return create_pair


def pytest_configure(config: pytest.Config) -> None:
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setattr(socket, "socketpair", _allow_socketpair(socket.socketpair))
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        operation = getattr(socket.socket, name, None)
        if operation is not None:
            patch.setattr(socket.socket, name, _guard_socket(operation))
    for name in (
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getnameinfo",
    ):
        patch.setattr(socket, name, _block_network)
