"""Run Habiwise as a service: refresh every source, show Morning Studio, set up.

One process keeps the household's sources fresh on their own rhythms (see
`home_jobs`) and serves, on the home network, Morning Studio, a settings page and
the setup wizards. Everything opens only on the host's own screen or on a device
paired with a code (see `pairing`). Devices outside the private network are
refused.

The connection is plain HTTP. That is acceptable for a snapshot on a network you
trust, but keys must never cross it: this service has no place to type one from a
phone. Keys are entered on the host (see `docs/running-at-home.md`).
"""

import http.cookies
import ipaddress
import json
import os
import secrets
import signal
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from habiwise import (
    appliance_wizard,
    home_import,
    home_jobs,
    morning_studio,
    pairing,
    pdok,
    qr,
    setup_config,
    solar_wizard,
)
from habiwise._cli import SafeArgumentParser, bounded_whole_number
from habiwise.runtime import Scheduler
from habiwise.solar_wizard import _lan_address
from habiwise.startup import ConfigurationError, load_home_profile

DEFAULT_PORT = 8780
DEFAULT_HOME = Path.home() / ".habiwise"
COOKIE = "hw_device"
MAX_BODY = 64 * 1024
TICK_SECONDS = 10
_PROTOTYPES = Path(__file__).resolve().parents[2] / "prototypes"
_STUDIO = _PROTOTYPES / "morning-studio"
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_DATA_FILES = (morning_studio.SCRIPT_NAME, morning_studio.SNAPSHOT_NAME)
_STUDIO_STATE = {
    "ok": "ok",
    "outside-window": "ok",
    "starting": "starting",
    "setup": "setup",
    "off": "off",
    "problem": "problem",
    "nodata": "problem",
}
_DATA_FOLDERS = (morning_studio.BASEMAP_DIR, "news")
# Pages and styles that carry no household data. The pairing page must open for
# a device that is not paired yet.
_PUBLIC = {
    "/pair.css": "pair/pair.css",
    "/pair.js": "pair/pair.js",
    "/controls.css": "shared/controls.css",
}
_SETTINGS = {
    "/settings.css": "settings/settings.css",
    "/settings.js": "settings/settings.js",
    "/pair-screen.css": "pair/screen.css",
    "/tokens.css": "morning-studio/styles/tokens.css",
    "/controls.js": "shared/controls.js",
}
_LOCAL_NAMES = ("localhost", "127.0.0.1", "[::1]")
_WIZARDS = ("solar", "appliances")


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    kind: str
    body: bytes
    headers: tuple[tuple[str, str], ...] = field(default_factory=tuple)


def _json(
    value: object, status: int = 200, headers: tuple[tuple[str, str], ...] = ()
) -> Reply:
    return Reply(status, "application/json", json.dumps(value).encode(), headers)


def _error(status: int, code: str, message: str) -> Reply:
    return _json({"error": code, "message": message}, status)


def _label(agent: str) -> str:
    for needle, name in (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android"),
        ("Windows", "Windows"),
        ("Macintosh", "Mac"),
        ("Linux", "Linux"),
    ):
        if needle in agent:
            return name
    return ""


@dataclass(frozen=True, slots=True)
class _Who:
    screen: bool
    device: str | None
    agent: str = ""

    @property
    def allowed(self) -> bool:
        return self.screen or self.device is not None


class ServiceApp:
    """Request handling without sockets, so it can be tested offline."""

    def __init__(
        self,
        home: Path,
        book: pairing.Pairing,
        report: Callable[[], list[dict[str, object]]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        addresses: Callable[[], list[str]] = lambda: [],
        resolver: setup_config.Resolver = pdok.resolve_address,
    ) -> None:
        self.home = home
        self.book = book
        self.report = report
        self.clock = clock
        self.addresses = addresses
        self.resolver = resolver
        self._inner = secrets.token_urlsafe(24)  # between this service and a wizard
        self._wizards: dict[str, tuple[float, Any]] = {}

    # -- entry ----------------------------------------------------------------

    def handle(
        self,
        method: str,
        target: str,
        headers: Mapping[str, str],
        body: bytes,
        client: str,
    ) -> Reply:
        given = {key.lower(): value for key, value in headers.items()}
        if not _private(client):
            return _error(403, "network", "Only the home network can use Habiwise.")
        host = given.get("host", "")
        if not _host_ok(host):
            return _error(421, "host", "Use the address printed by Habiwise.")
        if method == "POST":
            origin = given.get("origin")
            if origin and urlsplit(origin).netloc != host:
                return _error(403, "origin", "Cross-site requests are refused.")
            kind = given.get("content-type", "").split(";")[0].strip().lower()
            if kind != "application/json":
                return _error(415, "type", "Send JSON.")
        who = _Who(
            screen=_is_screen(client, host),
            device=self.book.device_of(_device(given.get("cookie", ""))),
            agent=given.get("user-agent", ""),
        )
        url = urlsplit(target)
        try:
            if method == "GET":
                return self._get(url.path, url.query, who)
            if method == "POST":
                return self._post(url.path, url.query, body, who)
        except pairing.Locked as locked:
            wait = max(0, int((locked.until - self.clock()).total_seconds()))
            return _error(429, "locked", f"Pairing is locked for {wait} seconds.")
        except (ValueError, KeyError, TypeError):
            return _error(400, "invalid", "Invalid request.")
        return _error(405, "method", "Not allowed.")

    # -- GET ------------------------------------------------------------------

    def _get(self, path: str, query: str, who: _Who) -> Reply:
        if path in _PUBLIC:
            return _file(_PROTOTYPES, _PUBLIC[path])
        if path == "/":
            if not who.allowed:
                return _file(_PROTOTYPES, "pair/index.html")
            name = "morning-studio/index.html" if who.screen else "settings/index.html"
            return _file(_PROTOTYPES, name)
        if not who.allowed:
            return _error(403, "pairing", "Pair this device first.")
        if path in ("/settings", "/settings/"):
            return _file(_PROTOTYPES, "settings/index.html")
        if path in ("/studio", "/studio/"):
            return _file(_PROTOTYPES, "morning-studio/index.html")
        if path.startswith("/studio/"):
            # the studio's relative links (js/, styles/, data/) resolve under /studio/
            return self._get("/" + path[len("/studio/") :], query, who)
        if path == "/pair":
            return _file(_PROTOTYPES, "pair/screen.html")
        if path in _SETTINGS:
            return _file(_PROTOTYPES, _SETTINGS[path])
        if path == "/api/settings":
            return self._settings(who)
        if path == "/api/config":
            return _json(setup_config.read(self.home))
        if path.startswith("/data/"):
            return self._data(path.removeprefix("/data/"))
        if path.startswith(("/js/", "/styles/")):
            return _file(_STUDIO, path.removeprefix("/"))
        if path.startswith("/setup/"):
            return self._wizard("GET", path, query, b"")
        return _error(404, "not-found", "Not found.")

    # -- POST -----------------------------------------------------------------

    def _post(self, path: str, query: str, body: bytes, who: _Who) -> Reply:
        if len(body) > MAX_BODY:
            return _error(413, "too-large", "Request too large.")
        if path == "/api/pair":
            code = json.loads(body)["code"]
            if not isinstance(code, str) or not code.isdigit() or len(code) > 12:
                raise ValueError
            token = self.book.redeem(code, _label(who.agent))
            if token is None:
                return _json(
                    {"error": "code", "remaining": self.book.attempts_left()}, 403
                )
            cookie = (
                f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"
            )
            return _json({"ok": True}, headers=(("Set-Cookie", cookie),))
        if not who.allowed:
            return _error(403, "pairing", "Pair this device first.")
        if path == "/api/pair/code":
            code, lifetime = self.book.new_code()
            addresses = self.addresses()
            return _json(
                {
                    "code": code,
                    "expiresIn": int(lifetime.total_seconds()),
                    "addresses": addresses,
                    # The address only: a code in it would stay in the phone's history.
                    "qr": qr.svg(qr.encode(addresses[0])) if addresses else None,
                }
            )
        if path == "/api/devices/remove":
            return _json({"removed": self.book.forget(str(json.loads(body)["id"]))})
        if path == "/api/sources":
            document = json.loads(body)
            name, enabled = document["name"], document["enabled"]
            if not isinstance(enabled, bool) or name not in home_jobs.SOURCES:
                raise ValueError
            home_jobs.write_enabled(self.home, name, enabled)
            return _json({"ok": True})
        if path in ("/api/home", "/api/work", "/api/routines", "/api/news"):
            return self._configure(path, json.loads(body))
        if path.startswith("/setup/"):
            return self._wizard("POST", path, query, body)
        return _error(404, "not-found", "Not found.")

    def _configure(self, path: str, document: Any) -> Reply:
        """Change a household setting; a refusal names a kind of problem, never a value."""
        if not isinstance(document, dict):
            raise ValueError
        try:
            result: dict[str, object] = {"ok": True}
            if document.get("preview") is True and path in (
                "/api/home",
                "/api/work",
            ):
                result.update(setup_config.preview_address(document, self.resolver))
            elif path == "/api/home":
                result.update(
                    setup_config.save_home(self.home, document, self.resolver)
                )
            elif path == "/api/work":
                result.update(
                    setup_config.save_work(self.home, document, self.resolver)
                )
            elif path == "/api/routines":
                setup_config.save_routines(self.home, document)
            else:
                enabled = document["enabled"]
                if not isinstance(enabled, bool):
                    raise ValueError
                setup_config.set_feed(self.home, str(document["id"]), enabled)
            return _json(result)
        except setup_config.Problem as problem:
            status = 502 if problem.code == "lookup" else 400
            return _error(status, problem.code, "Not saved.")

    # -- parts ----------------------------------------------------------------

    def _settings(self, who: _Who) -> Reply:
        now = self.clock()
        return _json(
            {
                "now": now.isoformat(),
                "screen": who.screen,
                "current": who.device,
                "home": str(self.home),
                "hasHome": (self.home / home_jobs.HOUSEHOLD).is_file(),
                "sources": home_jobs.describe(self.home, self.report(), now),
                "devices": self.book.devices(),
                "wizards": {
                    name: self._wizard_app(name) is not None for name in _WIZARDS
                },
            }
        )

    def _data(self, relative: str) -> Reply:
        top = relative.split("/", 1)[0]
        if relative == morning_studio.SCRIPT_NAME:
            return self._snapshot_script()
        if relative in _DATA_FILES or ("/" in relative and top in _DATA_FOLDERS):
            return _file(self.home / home_jobs.DATA, relative)
        return _error(404, "not-found", "Not found.")

    def _snapshot_script(self) -> Reply:
        """The snapshot script plus what the service knows about each source.

        The studio tells "still fetching", "not set up", "not working now" and "off"
        apart from this; the snapshot alone cannot. Without a snapshot yet the studio
        gets an empty one, so it shows honest empty states, never its demonstration."""
        reply = _file(self.home / home_jobs.DATA, morning_studio.SCRIPT_NAME)
        script = (
            reply.body.decode("utf-8", "replace")
            if reply.status == 200
            else "window.HABIWISE_LIVE = {};"
        )
        states = {
            str(item["id"]): _STUDIO_STATE.get(str(item["state"]), "problem")
            for item in home_jobs.describe(self.home, self.report(), self.clock())
        }
        script += (
            "\nif (window.HABIWISE_LIVE) window.HABIWISE_LIVE.service = "
            + json.dumps(states)
            + ";\n"
        )
        return Reply(
            200, reply.kind if reply.status == 200 else _TYPES[".js"], script.encode()
        )

    def _wizard_app(self, name: str) -> Any:
        """The wizard for this household, rebuilt when the household file changes."""
        household = self.home / home_jobs.HOUSEHOLD
        try:
            stamp = household.stat().st_mtime
            profile = load_home_profile(household)
        except (OSError, ConfigurationError):
            return None
        if profile is None:
            return None
        kept = self._wizards.get(name)
        if kept is not None and kept[0] == stamp:
            return kept[1]
        app: Any
        if name == "solar":
            app = solar_wizard.WizardApp(
                profile, self.home / home_jobs.SOLAR, self._inner
            )
        else:
            app = appliance_wizard.WizardApp(
                profile,
                self.home / home_jobs.PLANNING,
                self._inner,
                self.home / home_jobs.DATA / morning_studio.SNAPSHOT_NAME,
            )
        self._wizards[name] = (stamp, app)
        return app

    def _wizard(self, method: str, path: str, query: str, body: bytes) -> Reply:
        """Hand a request to a setup wizard under /setup/<name>/."""
        parts = path.split("/", 3)  # "", "setup", name, rest
        name = parts[2] if len(parts) > 2 else ""
        if name not in _WIZARDS:
            return _error(404, "not-found", "Not found.")
        if len(parts) == 3:
            return Reply(301, "text/plain", b"", (("Location", f"/setup/{name}/"),))
        app = self._wizard_app(name)
        if app is None:
            return _error(409, "home", "Set up the household file first.")
        inner = "/" + parts[3] + (f"?{query}" if query else "")
        status, kind, data = app.handle(
            method, inner, {solar_wizard.TOKEN_HEADER: self._inner}, body
        )
        return Reply(status, kind, data)


def _file(root: Path, relative: str) -> Reply:
    try:
        base = root.resolve()
        path = (base / relative).resolve()
        kind = _TYPES.get(path.suffix.lower())
        if kind is None or not path.is_relative_to(base) or not path.is_file():
            return _error(404, "not-found", "Not found.")
        return Reply(200, kind, path.read_bytes())
    except (OSError, ValueError):
        return _error(404, "not-found", "Not found.")


def _private(client: str) -> bool:
    try:
        address = ipaddress.ip_address(client.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_private or address.is_link_local


def _host_name(host: str) -> str:
    return host if host.endswith("]") else host.rsplit(":", 1)[0]


def _host_ok(host: str) -> bool:
    """Refuse names that could belong to a web page trying to reach this service."""
    name = _host_name(host)
    if name in _LOCAL_NAMES:
        return True
    try:
        ipaddress.ip_address(name.strip("[]"))
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith((".local", ".lan", ".home.arpa"))


def _is_screen(client: str, host: str) -> bool:
    """The host's own screen: a loopback client that also used a loopback name."""
    try:
        loopback = ipaddress.ip_address(client.split("%", 1)[0]).is_loopback
    except ValueError:
        return False
    return loopback and _host_name(host) in _LOCAL_NAMES


def _device(cookie_header: str) -> str:
    jar: http.cookies.SimpleCookie = http.cookies.SimpleCookie()
    try:
        jar.load(cookie_header)
    except http.cookies.CookieError:
        return ""
    morsel = jar.get(COOKIE)
    return morsel.value if morsel else ""


def _handler(app: ServiceApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def do_GET(self) -> None:
            self._respond(b"")

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self._send(_error(413, "too-large", "Request too large."))
                return
            self._respond(self.rfile.read(length))

        def _respond(self, body: bytes) -> None:
            headers = {key: value for key, value in self.headers.items()}
            self._send(
                app.handle(
                    self.command, self.path, headers, body, str(self.client_address[0])
                )
            )

        def _send(self, reply: Reply) -> None:
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.kind)
            self.send_header("Content-Length", str(len(reply.body)))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in reply.headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(reply.body)

        def log_message(self, format: str, *args: object) -> None:
            """No request log: paths and addresses of the household stay off disk."""

    return Handler


class Service:
    """The scheduler and its jobs for one household folder."""

    def __init__(self, home: Path, scheduler: Scheduler | None = None) -> None:
        self.home = home
        self.scheduler = scheduler or Scheduler(
            home_jobs.build_jobs(home), watch=home_jobs.ConnectionWatch(home)
        )

    def tick(self) -> list[tuple[str, int]]:
        self.scheduler.replace_jobs(home_jobs.build_jobs(self.home))
        return self.scheduler.run_due()

    def report(self) -> list[dict[str, object]]:
        return self.scheduler.report()


def _loop(service: Service, stop: threading.Event) -> None:
    while not stop.is_set():
        for name, status in service.tick():
            if status:
                print(f"{name}: exit {status}", file=sys.stderr, flush=True)
        stop.wait(TICK_SECONDS)


def request_code(port: int) -> int:
    """Ask the running service on this computer for a pairing code."""
    import urllib.request

    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/pair/code",
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            data = json.loads(response.read())
    except OSError:
        print("Habiwise is not running here, or pairing is locked.", file=sys.stderr)
        return 1
    minutes = data["expiresIn"] // 60
    print(f"Pairing code: {data['code']}  (valid for {minutes} minutes)")
    for address in data.get("addresses", []):
        print(f"Open on the phone: {address}")
    return 0


def lan_addresses(port: int) -> list[str]:
    """Where a phone on the same network can reach this computer, best first."""
    import socket

    found = [f"http://{_lan_address()}:{port}/"]
    name = socket.gethostname().split(".")[0]
    if name:
        found.append(f"http://{name}.local:{port}/")
    return found


def _import(source: Path, home: Path) -> int:
    if not source.is_dir():
        print("That folder does not exist.", file=sys.stderr)
        return 1
    try:
        copied, kept = home_import.import_settings(source, home)
    except (OSError, ValueError):
        print("A file could not be copied.", file=sys.stderr)
        return 1
    for name in copied:
        print(f"Copied: {name}")
    for name in kept:
        print(f"Kept (already in {home}): {name}")
    if not copied and not kept:
        print("No settings files found there.")
    print("Zonneplan is not copied: sign in once more from the household folder.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("HABIWISE_HOME", DEFAULT_HOME)),
        help="Folder with the household's private files (default: %(default)s)",
    )
    parser.add_argument(
        "--port", type=bounded_whole_number(1, 65535), default=DEFAULT_PORT
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Serve this computer only; no phone or other screen can connect",
    )
    parser.add_argument(
        "--pair",
        action="store_true",
        help="Print a pairing code from the running service, then exit",
    )
    parser.add_argument(
        "--import-from",
        type=Path,
        metavar="FOLDER",
        help="Copy the settings files of an existing checkout into the household "
        "folder (nothing is overwritten, only file names are shown), then exit",
    )
    args = parser.parse_args(argv)
    if args.import_from is not None:
        return _import(args.import_from.expanduser(), args.home.expanduser())
    if args.pair:
        return request_code(args.port)
    home = args.home.expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    os.chdir(
        home
    )  # relative defaults (.local.env, caches) then live in the home folder
    service = Service(home)
    book = pairing.Pairing(home / pairing.FILE_NAME)
    host = "127.0.0.1" if args.local_only else "0.0.0.0"
    holder: list[ThreadingHTTPServer] = []
    app = ServiceApp(
        home,
        book,
        service.report,
        addresses=lambda: lan_addresses(holder[0].server_port) if holder else [],
    )
    try:
        server = ThreadingHTTPServer((host, args.port), _handler(app))
    except (OSError, OverflowError):
        print(
            "Cannot open that port; is Habiwise already running? Choose another "
            "with --port.",
            file=sys.stderr,
        )
        return 1
    holder.append(server)
    stop = threading.Event()

    def shut_down(*_: object) -> None:
        stop.set()
        threading.Thread(target=server.shutdown).start()

    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), shut_down)
    print(f"Habiwise serves {home} on port {server.server_port}.")
    print(f"On this computer's screen: http://127.0.0.1:{server.server_port}/")
    if not args.local_only:
        for address in lan_addresses(server.server_port):
            print(f"Other devices (pair once): {address}")
    print("Press Ctrl+C to stop.", flush=True)
    # Start refreshing only after the last print: a job captures standard output.
    worker = threading.Thread(target=_loop, args=(service, stop), name="refresh")
    worker.start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        worker.join(timeout=60)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
