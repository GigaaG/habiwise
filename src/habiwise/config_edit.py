"""Edit a private TOML file in place, line by line, and keep everything else.

The household files are written by hand as well as by the phone, with comments and
settings this code knows nothing about. Parsing and rewriting would drop those, so
this module changes only the keys or tables it is asked to change. Every edit is
validated by the real loader before it replaces the file, and the previous content
is kept next to it.
"""

import json
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path

from habiwise import local_credentials

_HEADER = re.compile(r"^\s*(\[\[?)\s*([^\]\[]+?)\s*\]\]?\s*(?:#.*)?$")
type Value = str | bool | int | float | Sequence[str] | date


class EditRefused(ValueError):
    """The edited file would not load; nothing was written."""


def render(value: Value) -> str:
    """A TOML literal for a simple value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return "[" + ", ".join(render(item) for item in value) + "]"


def _tables(lines: list[str]) -> list[tuple[str | None, bool, int, int]]:
    """(name, is_array, first line, end line) of each table; the preamble has no name."""
    marks = [
        (index, match.group(2).strip(), match.group(1) == "[[")
        for index, line in enumerate(lines)
        if (match := _HEADER.match(line))
    ]
    spans: list[tuple[str | None, bool, int, int]] = []
    first = marks[0][0] if marks else len(lines)
    spans.append((None, False, 0, first))
    for position, (index, name, array) in enumerate(marks):
        end = marks[position + 1][0] if position + 1 < len(marks) else len(lines)
        spans.append((name, array, index, end))
    return spans


def set_keys(text: str, table: str | None, values: Mapping[str, Value]) -> str:
    """Set keys in `[table]` (None: the top of the file), replacing a key's line or
    adding it; the table is created when it does not exist."""
    lines = text.splitlines()
    if table is None:
        return _set_in(lines, 0, _tables(lines)[0][3], values)
    for name, array, start, end in _tables(lines):
        if name == table and not array:
            return _set_in(lines, start + 1, end, values)
    block = ["", f"[{table}]", *(f"{k} = {render(v)}" for k, v in values.items())]
    return "\n".join([*lines, *block]) + "\n"


def _set_in(lines: list[str], start: int, end: int, values: Mapping[str, Value]) -> str:
    pending = dict(values)
    for index in range(start, end):
        key = re.match(r"^\s*([A-Za-z0-9_-]+)\s*=", lines[index])
        if key and key.group(1) in pending:
            lines[index] = f"{key.group(1)} = {render(pending.pop(key.group(1)))}"
    last = end
    while last > start and not lines[last - 1].strip():
        last -= 1
    extra = [f"{k} = {render(v)}" for k, v in pending.items()]
    return "\n".join([*lines[:last], *extra, *lines[last:]]) + "\n"


def remove_table(text: str, table: str) -> str:
    """Drop `[table]` and every `[table.child]`, keeping all other lines."""
    lines = text.splitlines()
    drop: set[int] = set()
    for name, _, start, end in _tables(lines):
        if name is not None and (name == table or name.startswith(table + ".")):
            drop.update(range(start, end))
    return "\n".join(line for i, line in enumerate(lines) if i not in drop) + "\n"


def source_blocks(text: str) -> list[tuple[str | None, int, int]]:
    """(id, first line, end line) of each `[[sources]]` block."""
    lines = text.splitlines()
    found: list[tuple[str | None, int, int]] = []
    for name, array, start, end in _tables(lines):
        if name == "sources" and array:
            ident = None
            for line in lines[start + 1 : end]:
                match = re.match(r'^\s*id\s*=\s*"([^"]*)"', line)
                if match:
                    ident = match.group(1)
            found.append((ident, start, end))
    return found


def set_source(text: str, ident: str, block: str, enabled: bool) -> str:
    """Switch a `[[sources]]` entry on or off; add `block` when it is new and wanted."""
    lines = text.splitlines()
    for found, start, end in source_blocks(text):
        if found == ident:
            return _set_in(lines, start + 1, end, {"enabled": enabled})
    if not enabled:
        return text if text.endswith("\n") else text + "\n"
    return "\n".join([*lines, "", *block.strip().splitlines()]) + "\n"


def write_checked(
    path: Path, text: str, check: Callable[[Path], object], backup: Path | None = None
) -> None:
    """Replace `path` with `text` after `check` accepts it; keep the old content."""
    staged = Path(tempfile.mkstemp(dir=path.parent, suffix=".local.toml")[1])
    try:
        staged.write_text(text, encoding="utf-8", newline="\n")
        try:
            check(staged)
        except (ValueError, OSError) as error:
            raise EditRefused(str(error)) from None
        if backup is not None and path.is_file():
            local_credentials.write_private_text(
                backup, path.read_text(encoding="utf-8")
            )
        local_credentials.write_private_text(path, text)
    finally:
        staged.unlink(missing_ok=True)
