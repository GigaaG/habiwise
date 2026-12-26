"""Measure what the home service costs on this machine (Linux).

Starts the service on a throwaway household folder (no sources, no network),
lets it idle, and prints memory, CPU use and the time to answer the settings
page. Run it on the device the service will live on; numbers from another
machine say little about a Raspberry Pi.

    python scripts/measure_service.py --seconds 60
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _proc(pid: int) -> tuple[float, float]:
    """Resident megabytes and CPU seconds of a process."""
    with open(f"/proc/{pid}/status", encoding="ascii") as status:
        rss = next(int(line.split()[1]) for line in status if line.startswith("VmRSS"))
    with open(f"/proc/{pid}/stat", encoding="ascii") as stat:
        fields = stat.read().rsplit(")", 1)[1].split()
    ticks = int(fields[11]) + int(fields[12])
    return rss / 1024, ticks / os.sysconf("SC_CLK_TCK")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--port", type=int, default=8796)
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        print("This measurement reads /proc and needs Linux.", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as home:
        service = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "habiwise.serve", "--home", home]
            + ["--port", str(args.port), "--local-only"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(3)
            started = time.monotonic()
            _, cpu_before = _proc(service.pid)
            time.sleep(args.seconds)
            rss, cpu_after = _proc(service.pid)
            elapsed = time.monotonic() - started
            code = json.load(
                urllib.request.urlopen(  # noqa: S310
                    urllib.request.Request(
                        f"http://127.0.0.1:{args.port}/api/pair/code",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                    )
                )
            )["code"]
            assert len(code) == 6
            begin = time.monotonic()
            urllib.request.urlopen(f"http://127.0.0.1:{args.port}/pair").read()  # noqa: S310
            page_ms = (time.monotonic() - begin) * 1000
        finally:
            service.terminate()
            service.wait(timeout=90)
    print(f"memory (resident): {rss:.0f} MB")
    print(
        f"CPU while idle: {(cpu_after - cpu_before) / elapsed * 100:.2f} % of one core"
    )
    print(f"pairing page answered in {page_ms:.0f} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
