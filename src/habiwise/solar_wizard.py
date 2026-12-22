"""Run the visual solar setup wizard as a short-lived local web page.

The page talks only to this process. This process contacts PDOK and 3DBAG only
when the user opens the aerial image or asks for roof geometry, and writes the
solar file only after an explicit confirmation. Stop it with Ctrl+C.
"""

import hmac
import json
import math
import secrets
import socket
import sys
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import date
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from habiwise import bag3d, pdok_aerial, solar_setup
from habiwise._cli import SafeArgumentParser
from habiwise.home import HomeProfile
from habiwise.solar_roof import GeoPoint, RoofSurface, bearing, match_surface
from habiwise.startup import ConfigurationError, load_home_profile

_PROTOTYPES = Path(__file__).resolve().parents[2] / "prototypes"
_STATIC = {
    "/": ("solar-wizard/index.html", "text/html; charset=utf-8"),
    "/wizard.css": ("solar-wizard/wizard.css", "text/css; charset=utf-8"),
    "/wizard.js": ("solar-wizard/wizard.js", "text/javascript; charset=utf-8"),
    "/strings.js": ("solar-wizard/strings.js", "text/javascript; charset=utf-8"),
    "/tokens.css": ("morning-studio/styles/tokens.css", "text/css; charset=utf-8"),
}
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob:; connect-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
MAX_BODY = 64 * 1024
TOKEN_HEADER = "X-Habiwise-Token"

type Response = tuple[int, str, bytes]


class WizardApp:
    """Request handling without sockets, so it can be tested offline."""

    def __init__(
        self,
        profile: HomeProfile,
        solar_path: Path,
        token: str,
        aerial: Callable[[float, float, int], bytes] = pdok_aerial.fetch_aerial,
        roofs: Callable[[float, float], tuple[RoofSurface, ...]] = bag3d.fetch_roofs,
    ) -> None:
        self.profile = profile
        self.solar_path = solar_path
        self.token = token
        self._aerial = lru_cache(maxsize=48)(aerial)
        self._roofs = lru_cache(maxsize=8)(roofs)
        self._surfaces: tuple[RoofSurface, ...] = ()

    @property
    def dutch(self) -> bool:
        return self.profile.country_code == "NL"

    def handle(
        self, method: str, target: str, headers: Mapping[str, str], body: bytes
    ) -> Response:
        url = urlsplit(target)
        if method == "GET" and url.path in _STATIC:
            name, kind = _STATIC[url.path]
            try:
                return 200, kind, (_PROTOTYPES / name).read_bytes()
            except OSError:
                return _error(500, "missing-files", "Run from a Habiwise checkout.")
        if not url.path.startswith("/api/"):
            return _error(404, "not-found", "Not found.")
        given = headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(given.encode(), self.token.encode()):
            return _error(403, "token", "Open the address printed by the wizard.")
        try:
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if method == "GET":
                return self._get(url.path, query)
            if method == "POST":
                document = json.loads(body)
                if not isinstance(document, dict):
                    raise ValueError
                return self._post(url.path, document)
            return _error(405, "method", "Unsupported method.")
        except solar_setup.Conflict as error:
            return _error(409, "conflict", str(error))
        except ConfigurationError as error:
            return _error(400, "invalid", str(error))
        except pdok_aerial.AerialUnavailable as error:
            return _error(502, "imagery", str(error))
        except bag3d.RoofsUnavailable as error:
            return _error(502, "roofs", str(error))
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return _error(400, "invalid", "Invalid request.")
        except OSError:
            return _error(500, "file", "Cannot read or write the solar file.")

    def _get(self, path: str, query: Mapping[str, str]) -> Response:
        if path == "/api/context":
            existing = solar_setup.load_existing(self.solar_path)
            home = self.profile.coordinates
            covered = (
                self.dutch
                and home is not None
                and pdok_aerial.covers(home.latitude, home.longitude)
            )
            return _json(
                {
                    "home": None
                    if home is None
                    else {"lat": home.latitude, "lon": home.longitude},
                    "imagery": covered,
                    "spans": pdok_aerial.SPANS_M,
                    "attribution": {
                        "imagery": pdok_aerial.ATTRIBUTION,
                        "roofs": bag3d.ATTRIBUTION,
                        "roofs_url": bag3d.ATTRIBUTION_URL,
                    },
                    "file": self.solar_path.name,
                    "draft": solar_setup.draft_of(existing) if existing else None,
                    "base": existing.fingerprint if existing else None,
                }
            )
        if path == "/api/imagery":
            latitude, longitude = _position(query["lat"], query["lon"])
            self._require_dutch()
            image = self._aerial(latitude, longitude, int(query["span"]))
            return 200, "image/jpeg", image
        if path == "/api/roofs":
            latitude, longitude = _position(query["lat"], query["lon"])
            self._require_dutch()
            self._surfaces = self._roofs(latitude, longitude)
            return _json({"surfaces": [asdict(item) for item in self._surfaces]})
        return _error(404, "not-found", "Not found.")

    def _post(self, path: str, document: dict[str, object]) -> Response:
        if path == "/api/derive":
            arrow = _points(document.get("arrow"), 0, 2)
            outline = _points(document.get("outline"), 0, 32)
            match = match_surface(outline, self._surfaces)
            direction = None
            if len(arrow) == 2:
                direction = round(bearing(arrow[0], arrow[1]), 1) % 360
            return _json(
                {
                    "arrow_azimuth": direction,
                    "match": match.status.value,
                    "surface": asdict(match.surface) if match.surface else None,
                }
            )
        draft = document["draft"]
        if not isinstance(draft, dict):
            raise ValueError
        if path == "/api/preview":
            installation = solar_setup.validate(
                draft, solar_setup.load_existing(self.solar_path)
            )
            home = self.profile.coordinates
            if home is None:
                return _json({"preview": None})
            day = date.fromisoformat(str(document["date"]))
            if not 2000 <= day.year <= 2100:
                raise ValueError
            return _json(
                {
                    "preview": solar_setup.preview(
                        installation, home, self.profile.timezone, day
                    )
                }
            )
        if path == "/api/save":
            if document.get("confirm") is not True:
                raise ConfigurationError("Saving needs an explicit confirmation.")
            base = document.get("base")
            fingerprint = solar_setup.save(
                self.solar_path, draft, None if base is None else str(base)
            )
            return _json({"saved": self.solar_path.name, "base": fingerprint})
        return _error(404, "not-found", "Not found.")

    def _require_dutch(self) -> None:
        if not self.dutch:
            raise pdok_aerial.AerialUnavailable(
                "Dutch geographic data is only used for a home in the Netherlands."
            )


def _position(latitude: str, longitude: str) -> tuple[float, float]:
    lat, lon = float(latitude), float(longitude)
    if not (math.isfinite(lat) and math.isfinite(lon)) or not pdok_aerial.covers(
        lat, lon
    ):
        raise ValueError
    # About 1 cm: enough for the map and keeps the image cache effective.
    return round(lat, 7), round(lon, 7)


def _points(value: object, minimum: int, maximum: int) -> list[GeoPoint]:
    if value is None:
        return []
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError
    points = []
    for item in value:
        lat, lon = float(item[0]), float(item[1])
        if not (abs(lat) <= 90 and abs(lon) <= 180):
            raise ValueError
        points.append((lat, lon))
    return points


def _json(value: object, status: int = 200) -> Response:
    body = json.dumps(value, allow_nan=False).encode()
    return status, "application/json", body


def _error(status: int, code: str, message: str) -> Response:
    return _json({"error": code, "message": message}, status)


def _handler(app: WizardApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def do_GET(self) -> None:
            self._respond("GET", b"")

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self._send(_error(413, "too-large", "Request too large."))
                return
            self._respond("POST", self.rfile.read(length))

        def _respond(self, method: str, body: bytes) -> None:
            headers = {TOKEN_HEADER: self.headers.get(TOKEN_HEADER, "")}
            self._send(app.handle(method, self.path, headers, body))

        def _send(self, response: Response) -> None:
            status, kind, body = response
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """No request log: query strings contain the home position."""

    return Handler


def _lan_address() -> str:
    """This computer's address on the local network; sends no packet."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # reserved documentation address
            return str(probe.getsockname()[0])
        except OSError:
            return socket.gethostname()


def main(argv: list[str] | None = None) -> int:
    parser = SafeArgumentParser(description="Visual solar installation setup.")
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument(
        "--solar",
        type=Path,
        default=Path("solar.local.toml"),
        help="Solar file to create or update (default: %(default)s)",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--lan",
        action="store_true",
        help="Also accept a phone or tablet on your own network (plain HTTP)",
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        profile = load_home_profile(args.config)
        if profile is None:
            raise ConfigurationError("The configuration has no [home] profile.")
        if not args.solar.name.endswith(".local.toml"):
            raise ConfigurationError(
                "Name the solar file *.local.toml so that Git ignores it."
            )
        solar_setup.load_existing(args.solar)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    token = secrets.token_urlsafe(24)
    app = WizardApp(profile, args.solar, token)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    try:
        server = ThreadingHTTPServer((host, args.port), _handler(app))
    except (OSError, OverflowError):
        print("Cannot open that port. Choose another with --port.", file=sys.stderr)
        return 1
    address = f"http://127.0.0.1:{server.server_port}/#{token}"
    print(f"Solar wizard: {address}")
    if args.lan:
        print(f"On your phone:  http://{_lan_address()}:{server.server_port}/#{token}")
        print("Only on a network you trust: the connection is not encrypted.")
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
