"""Argument diagnostics that only emit parser-defined names and fixed text."""

import argparse
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Never

from habiwise._timestamps import parse_aware_iso_timestamp

REFUSED = 3  # exit status: the clock cannot be trusted for this operation

_TIMESTAMP_HINT = "Use an ISO 8601 timestamp with a valid UTC offset."
STATION_IDENTITY_HINT = "Use PROVIDER:STATION_ID."
_FALLBACK = "Invalid command or arguments. See --help for usage."
_RANGE_HINT = "Use a whole number from "
GROUP_ID_HINT = "Use the 16-digit group ID printed by the preview."
_GROUP_ID_LENGTH = 16


def group_id(value: str) -> str:
    """Accept only the shape of an acquisition-group fingerprint."""
    if len(value) != _GROUP_ID_LENGTH or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise argparse.ArgumentTypeError(GROUP_ID_HINT)
    return value


def bounded_whole_number(low: int, high: int) -> Callable[[str], int]:
    """Build an argument type that accepts a whole number within fixed bounds."""

    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError:
            number = low - 1
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{_RANGE_HINT}{low} to {high}.")
        return number

    return parse


def iso_timestamp(value: str) -> datetime:
    try:
        return parse_aware_iso_timestamp(value).astimezone(UTC)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(_TIMESTAMP_HINT) from None


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.fail(self._diagnostic(message))

    def fail(self, diagnostic: str) -> Never:
        """Exit with a diagnostic assembled from trusted text."""
        self.print_usage(sys.stderr)
        self.exit(2, f"{diagnostic}\n")

    def _diagnostic(self, message: str) -> str:
        # Argparse supplies free-form errors on Python 3.12. Match only known
        # shapes, discard values and use names from our own parser definitions.
        names = {
            "/".join(action.option_strings) or action.dest for action in self._actions
        }
        heading, _, detail = message.partition(": ")
        if heading == "unrecognized arguments":
            return "Unknown arguments. See --help for usage."
        if heading == "the following arguments are required":
            required = detail.split(", ")
            if all(name in names for name in required):
                return f"Missing required arguments. Provide {', '.join(required)}."
        if message.startswith("one of the arguments ") and message.endswith(
            " is required"
        ):
            options = (
                message.removeprefix("one of the arguments ")
                .removesuffix(" is required")
                .split()
            )
            if options and all(name in names for name in options):
                return f"Choose one of {' or '.join(options)}."

        if heading.startswith("argument "):
            name = heading.removeprefix("argument ")
            if name in names:
                if detail == _TIMESTAMP_HINT:
                    return f"Invalid timestamp for {name}.\n{_TIMESTAMP_HINT}"
                if detail.startswith(_RANGE_HINT):
                    return f"Invalid number for {name}. {detail}"
                if detail == GROUP_ID_HINT:
                    return f"Invalid group ID for {name}. {GROUP_ID_HINT}"
                if detail == STATION_IDENTITY_HINT:
                    return (
                        f"Invalid station identity for {name}. {STATION_IDENTITY_HINT}"
                    )
                if detail.startswith("invalid choice: "):
                    return f"Unsupported choice for {name}. See --help for choices."
                if detail.startswith("invalid int value: "):
                    return f"Invalid number for {name}. Use a whole number."
                if detail.startswith("invalid float value: "):
                    return f"Invalid number for {name}. Use a number."
                if detail == "expected one argument":
                    return f"Missing value for {name}."
        return _FALLBACK
