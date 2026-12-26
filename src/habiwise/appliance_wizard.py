"""Run the appliance setup wizard as a short-lived local web page.

The page talks only to this process, which contacts no one else. It writes the
planning file only after an explicit confirmation. Stop it with Ctrl+C. The
server plumbing is shared with the solar wizard.
"""

import hmac
import json
import secrets
import sys
import webbrowser
from collections.abc import Mapping
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from habiwise import planning_preview, planning_setup
from habiwise._cli import SafeArgumentParser
from habiwise.home import HomeProfile
from habiwise.morning_studio import DEFAULT_OUTPUT_DIR, SNAPSHOT_NAME
from habiwise.solar_wizard import (
    _PROTOTYPES,
    TOKEN_HEADER,
    Response,
    _error,
    _handler,
    _json,
    _lan_address,
)
from habiwise.startup import ConfigurationError, load_home_profile

_STATIC = {
    "/": ("appliance-wizard/index.html", "text/html; charset=utf-8"),
    "/wizard.css": ("appliance-wizard/wizard.css", "text/css; charset=utf-8"),
    "/wizard.js": ("appliance-wizard/wizard.js", "text/javascript; charset=utf-8"),
    "/strings.js": ("appliance-wizard/strings.js", "text/javascript; charset=utf-8"),
    "/tokens.css": ("morning-studio/styles/tokens.css", "text/css; charset=utf-8"),
    "/controls.css": ("shared/controls.css", "text/css; charset=utf-8"),
    "/controls.js": ("shared/controls.js", "text/javascript; charset=utf-8"),
}


class WizardApp:
    """Request handling without sockets, so it can be tested offline."""

    def __init__(
        self,
        profile: HomeProfile,
        path: Path,
        token: str,
        snapshot: Path | None = None,
    ) -> None:
        self.profile = profile
        self.path = path
        self.token = token
        self.snapshot = snapshot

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
            if method == "GET" and url.path == "/api/context":
                return _json(
                    {
                        "dutch": self.profile.country_code == "NL",
                        "file": self.path.name,
                        "draft": planning_setup.draft_of(self.path),
                        "base": planning_setup.fingerprint(self.path),
                        "order": list(planning_setup.APPLIANCES),
                    }
                )
            if method == "POST":
                document = json.loads(body)
                if not isinstance(document, dict) or not isinstance(
                    document.get("draft"), dict
                ):
                    raise ValueError
                return self._post(url.path, document)
            return _error(404, "not-found", "Not found.")
        except planning_setup.Conflict as error:
            return _error(409, "conflict", str(error))
        except ConfigurationError as error:
            return _error(400, "invalid", str(error))
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return _error(400, "invalid", "Invalid request.")
        except OSError:
            return _error(500, "file", "Cannot read or write the planning file.")

    def _post(self, path: str, document: dict[str, object]) -> Response:
        draft = document["draft"]
        assert isinstance(draft, dict)
        existing = planning_setup.load_raw(self.path)
        if path == "/api/preview":
            settings = planning_setup.validate(draft, existing)
            stored = (
                planning_preview.read_snapshot(self.snapshot) if self.snapshot else None
            )
            return _json(
                {
                    "preview": planning_preview.preview(
                        settings,
                        self.profile.timezone,
                        datetime.now(self.profile.timezone),
                        stored,
                    )
                }
            )
        if path == "/api/save":
            if document.get("confirm") is not True:
                raise ConfigurationError("Saving needs an explicit confirmation.")
            base = document.get("base")
            planning_setup.validate(draft, existing)
            had_file = self.path.exists()
            fingerprint = planning_setup.save(
                self.path, draft, None if base is None else str(base)
            )
            previous = self.path.name.removesuffix(".toml").removesuffix(".local")
            return _json(
                {
                    "saved": self.path.name,
                    "base": fingerprint,
                    "previous": had_file,
                    "previous_name": previous + ".previous.local.toml",
                }
            )
        return _error(404, "not-found", "Not found.")


def main(argv: list[str] | None = None) -> int:
    parser = SafeArgumentParser(description="Visual appliance setup.")
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument(
        "--planning",
        type=Path,
        default=Path("planning.local.toml"),
        help="Planning file to create or update (default: %(default)s)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Morning Studio output directory; its stored snapshot gives the example "
        "day real prices and solar production when present (default: %(default)s)",
    )
    parser.add_argument("--port", type=int, default=8766)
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
        if not args.planning.name.endswith(".local.toml"):
            raise ConfigurationError(
                "Name the planning file *.local.toml so that Git ignores it."
            )
        planning_setup.load_raw(args.planning)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    token = secrets.token_urlsafe(24)
    app = WizardApp(profile, args.planning, token, args.output_dir / SNAPSHOT_NAME)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    try:
        server = ThreadingHTTPServer((host, args.port), _handler(app))  # type: ignore[arg-type]
    except (OSError, OverflowError):
        print("Cannot open that port. Choose another with --port.", file=sys.stderr)
        return 1
    address = f"http://127.0.0.1:{server.server_port}/#{token}"
    print(f"Appliance wizard: {address}")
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
