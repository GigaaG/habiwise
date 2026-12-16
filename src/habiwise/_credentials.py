"""Protection of the configured KNMI API keys in application-controlled output.

Two environment variables hold KNMI credentials: the EDR key and the
Notification API key. This module is the single place that names them, decides
whether a value contains one and removes one from a diagnostic. Selections that
contain a configured key are rejected before the archive is opened or any
provider is contacted. Whatever still reaches an output path is redacted.

The protection covers only these two configured values and only the output and
persistence paths of this application. It does not detect arbitrary secrets and
cannot hide a value from the operating system, which can expose command-line
arguments to other local users, or from shell history and external tooling.
"""

import os
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import TextIO

EDR_API_KEY_ENV = "HABIWISE_KNMI_EDR_API_KEY"
NOTIFICATION_API_KEY_ENV = "HABIWISE_KNMI_NOTIFICATION_API_KEY"
CREDENTIAL_ENVS = (EDR_API_KEY_ENV, NOTIFICATION_API_KEY_ENV)
REDACTED = "[redacted]"
EMBEDDED_KEY_DIAGNOSTIC = (
    "Check the KNMI EDR API key and station options. "
    "Provide values separately from the KNMI API keys."
)


def configured_secrets() -> tuple[str, ...]:
    """Return the configured, non-empty KNMI keys, longest first."""
    values = {os.environ.get(name, "") for name in CREDENTIAL_ENVS}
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
    configured key in it. Each write is redacted whole, so a key that a caller
    splits across two writes is not matched. Application code writes whole
    messages.
    """

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def write(self, text: str) -> int:
        self._stream.write(redact(text))
        return len(text)

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


@contextmanager
def protected_output() -> Iterator[None]:
    """Redact configured keys on standard output and standard error."""
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _RedactingStream(out), _RedactingStream(err)
    try:
        yield
    finally:
        sys.stdout, sys.stderr = out, err
