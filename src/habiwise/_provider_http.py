"""HTTP handling shared by on-demand providers."""

import re
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime, parsedate_to_datetime
from http.client import HTTPMessage
from typing import IO
from urllib.request import HTTPRedirectHandler, Request


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> None:
        return None


def retry_after_value(header: str | None) -> datetime | timedelta | None:
    if header is None:
        return None
    header = header.strip()
    if re.fullmatch(r"[0-9]{1,9}", header):
        return timedelta(seconds=int(header))
    try:
        retry_at = parsedate_to_datetime(header)
        if retry_at.utcoffset() == timedelta(0):
            date = format_datetime(retry_at.astimezone(UTC), usegmt=True)
            if header == date:
                return retry_at.astimezone(UTC)
    except (ValueError, OverflowError):
        pass
    return None


def retry_after(header: str | None) -> str:
    value = retry_after_value(header)
    if isinstance(value, timedelta):
        return f" Retry after {int(value.total_seconds())} seconds."
    if isinstance(value, datetime):
        return f" Retry after {format_datetime(value, usegmt=True)}."
    return ""
