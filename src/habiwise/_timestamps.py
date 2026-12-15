"""ISO 8601 offset validation shared by timestamp consumers."""

import re
from datetime import datetime

OFFSET_HOURS = r"[+-](?:[01][0-9]|2[0-3])"
OFFSET_MINUTE_OR_SECOND = r"[0-5][0-9]"
_ISO_OFFSET_AT_END = re.compile(
    rf"(?:Z|{OFFSET_HOURS}(?:(?P<separator>:?){OFFSET_MINUTE_OR_SECOND}"
    rf"(?:(?P=separator){OFFSET_MINUTE_OR_SECOND})?)?(?:[.,][0-9]+)?)\Z"
)


def parse_aware_iso_timestamp(timestamp: str) -> datetime:
    # datetime.fromisoformat normalizes some out-of-range offset components.
    if not _ISO_OFFSET_AT_END.search(timestamp):
        raise ValueError("Invalid UTC offset.")
    instant = datetime.fromisoformat(timestamp)
    if instant.utcoffset() is None:
        raise ValueError("An explicit UTC offset is required.")
    return instant
