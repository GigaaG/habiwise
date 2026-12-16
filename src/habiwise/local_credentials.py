"""Optional private credential file for household secrets.

A plain `KEY=VALUE` file (default `.local.env` in the working directory, or the
path in `HABIWISE_CREDENTIALS_FILE`) lets the same installation run on Windows,
Linux, Azure and a Raspberry Pi without a desktop keyring or a cloud secret
service. The file is unencrypted: protect it with operating-system permissions.

This is deliberately not a secrets framework. It reads and updates a few named
variables, never overrides the process environment and never reports a value.
Diagnostics name a line number at most.
"""

import os
import re
import sys
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path

CREDENTIALS_FILE_ENV = "HABIWISE_CREDENTIALS_FILE"
DEFAULT_CREDENTIALS_FILE = ".local.env"

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)")
# Values are tokens and timestamps. Anything that needs quoting or escaping is
# refused instead of risking a value that reads back differently.
_STORABLE = re.compile(r"[^\s#'\"\\\x00-\x1f\x7f]*")


class CredentialFileError(ValueError):
    """The credential file cannot be read, parsed or written. Never carries a value."""


def credentials_file(path: str | os.PathLike[str] | None = None) -> Path | None:
    """Return the configured credential file, or None when the file is disabled.

    An explicit path wins. Otherwise `HABIWISE_CREDENTIALS_FILE` applies; set but
    empty, it disables the file, which is how automated tests stay isolated from
    real credentials.
    """
    if path is not None:
        return Path(path)
    configured = os.environ.get(CREDENTIALS_FILE_ENV)
    if configured is None:
        return Path(DEFAULT_CREDENTIALS_FILE)
    return Path(configured) if configured.strip() else None


def _parse_line(line: str) -> tuple[str, str] | None:
    """Return the assignment on a line, None for a blank or comment line."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    match = _ASSIGNMENT.fullmatch(line.rstrip("\r\n"))
    if match is None:
        raise ValueError
    name, raw = match.group(1), match.group(2).strip()
    if raw[:1] in ("'", '"'):
        if len(raw) < 2 or raw[-1] != raw[0]:
            raise ValueError
        return name, raw[1:-1]
    return name, re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def read_values(path: Path) -> dict[str, str]:
    """Read the assignments of a credential file. A missing file has none."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        raise CredentialFileError("The credential file cannot be read.") from None
    values: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        try:
            assignment = _parse_line(line)
        except ValueError:
            raise CredentialFileError(
                f"Line {number} of the credential file is not NAME=VALUE."
            ) from None
        if assignment is not None:
            values[assignment[0]] = assignment[1]
    return values


def load_environment(
    names: Iterable[str], path: str | os.PathLike[str] | None = None
) -> None:
    """Fill unset or empty environment variables from the credential file.

    Only the named variables are considered and an existing value always wins, so
    the file never changes how a variable that is already configured behaves.
    """
    file = credentials_file(path)
    if file is None:
        return
    values = read_values(file)
    for name in names:
        if not os.environ.get(name) and values.get(name):
            os.environ[name] = values[name]


def update_values(path: Path, updates: Mapping[str, str]) -> None:
    """Set variables in the file, keeping every other line, and replace it atomically.

    Comments, blank lines, other credentials and the line ending style survive.
    The new file is created private (mode 0600 where the platform supports it),
    flushed to disk and then renamed over the old one, so a reader sees either the
    old or the new file. A symbolic link keeps pointing at the file it names.
    """
    for name, value in updates.items():
        if not _NAME.fullmatch(name) or not _STORABLE.fullmatch(value):
            raise CredentialFileError("A credential value cannot be stored safely.")
    target = Path(os.path.realpath(path))
    try:
        original = target.read_bytes().decode("utf-8-sig")  # keeps CRLF visible
    except FileNotFoundError:
        original = ""
    except (OSError, UnicodeDecodeError):
        raise CredentialFileError("The credential file cannot be read.") from None
    newline = "\r\n" if "\r\n" in original else "\n"
    pending = dict(updates)
    lines: list[str] = []
    for number, line in enumerate(original.splitlines(), start=1):
        try:
            assignment = _parse_line(line)
        except ValueError:
            raise CredentialFileError(
                f"Line {number} of the credential file is not NAME=VALUE."
            ) from None
        if assignment is not None and assignment[0] in updates:
            if assignment[0] in pending:
                lines.append(f"{assignment[0]}={pending.pop(assignment[0])}")
            continue  # a repeated assignment of an updated name is dropped
        lines.append(line)
    lines.extend(f"{name}={value}" for name, value in pending.items())
    write_private_text(target, newline.join(lines) + newline)


def write_private_text(path: Path, text: str) -> None:
    """Replace `path` atomically with a file only its owner can read and write."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".habiwise-")
    except OSError:
        raise CredentialFileError("The private file cannot be written.") from None
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
            if sys.platform != "win32":  # mypy narrows on this form
                os.fchmod(file.fileno(), 0o600)
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except OSError:
        raise CredentialFileError("The private file cannot be written.") from None
    finally:
        Path(temporary).unlink(missing_ok=True)
