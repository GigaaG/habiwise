"""Run Python code under the guard with a violation log of its own.

    python tests/_isolation/contained.py LOG CODE

This is the nested validation boundary for the isolation self-tests. A test that
provokes a violation on purpose (a refused child, a blocked lookup) runs it here,
so the violation lands in the explicitly named LOG, which that test then reads,
and not in the log of the run that executes the test. The log is passed as an
argument, never through the environment: a child cannot change where a violation
is reported by editing its variables, which is exactly what this harness prevents.

The guard is installed before the code runs, and every Python child the code starts
reports to LOG too. This is a test aid, not a way around the guard: nothing that
is not named here is allowed, and a violation is still raised.
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(argv: list[str]) -> None:
    if len(argv) != 3:
        raise SystemExit("usage: contained.py LOG CODE")
    log, code = argv[1], argv[2]
    os.environ["HABIWISE_NETWORK_ISOLATION"] = "1"
    os.environ["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(HERE), os.environ.get("PYTHONPATH")])
    )
    sys.path.insert(0, str(HERE))
    import sitecustomize

    sitecustomize.use_log(log)
    sitecustomize.install()
    sitecustomize.scrub_credentials()
    exec(compile(code, "<contained>", "exec"), {"__name__": "__main__"})


if __name__ == "__main__":
    main(sys.argv)
