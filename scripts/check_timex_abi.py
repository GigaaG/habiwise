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
PROGRAM = (
    "#include <stdio.h>\n#include <stddef.h>\n#include <sys/timex.h>\n"
    "int main(void) {\n"
    '  printf("size %zu\n", sizeof(struct timex));\n'
    '  printf("alignment %zu\n", _Alignof(struct timex));\n'
    + "".join(
        f'  printf("{name} %zu\n", offsetof(struct timex, {name}));\n'
        for name in FIELDS
    )
    + '  printf("time %zu\n", offsetof(struct timex, time));\n'
    "  return 0;\n}\n"
)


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
