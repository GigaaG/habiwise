"""Keep automated tests offline from collection through teardown."""

import os
import shutil
import socket
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Concatenate, Never, ParamSpec, TypeVar
from unittest.mock import Mock

import pytest

from habiwise import _credentials, _time_cli, knmi_edr, knmi_notifications
from habiwise.observation_archive import ObservationArchive
from habiwise.time_integrity import Assessment, Evidence, SyncEvidence, TimeGuard

# Shared test helpers live beside the tests; importlib mode does not add this directory.
sys.path.insert(0, str(Path(__file__).parent))

from _time_support import Clocks  # noqa: E402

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


_ISOLATION = Path(__file__).parent / "_isolation"
_KNMI_KEYS = ("HABIWISE_KNMI_EDR_API_KEY", "HABIWISE_KNMI_NOTIFICATION_API_KEY")
_GROWATT_KEYS = ("HABIWISE_GROWATT_TOKEN", "HABIWISE_GROWATT_SERVER")
_ZONNEPLAN_KEYS = (
    "HABIWISE_ZONNEPLAN_ACCESS_TOKEN",
    "HABIWISE_ZONNEPLAN_REFRESH_TOKEN",
    "HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT",
)
_LOG = "HABIWISE_ISOLATION_LOG"
_OWN_LOG = pytest.StashKey[Path]()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail a plain run in which a guarded child recorded a violation."""
    log = session.config.stash.get(_OWN_LOG, None)
    if log is not None and log.exists() and log.read_text(encoding="utf-8").strip():
        print(
            "\nISOLATION VIOLATIONS RECORDED:\n" + log.read_text(encoding="utf-8"),
            file=sys.stderr,
        )
        session.exitstatus = 99


def pytest_configure(config: pytest.Config) -> None:
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    # No real credential may reach a test or any child process. Tests that need a
    # key set an obviously fake one themselves. Children also start isolated:
    # tests/_isolation/sitecustomize.py runs in every Python child that inherits
    # this environment and blocks DNS, sockets and new processes there.
    for name in _KNMI_KEYS + _ZONNEPLAN_KEYS + _GROWATT_KEYS:
        patch.delenv(name, raising=False)
    # An empty path disables the optional credential file, so a developer's real
    # `.local.env` can never be read. Tests that exercise the file pass a path.
    patch.setenv("HABIWISE_CREDENTIALS_FILE", "")
    patch.setenv("HABIWISE_NETWORK_ISOLATION", "1")
    # A guarded child must be able to report a violation. The isolation wrapper
    # (what CI runs) supplies the log and checks it. A plain `pytest` run creates
    # one and fails the session at the end if a child recorded a violation.
    if not os.environ.get(_LOG):
        directory = tempfile.mkdtemp(prefix="habiwise-isolation-")
        config.add_cleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        patch.setenv(_LOG, str(Path(directory, "violations.log")))
        config.stash[_OWN_LOG] = Path(directory, "violations.log")
    patch.setenv(
        "PYTHONPATH",
        os.pathsep.join(filter(None, [str(_ISOLATION), os.environ.get("PYTHONPATH")])),
    )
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


class _EvidenceBlindGuard(TimeGuard):
    """A synchronized guard that ignores archive evidence, for unrelated tests.

    Unrelated tests stamp the archive with their own fake clocks, which a guard
    reading the real clock would rightly call inconsistent. Time-integrity tests
    never use this class: they pass explicit guards or the production factory.
    """

    def assess(self, evidence: Evidence | None = None) -> Assessment:
        return super().assess(Evidence())


@pytest.fixture(autouse=True)
def no_registered_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test without session secrets registered for redaction."""
    monkeypatch.setattr(_credentials, "_registered", set())


@pytest.fixture(autouse=True)
def synchronized_clock_for_unrelated_tests() -> Iterator[None]:
    """Keep command tests independent of the host's real clock synchronization.

    The clock-trust gate has its own tests with explicit fake clocks and probes.
    """
    previous = _time_cli._factory[0]
    _time_cli.use_guard_factory(
        lambda archive, attested: _EvidenceBlindGuard(
            probe=lambda: SyncEvidence.SYNCHRONIZED, attested=attested
        )
    )
    yield
    _time_cli.use_guard_factory(previous)


# Fixtures shared by the clock-trust command tests.
@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    """Each command reads these clocks, as a new process would."""
    fake = Clocks()
    fake.install()
    monkeypatch.setattr("time.sleep", fake.run)  # waits advance both clocks
    return fake


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "time.sqlite3"


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Provider access that fails the test unless it is replaced."""
    guards = {
        "mqtt": Mock(side_effect=AssertionError("unexpected MQTT connection")),
        "edr": Mock(side_effect=AssertionError("unexpected EDR request")),
    }
    monkeypatch.setattr(knmi_notifications, "collect", guards["mqtt"])
    monkeypatch.setattr(knmi_edr, "fetch_ticks", guards["edr"])
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "dummy-edr-key-for-time-tests")
    monkeypatch.setenv(knmi_notifications.API_KEY_ENV, "dummy-notification-key")
    return guards


@pytest.fixture
def archive(database: Path) -> ObservationArchive:
    result = ObservationArchive(database)
    result.initialize()
    return result
