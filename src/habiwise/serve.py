"""Run Habiwise as a service: refresh every source and show Morning Studio.

One process keeps the household's sources fresh on their own rhythms (see
`home_jobs`) and serves the studio on the home network. The studio and its data
open only on the host's own screen or on a phone paired with a code from that
screen (see `pairing`). Devices outside the private network are refused.

The connection is plain HTTP. That is acceptable for a snapshot on a network
you trust, but keys must never cross it: this service has no place to type one
from a phone. Keys are entered on the host (see `docs/running-at-home.md`).
"""

import http.cookies
import ipaddress
import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from habiwise import home_jobs, morning_studio, pairing
from habiwise._cli import SafeArgumentParser, bounded_whole_number
from habiwise.runtime import Scheduler
from habiwise.solar_wizard import _lan_address

DEFAULT_PORT = 8780
DEFAULT_HOME = Path.home() / ".habiwise"
COOKIE = "hw_device"
MAX_BODY = 4 * 1024
TICK_SECONDS = 10
_PROTOTYPES = Path(__file__).resolve().parents[2] / "prototypes"
_STUDIO = _PROTOTYPES / "morning-studio"
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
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
_DATA_FOLDERS = (morning_studio.BASEMAP_DIR, "news")
_PUBLIC = {
    "/pair.css": ("pair/pair.css", None),
    "/pair.js": ("pair/pair.js", None),
    "/tokens.css": ("morning-studio/styles/tokens.css", None),
    "/controls.css": ("shared/controls.css", None),
}
_LOCAL_NAMES = ("localhost", "127.0.0.1", "[::1]")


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


class ServiceApp:
    """Request handling without sockets, so it can be tested offline."""

    def __init__(
        self,
        home: Path,
        book: pairing.Pairing,
        report: Callable[[], list[dict[str, object]]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.home = home
        self.book = book
        self.report = report
        self.clock = clock

    def handle(
        self,
        method: str,
        target: str,
        headers: Mapping[str, str],
        body: bytes,
        client: str,
    ) -> Reply:
        if not _private(client):
            return _error(403, "network", "Only the home network can use Habiwise.")
        host = headers.get("Host", "")
        if not _host_ok(host):
            return _error(421, "host", "Use the address printed by Habiwise.")
        origin = headers.get("Origin")
        if method == "POST" and origin and urlsplit(origin).netloc != host:
            return _error(403, "origin", "Cross-site requests are refused.")
        screen = _is_screen(client, host)
        allowed = screen or self.book.is_paired(_device(headers.get("Cookie", "")))
        path = urlsplit(target).path
        try:
            if method == "GET":
                return self._get(path, allowed, screen)
            if method == "POST":
                return self._post(path, body, allowed, screen)
        except pairing.Locked as locked:
            wait = max(0, int((locked.until - self.clock()).total_seconds()))
            return _error(429, "locked", f"Pairing is locked for {wait} seconds.")
        except (ValueError, KeyError, TypeError):
            return _error(400, "invalid", "Invalid request.")
        return _error(405, "method", "Not allowed.")

    def _get(self, path: str, allowed: bool, screen: bool) -> Reply:
        if path in _PUBLIC:
            return _file(_PROTOTYPES, _PUBLIC[path][0])
        if path == "/pair" and screen:
            return _file(_PROTOTYPES, "pair/screen.html")
        if path == "/":
            name = "morning-studio/index.html" if allowed else "pair/index.html"
            return _file(_PROTOTYPES, name)
        if not allowed:
            return _error(403, "pairing", "Pair this device first.")
        if path == "/api/status":
            return self._status()
        if path.startswith("/data/"):
            return self._data(path.removeprefix("/data/"))
        if path.startswith(("/js/", "/styles/")):
            return _file(_STUDIO, path.removeprefix("/"))
        return _error(404, "not-found", "Not found.")

    def _post(self, path: str, body: bytes, allowed: bool, screen: bool) -> Reply:
        if len(body) > MAX_BODY:
            return _error(413, "too-large", "Request too large.")
        if path == "/api/pair/code" and screen:
            code, lifetime = self.book.new_code()
            return _json({"code": code, "expiresIn": int(lifetime.total_seconds())})
        if path == "/api/pair":
            document = json.loads(body)
            code = document["code"]
            if not isinstance(code, str) or not code.isdigit() or len(code) > 12:
                raise ValueError
            token = self.book.redeem(code)
            if token is None:
                return _json(
                    {"error": "code", "remaining": self.book.attempts_left()}, 403
                )
            cookie = (
                f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"
            )
            return _json({"ok": True}, headers=(("Set-Cookie", cookie),))
        if path == "/api/unpair":
            if not screen:
                return _error(403, "screen", "Only the host's own screen can do this.")
            self.book.forget_all()
            return _json({"ok": True})
        if not allowed:
            return _error(403, "pairing", "Pair this device first.")
        return _error(404, "not-found", "Not found.")

    def _status(self) -> Reply:
        return _json(
            {
                "now": self.clock().isoformat(),
                "devices": self.book.device_count(),
                "sources": self.report(),
            }
        )

    def _data(self, relative: str) -> Reply:
        top = relative.split("/", 1)[0]
        if relative in _DATA_FILES or ("/" in relative and top in _DATA_FOLDERS):
            return _file(self.home / home_jobs.DATA, relative)
        return _error(404, "not-found", "Not found.")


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


def _host_ok(host: str) -> bool:
    """Refuse names that could belong to a web page trying to reach this service."""
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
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
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    return loopback and name in _LOCAL_NAMES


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
        self.scheduler = scheduler or Scheduler(home_jobs.build_jobs(home))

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
        f"http://127.0.0.1:{port}/api/pair/code", data=b"{}", method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            data = json.loads(response.read())
    except OSError:
        print("Habiwise is not running here, or pairing is locked.", file=sys.stderr)
        return 1
    print(
        f"Pairing code: {data['code']}  (valid for {data['expiresIn'] // 60} minutes)"
    )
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
    args = parser.parse_args(argv)
    if args.pair:
        return request_code(args.port)
    home = args.home.expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    os.chdir(
        home
    )  # relative defaults (.local.env, caches) then live in the home folder
    service = Service(home)
    book = pairing.Pairing(home / pairing.FILE_NAME)
    app = ServiceApp(home, book, service.report)
    host = "127.0.0.1" if args.local_only else "0.0.0.0"
    try:
        server = ThreadingHTTPServer((host, args.port), _handler(app))
    except (OSError, OverflowError):
        print(
            "Cannot open that port; is Habiwise already running? Choose another "
            "with --port.",
            file=sys.stderr,
        )
        return 1
    stop = threading.Event()
    worker = threading.Thread(target=_loop, args=(service, stop), name="refresh")
    worker.start()

    def shut_down(*_: object) -> None:
        stop.set()
        threading.Thread(target=server.shutdown).start()

    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), shut_down)
    print(f"Habiwise serves {home} on port {server.server_port}.")
    print(f"On this computer's screen: http://127.0.0.1:{server.server_port}/")
    if not args.local_only:
        print(f"Other devices (pair once): {_lan_names(server.server_port)}")
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    finally:
        stop.set()
        worker.join(timeout=60)
        server.server_close()
    return 0


def _lan_names(port: int) -> str:
    import socket

    return f"http://{_lan_address()}:{port}/ or http://{socket.gethostname()}.local:{port}/"


if __name__ == "__main__":
    raise SystemExit(main())
