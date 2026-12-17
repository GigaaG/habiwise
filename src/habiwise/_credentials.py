"""Protection of the configured KNMI API keys in application-controlled output.

Two environment variables hold KNMI credentials: the EDR key and the
Notification API key. This module is the single place that names them, decides
whether a value contains one and removes one from a diagnostic. Selections that
contain a configured key are rejected before the archive is opened or any
provider is contacted. Whatever still reaches an output path is redacted.

An optional private credential file can supply the same variables (see
`local_credentials`). Another adapter can add its own session secrets, such as
rotating tokens, with `register_secret`; they are redacted like the KNMI keys.

The protection covers only these configured values and only the output and
persistence paths of this application. It does not detect arbitrary secrets and
cannot hide a value from the operating system, which can expose command-line
arguments to other local users, or from shell history and external tooling.
"""

import os
import sys
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from typing import TextIO

from habiwise import local_credentials

EDR_API_KEY_ENV = "HABIWISE_KNMI_EDR_API_KEY"
NOTIFICATION_API_KEY_ENV = "HABIWISE_KNMI_NOTIFICATION_API_KEY"
CREDENTIAL_ENVS = (EDR_API_KEY_ENV, NOTIFICATION_API_KEY_ENV)
REDACTED = "[redacted]"
EMBEDDED_KEY_DIAGNOSTIC = (
    "Check the KNMI EDR API key and station options. "
    "Provide values separately from the KNMI API keys."
)


_MIN_REGISTERED_LENGTH = 8  # a shorter value would corrupt unrelated output
_registered: set[str] = set()


def register_secret(value: str) -> None:
    """Redact a session secret, such as a token, from protected output as well."""
    if len(value) >= _MIN_REGISTERED_LENGTH:
        _registered.add(value)


def configured_secrets() -> tuple[str, ...]:
    """Return the configured, non-empty keys and registered secrets, longest first."""
    values = {os.environ.get(name, "") for name in CREDENTIAL_ENVS} | _registered
    return tuple(sorted((value for value in values if value), key=len, reverse=True))


def contains_secret(values: Iterable[str]) -> bool:
    """Check whether any value contains a configured key."""
    secrets = configured_secrets()
    return bool(secrets) and any(
        secret in value for value in values for secret in secrets
    )


def redact(value: str) -> str:
    """Replace every occurrence of a configured key with a fixed marker."""
    for secret in configured_secrets():
        value = value.replace(secret, REDACTED)
    return value


class _RedactingStream:
    """A text stream that removes configured keys from everything written to it.

    It is the last line of defence at the process boundary: call sites still
    format their own diagnostics, but a structured exception, a provider message
    or a record that was not formatted safely cannot reach the terminal with a
    configured key in it.

    Output contract:

    * Every complete occurrence of a configured key is replaced, including one
      that a caller splits across several `write` calls. To find it, the longest
      tail of a write that could still become a key is held back, per thread, and
      released with the next write of the same thread or when that thread leaves
      its outermost `protected_output` context. `flush` does not release it.
    * Holdback is per thread, so one invocation's text never joins another's.
      It is bounded by the longest configured key.
    * Text that never completes a key is released unchanged at the end of the
      context. Only complete keys are redacted: this is not secret detection.
    * Writes that bypass this object, such as `sys.stdout.buffer`, another file
      descriptor or a child process, are outside the guarantee.
    """

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._held: dict[int, str] = {}
        self._lock = threading.Lock()

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError(f"write() argument must be str, not {type(text).__name__}")
        thread = threading.get_ident()
        with self._lock:
            raw = self._held.pop(thread, "") + text
            cut = _where_the_held_back_tail_starts(raw)
            if cut < len(raw):
                self._held[thread] = raw[cut:]
            head = redact(raw[:cut])
            if head:
                self._stream.write(head)
        return len(text)

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def release(self, thread: int | None = None) -> None:
        """Write out what is held back for one thread, or for every thread."""
        with self._lock:
            held = (
                [self._held.pop(thread, "")]
                if thread is not None
                else list(self._held.values())
            )
            if thread is None:
                self._held.clear()
            rest = redact("".join(held))
            if rest:
                self._stream.write(rest)

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


def _where_the_held_back_tail_starts(text: str) -> int:
    """Index from which `text` must be held back because a key may still complete.

    The tail is the longest one that is a proper prefix of some key; a complete key
    that is also the start of a longer key therefore waits for the next write. A key
    that the cut would split moves the cut to the key's start.
    """
    secrets = configured_secrets()
    cut = len(text)
    for secret in secrets:
        for size in range(min(len(secret) - 1, len(text)), 0, -1):
            if text.endswith(secret[:size]):
                cut = min(cut, len(text) - size)
                break
    for secret in secrets:
        start = text.find(secret)
        while start != -1:
            if start < cut < start + len(secret):
                cut = start
            start = text.find(secret, start + 1)
    return cut


def _load_credential_file() -> None:
    """Let the optional credential file supply unset KNMI variables."""
    try:
        local_credentials.load_environment(CREDENTIAL_ENVS)
    except local_credentials.CredentialFileError as error:
        print(f"Credential file ignored: {error}", file=sys.stderr)


class _Protection:
    """The one pair of wrapped streams shared by every active context."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.depth = 0
        self.threads: dict[int, int] = {}
        self.saved: tuple[TextIO, TextIO] | None = None
        self.wrapped: tuple[_RedactingStream, _RedactingStream] | None = None


_protection = _Protection()


@contextmanager
def protected_output() -> Iterator[None]:
    """Redact configured keys on standard output and standard error.

    Supported execution pattern: any number of nested or overlapping contexts,
    in the same thread or in several threads, share one pair of wrapped streams.
    The first context to start installs them and the last one to finish restores
    the streams it replaced, and only if they are still the ones it installed.
    A context that ends first never uncovers another one's output. It does not
    swallow assertions, cancellation or any other exception.
    """
    thread = threading.get_ident()
    state = _protection
    with state.lock:
        if state.depth == 0:
            _load_credential_file()
            state.saved = (sys.stdout, sys.stderr)
            state.wrapped = (
                _RedactingStream(state.saved[0]),
                _RedactingStream(state.saved[1]),
            )
            sys.stdout, sys.stderr = state.wrapped
        state.depth += 1
        state.threads[thread] = state.threads.get(thread, 0) + 1
    try:
        yield
    finally:
        with state.lock:
            state.depth -= 1
            state.threads[thread] -= 1
            leaving = state.threads[thread] == 0
            if leaving:
                del state.threads[thread]
            wrapped, saved = state.wrapped, state.saved
            if wrapped is not None and (leaving or state.depth == 0):
                for stream in wrapped:
                    # A stream that was closed or replaced cannot take the text.
                    with suppress(OSError, ValueError):
                        stream.release(None if state.depth == 0 else thread)
            if state.depth == 0 and wrapped is not None and saved is not None:
                if sys.stdout is wrapped[0]:
                    sys.stdout = saved[0]
                if sys.stderr is wrapped[1]:
                    sys.stderr = saved[1]
                state.saved = state.wrapped = None
