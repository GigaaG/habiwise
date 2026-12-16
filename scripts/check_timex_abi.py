"""Compare the ctypes `struct timex` mirror with the C compiler's own layout.

    python scripts/check_timex_abi.py

Linux only. It compiles a small C program against the system `<sys/timex.h>`,
prints `sizeof` and the `offsetof` of each field Habiwise reads and compares them
with `habiwise.time_integrity._Timex`. The probe itself only reads the kernel
clock (`adjtimex` with `modes = 0`); this check changes nothing, contacts nothing
and is not part of the provider-isolated test run, because it starts the compiler.
"""

import ctypes
import subprocess
import sys
import tempfile
from pathlib import Path

from habiwise import time_integrity

FIELDS = (
    "modes",
    "offset",
    "maxerror",
    "status",
    "tick",
    "tai",
)
# The two characters backslash and n: C's newline escape inside a string literal.
# They must reach the generated source as written, never as a real line break.
C_NEWLINE = "\\n"


def _show(label: str, expression: str) -> str:
    return f'  printf("{label} %zu{C_NEWLINE}", {expression});' + chr(10)


def program() -> str:
    """The C source: one statement per line, each printing `label value`."""
    lines = [
        "#include <stdio.h>",
        "#include <stddef.h>",
        "#include <sys/timex.h>",
        "int main(void) {",
    ]
    statements = [
        _show("size", "sizeof(struct timex)"),
        _show("alignment", "_Alignof(struct timex)"),
        *(_show(name, f"offsetof(struct timex, {name})") for name in FIELDS),
        _show("time", "offsetof(struct timex, time)"),
    ]
    lines += [statement.rstrip(chr(10)) for statement in statements]
    lines += ["  return 0;", "}"]
    return chr(10).join(lines) + chr(10)


PROGRAM = program()


def native_layout() -> dict[str, int]:
    with tempfile.TemporaryDirectory() as directory:
        source, binary = Path(directory, "timex.c"), Path(directory, "timex")
        source.write_text(PROGRAM, encoding="utf-8")
        subprocess.run(["cc", "-o", str(binary), str(source)], check=True)
        output = subprocess.run(
            [str(binary)], check=True, capture_output=True, text=True
        ).stdout
    return {
        key: int(value) for key, value in (line.split() for line in output.splitlines())
    }


def main() -> int:
    if not sys.platform.startswith("linux"):
        print("The native timex check applies to Linux only.")
        return 0
    native = native_layout()
    mirror = time_integrity._Timex
    declared = {
        "size": ctypes.sizeof(mirror),
        "alignment": ctypes.alignment(mirror),
        **{name: getattr(mirror, name).offset for name in FIELDS},
        "time": mirror.time_sec.offset,
    }
    for key, value in native.items():
        print(f"{key:<10} native {value:>4}  ctypes {declared[key]:>4}")
    if native != declared:
        print("The ctypes struct timex does not match the native ABI.", file=sys.stderr)
        return 1
    print("The ctypes struct timex matches the native ABI.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
