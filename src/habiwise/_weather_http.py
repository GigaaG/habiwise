"""HTTP handling shared by on-demand station observation providers."""

import re
from datetime import UTC, timedelta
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


def retry_after(header: str | None) -> str:
    if header is None:
        return ""
    header = header.strip()
    if re.fullmatch(r"[0-9]{1,9}", header):
        return f" Retry after {int(header)} seconds."
    try:
        retry_at = parsedate_to_datetime(header)
        if retry_at.utcoffset() == timedelta(0):
            date = format_datetime(retry_at.astimezone(UTC), usegmt=True)
            if header == date:
                return f" Retry after {date}."
    except (ValueError, OverflowError):
        pass
    return ""
