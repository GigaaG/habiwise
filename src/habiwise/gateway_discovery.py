"""Read-only discovery of a Liberty Global cable gateway (Ziggo SmartWifi modem).

    python -m habiwise.gateway_discovery                # step 1, no password
    python -m habiwise.gateway_discovery --login        # step 2, only when you start it

Step 1 asks the gateway which model it is and which readings it hands out without a
password. Step 2 logs in once with `HABIWISE_MODEM_PASSWORD` (from `.local.env`), reads a
fixed list of status pages, and logs out again. It stops at the first refusal and never
retries, because the gateway locks logins after a few wrong passwords and allows only one
logged-in session, so a login here can sign out the gateway's own admin page or app.

The output is built only from an allowlist of numbers, counts and model names, so it
holds no addresses, serial numbers, Wi-Fi names, device names or passwords and can be
shared. It marks every finding as not confirmed live until you have run it yourself.
"""

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from habiwise import _credentials, local_credentials
from habiwise.liberty_gateway import (
    READ_PATHS,
    Gateway,
    GatewayError,
    HttpsTransport,
    LoginRefused,
    Session,
    Transport,
    check_host,
)
from habiwise.network_health import redact

PASSWORD_ENV: Final = "HABIWISE_MODEM_PASSWORD"
DEFAULT_HOST: Final = "192.168.178.1"
PAUSE_SECONDS: Final = 0.3
"""Between two reads, so the gateway is never hammered."""
LOCKOUT_STOP: Final = 2
"""Do not even try to log in when this many wrong attempts are already on record."""
_PUBLIC_PROBES: Final = ("/cablemodem/state", "/cablemodem/downstream", "/system/info")
_SAFE_TEXT = re.compile(r"[A-Za-z0-9._ \-]{1,40}")
_SHAPE_DEPTH = 3


def _text(value: object) -> str | None:
    """A short label (model, status), or None when it does not look like one."""
    return value if isinstance(value, str) and _SAFE_TEXT.fullmatch(value) else None


def _number(value: object) -> float | int | None:
    return (
        value
        if isinstance(value, int | float) and not isinstance(value, bool)
        else None
    )


KNOWN_KEYS: Final = frozenset(
    """
    localization skin productName modelName info softwareVersion hardwareVersion
    cablemodem status serviceStatus docsisVersion upTime accessAllowed maxCPEs
    baselinePrivacyEnabled downstream upstream channels channelId channelType frequency power
    snr rxMer modulation correctedErrors uncorrectedErrors lockStatus symbolRate channelWidth
    t3Timeout t4Timeout registration registrationComplete downstreamLocked eventlog time
    priority hosts config interface connected speed deviceType ipv4 ipv6 leaseTimeRemaining
    wifi band rssi ethernet port upnp enable dmz portforwarding firewall rules modemmode mode
    softwareupdate available version state enabled type protocol name loginDetails
    numberOfContiguousFailures lockoutTime created updated total count
    """.split()
)
"""Field names that may appear in the output's structure. A key that is not listed could be
a MAC address, an IP address, a Wi-Fi name or a device name (some answers are objects keyed
by such values), so it is shown as `HIDDEN_KEY`. Only plain API field names belong here."""
HIDDEN_KEY: Final = "<verborgen veld>"


def shape(value: object, depth: int = _SHAPE_DEPTH) -> object:
    """The structure of an answer without any of its values: known key names and types."""
    if isinstance(value, dict):
        if depth == 0:
            return "object"
        out: dict[str, object] = {}
        hidden = 0
        for key, inner in sorted(value.items(), key=lambda item: str(item[0]))[:40]:
            name = str(key)
            if name in KNOWN_KEYS:
                out[name] = shape(inner, depth - 1)
            else:
                hidden += 1
                out[f"{HIDDEN_KEY} {hidden}"] = shape(inner, depth - 1)
        return out
    if isinstance(value, list):
        if depth == 0 or not value:
            return ["list", len(value)]
        return ["list", len(value), shape(value[0], depth - 1)]
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    return "text" if isinstance(value, str) else "null"


def _known(key: object) -> str:
    return str(key) if str(key) in KNOWN_KEYS else HIDDEN_KEY


def _obj(block: object, key: str) -> dict[str, Any]:
    value = block.get(key) if isinstance(block, dict) else None
    return value if isinstance(value, dict) else {}


def _arr(block: object, key: str) -> list[Any]:
    value = block.get(key) if isinstance(block, dict) else None
    return value if isinstance(value, list) else []


def _channels(data: object, key: str) -> list[dict[str, Any]]:
    return [c for c in _arr(_obj(data, key), "channels") if isinstance(c, dict)]


def _column(channels: list[dict[str, Any]], key: str) -> list[float]:
    return [float(n) for c in channels if (n := _number(c.get(key))) is not None]


def _range(values: list[float]) -> list[float] | None:
    return [min(values), max(values)] if values else None


def _counts(labels: Sequence[object]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for label in labels:
        name = _text(str(label) if isinstance(label, int) else label) or "other"
        counts[name] = counts.get(name, 0) + 1
    return counts


def _flag(block: dict[str, Any], key: str) -> bool | None:
    value = block.get(key)
    return value if isinstance(value, bool) else None


def summarise(path: str, data: object) -> dict[str, Any]:
    """The safe, allowlisted facts of one answer, plus its structure."""
    out: dict[str, Any] = {"shape": shape(data)}
    if path == "/system/info":
        info = _obj(data, "info")
        out |= {
            k: _text(info.get(k))
            for k in ("modelName", "softwareVersion", "hardwareVersion")
        }
    elif path == "/cablemodem/state":
        state = _obj(data, "cablemodem")
        out |= {
            k: _text(state.get(k)) for k in ("status", "serviceStatus", "docsisVersion")
        }
        out["upTimeSeconds"] = _number(state.get("upTime"))
    elif path == "/cablemodem/downstream":
        ch = _channels(data, "downstream")
        out |= {
            "channels": len(ch),
            "locked": sum(
                1 for c in ch if c.get("lockStatus") in (True, "locked", "Locked")
            ),
            "powerDbmvRange": _range(_column(ch, "power")),
            "snrDbRange": _range(_column(ch, "snr")),
            "correctedErrors": sum(_column(ch, "correctedErrors")),
            "uncorrectedErrors": sum(_column(ch, "uncorrectedErrors")),
            "modulations": _counts([c.get("modulation") for c in ch]),
        }
    elif path == "/cablemodem/upstream":
        ch = _channels(data, "upstream")
        out |= {
            "channels": len(ch),
            "powerDbmvRange": _range(_column(ch, "power")),
            "t3Timeouts": sum(_column(ch, "t3Timeout")),
            "t4Timeouts": sum(_column(ch, "t4Timeout")),
            "modulations": _counts([c.get("modulation") for c in ch]),
        }
    elif path == "/cablemodem/registration":
        reg = _obj(data, "registration")
        out |= {k: _flag(reg, k) for k in ("registrationComplete", "downstreamLocked")}
    elif path == "/cablemodem/eventlog":
        entries = [e for e in _arr(data, "eventlog") if isinstance(e, dict)]
        out["entries"] = len(entries)
        out["byPriority"] = _counts([e.get("priority") for e in entries])
    elif path.startswith("/network/hosts"):
        hosts = [h for h in _arr(_obj(data, "hosts"), "hosts") if isinstance(h, dict)]
        configs = [_obj(h, "config") for h in hosts]
        out["devices"] = len(hosts)
        out["connected"] = sum(1 for c in configs if c.get("connected") is True)
        out["byInterface"] = _counts([c.get("interface") for c in configs])
    elif path == "/network/upnp":
        out["enabled"] = _flag(_obj(data, "upnp"), "enable")
    else:  # dmz, port forwarding, firewall, modem mode, software update: structure only
        top = data if isinstance(data, dict) else {}
        lists = {_known(k): len(v) for k, v in top.items() if isinstance(v, list)}
        for key, inner in top.items():
            if isinstance(inner, dict):
                lists |= {
                    f"{_known(key)}.{_known(k)}": len(v)
                    for k, v in inner.items()
                    if isinstance(v, list)
                }
        out["lists"] = lists
    return out


def step_one(gateway: Gateway) -> dict[str, Any]:
    """No password: model, lockout status and which readings need one."""
    localization = gateway.localization()
    if localization is None:
        return {"reachable": False}
    lockout = gateway.lockout()
    needs_password = {p: gateway.probe(p) for p in _PUBLIC_PROBES}
    return {
        "reachable": True,
        "model": {
            k: _text(localization.get(k)) for k in ("productName", "modelName", "skin")
        },
        "lockout": None
        if lockout is None
        else {"failedAttempts": lockout[0], "lockedForSeconds": lockout[1]},
        "statusWithoutPassword": needs_password,
    }


def step_two(
    gateway: Gateway, password: str, pause: float = PAUSE_SECONDS
) -> dict[str, Any]:
    """One login, the fixed reads, logout. Stops at the first refusal; never retries."""
    lockout = gateway.lockout()
    if lockout is not None and (lockout[1] > 0 or lockout[0] >= LOCKOUT_STOP):
        return {
            "stopped": "locked",
            "failedAttempts": lockout[0],
            "lockedForSeconds": lockout[1],
        }
    try:
        session = gateway.login(password)
    except LoginRefused as refused:
        return {"stopped": refused.kind}
    except GatewayError as error:
        return {"stopped": "unreachable", "error": type(error).__name__}
    return _read_all(session, pause)


def _read_all(session: Session, pause: float) -> dict[str, Any]:
    readings: dict[str, Any] = {}
    try:
        for index, path in enumerate(sorted(READ_PATHS)):
            if index:
                time.sleep(pause)
            try:
                reply = session.get(path)
            except GatewayError as error:
                readings[path] = {"error": type(error).__name__}
                continue
            if reply.status == 200:
                readings[path] = summarise(path, reply.data)
            else:
                readings[path] = {"status": reply.status}
    finally:
        confirmed = session.logout()
    return {"loggedOut": confirmed, "readings": readings}


def report(host_label: str, one: dict[str, Any], two: dict[str, Any] | None) -> str:
    document: dict[str, Any] = {
        "liveConfirmed": False,
        "note": "Field names follow a community client and are not confirmed against "
        "this gateway until you have run this yourself.",
        "step1": one,
    }
    if two is not None:
        document["step2"] = two
    return redact(json.dumps(document, indent=2, sort_keys=True))


WARNING = (
    "Step 2 logs in to the modem once. The modem allows only one logged-in session, so this "
    "can sign you out of its own admin page or the app for a moment. After a few wrong "
    "passwords it locks logins for some minutes; this command tries exactly once and stops "
    "at the first refusal. It only reads. Type 'ja' to continue: "
)


def main(
    argv: Sequence[str] | None = None, *, transport: Transport | None = None
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--host", default=DEFAULT_HOST, help="private IP of the modem")
    parser.add_argument(
        "--login", action="store_true", help="also run step 2 (with the password)"
    )
    parser.add_argument(
        "--yes", action="store_true", help="do not ask for confirmation"
    )
    parser.add_argument(
        "--output", type=Path, help="also write the result to this file"
    )
    args = parser.parse_args(argv)
    try:
        host = check_host(args.host)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    password = ""
    if args.login:
        local_credentials.load_environment([PASSWORD_ENV])
        password = os.environ.get(PASSWORD_ENV, "")
        if not password:
            print(
                f"Step 2 needs {PASSWORD_ENV} in .local.env (the Wi-Fi password on the "
                "modem's sticker).",
                file=sys.stderr,
            )
            return 2
        _credentials.register_secret(password)
        if not args.yes and (
            not sys.stdin.isatty() or input(WARNING).strip().lower() != "ja"
        ):
            print("Stopped. Nothing was sent.", file=sys.stderr)
            return 2
    gateway = Gateway(transport or HttpsTransport(host))
    one = step_one(gateway)
    two = step_two(gateway, password) if args.login and one.get("reachable") else None
    text = report(host, one, two)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if one.get("reachable") else 3


if __name__ == "__main__":
    raise SystemExit(main())
