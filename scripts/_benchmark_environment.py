"""Process-free environment labels for the benchmark scripts.

`platform.platform()` can start a program on Windows (a version query), which a
provider-isolated run rightly forbids. These labels come from interpreter and
operating-system calls that start nothing, so every benchmark runs under the
repository's isolation harness without any exception for subprocesses.
"""

import os
import sys


def platform_label() -> str:
    """A short operating-system and architecture label, from calls that start nothing."""
    if hasattr(sys, "getwindowsversion"):
        version = sys.getwindowsversion()
        machine = os.environ.get("PROCESSOR_ARCHITECTURE", "unknown")
        return f"Windows {version.major}.{version.minor}.{version.build} {machine}"
    if hasattr(os, "uname"):
        uname = os.uname()
        return f"{uname.sysname} {uname.release} {uname.machine}"
    return sys.platform
