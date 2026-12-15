"""Shared terminal formatting for weather observation commands."""

import sys
from datetime import datetime
from typing import TextIO

from habiwise._credentials import redact


def utc_timestamp(instant: datetime) -> str:
    return instant.isoformat().replace("+00:00", "Z")


def safe_label(value: str, *, stream: TextIO | None = None) -> str:
    """Redact configured KNMI keys, then make the text printable and encodable."""
    value = redact(value)
    value = "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)
    encoding = (sys.stdout if stream is None else stream).encoding
    if encoding is not None:
        return value.encode(encoding, errors="backslashreplace").decode(encoding)
    return value
