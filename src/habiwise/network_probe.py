"""Standard-library probe for the home network: connect time, connect failures, DNS.

Read-only and brand-neutral. It opens short TCP connections to the configured host
names on port 443 and resolves the configured names. It sends no payload, reads no
traffic and needs no credentials. Connect failures are counted as such; they are
not ICMP packet loss and are never presented as that.
"""

import socket
import time
from collections.abc import Callable
from datetime import datetime

from habiwise.network_health import (
    Check,
    Measurement,
    NetworkConfig,
    Outcome,
    redact,
)

Connect = Callable[[str, float], None]
Resolve = Callable[[str], None]


def _tcp_connect(host: str, timeout: float) -> None:
    with socket.create_connection((host, 443), timeout=timeout):
        pass


def _resolve(name: str) -> None:
    socket.getaddrinfo(name, None)


class StandardProbe:
    def __init__(
        self,
        connect: Connect = _tcp_connect,
        resolve: Resolve = _resolve,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connect, self._resolve, self._clock = connect, resolve, clock

    def measure(self, config: NetworkConfig, now: datetime) -> list[Measurement]:
        out: list[Measurement] = []
        for host in config.targets:
            times: list[float] = []
            failed = 0
            for _ in range(config.samples):
                start = self._clock()
                try:
                    self._connect(host, config.timeout_seconds)
                except OSError:
                    failed += 1
                else:
                    times.append((self._clock() - start) * 1000)
            source = f"tcp:{host}:443"
            ok = bool(times)
            out.append(
                Measurement(
                    Check.REACHABILITY,
                    Outcome.OK if ok else Outcome.FAILED,
                    now,
                    source,
                )
            )
            out.append(
                Measurement(
                    Check.CONNECT_FAILURES,
                    Outcome.OK,
                    now,
                    source,
                    failed / config.samples,
                )
            )
            if ok:
                times.sort()
                out.append(
                    Measurement(
                        Check.LATENCY, Outcome.OK, now, source, times[len(times) // 2]
                    )
                )
        for name in config.dns_names:
            source = f"dns:{name}"
            try:
                self._resolve(name)
            except OSError as error:
                out.append(
                    Measurement(
                        Check.DNS,
                        Outcome.FAILED,
                        now,
                        source,
                        detail=redact(str(error)),
                    )
                )
            else:
                out.append(Measurement(Check.DNS, Outcome.OK, now, source))
        return out
