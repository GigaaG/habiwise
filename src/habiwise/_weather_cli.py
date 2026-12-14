"""Shared terminal formatting for weather observation commands."""

import os
from datetime import datetime

from habiwise.knmi_edr import API_KEY_ENV


def utc_timestamp(instant: datetime) -> str:
    return instant.isoformat().replace("+00:00", "Z")


def safe_label(value: str) -> str:
    key = os.environ.get(API_KEY_ENV)
    if key:
        value = value.replace(key, "[redacted]")
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)
