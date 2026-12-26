"""Read-only access to a Liberty Global cable gateway (Ziggo SmartWifi modem and kin).

The gateway's local REST API is not officially documented. The paths, the login flow
and the field names used here follow the community client `liberty-global-gateway`
(https://github.com/abovecolin/liberty-global-gateway, MIT licence, verified by its
author only on a Sagemcom F3896LG with Ziggo firmware LG-RDK_12.13.16). Nothing here
has been confirmed live by this project; see docs/integrations/ziggo-modem.md.

Safety by construction, not by convention:
- Only `GET` of paths listed in `READ_PATHS`, one `GET` of the public lockout status,
  one `POST` of the login and the `DELETE` that ends the own session can be sent. There
  is no generic request method, so a restart, UPnP, LED or any other change cannot be
  expressed by a caller, not even by mistake.
- The gateway allows exactly one logged-in session. A session is always ended again,
  and no login is ever repeated: the first refusal stops everything.
- The host must be a private or link-local IP address, because the gateway's
  certificate is self-signed and cannot be verified.
"""

import http.client
import ipaddress
import json
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from habiwise import _credentials

API: Final = "/rest/v1"
LOCALIZATION: Final = "/system/localization"
LOGIN: Final = "/user/login"
BUSY_ERROR_CODE: Final = 65545
"""The gateway's own code for "A user is logged in!" (as documented by the client)."""
REQUEST_TIMEOUT: Final = 10.0
HOSTS_TIMEOUT: Final = 60.0
MAX_BODY: Final = 4 * 1024 * 1024

READ_PATHS: Final = frozenset(
    {
        "/system/info",
        "/system/modemmode",
        "/system/softwareupdate",
        "/cablemodem/state",
        "/cablemodem/downstream",
        "/cablemodem/upstream",
        "/cablemodem/registration",
        "/cablemodem/eventlog",
        "/network/hosts?connectedOnly=true",
        "/network/upnp",
        "/network/ipv4/dmz",
        "/network/portforwarding",
        "/network/ipv4/firewall",
    }
)
"""Everything that is ever read after login. Addresses of the household (the LAN and the
public WAN address), Wi-Fi settings and the telephone lines are deliberately absent."""


class GatewayError(Exception):
    """Base of every failure here. Messages never contain the password or a token."""


class Unreachable(GatewayError):
    """No usable answer from the host."""


class LoginRefused(GatewayError):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind
        """`busy` (someone else is logged in), `locked` or `refused`."""


class ForbiddenPath(GatewayError):
    """A path outside `READ_PATHS` was requested."""


@dataclass(frozen=True)
class Reply:
    status: int
    data: Any


class Transport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Mapping[str, object] | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> Reply: ...


def check_host(host: str) -> str:
    """Accept only a private or link-local IP address (no names, no public hosts)."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(
            "The gateway address must be an IP address such as 192.168.178.1."
        ) from None
    if (
        not (address.is_private or address.is_link_local)
        or address.is_loopback
        or address.is_unspecified
    ):
        raise ValueError(
            "The gateway address must be a private address on your own network."
        )
    return str(address)


class HttpsTransport:
    """HTTPS to the gateway. The certificate is self-signed, so it is not verified; that is
    why `check_host` limits this to the home network. No redirects, no proxy."""

    def __init__(self, host: str, port: int = 443) -> None:
        self.host = check_host(host)
        self.port = port
        self._context = ssl.create_default_context()
        self._context.check_hostname = False
        self._context.verify_mode = ssl.CERT_NONE

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Mapping[str, object] | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> Reply:
        headers = {"User-Agent": "habiwise-discovery", "Accept": "application/json"}
        payload = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=timeout, context=self._context
        )
        try:
            connection.request(method, API + path, body=payload, headers=headers)
            response = connection.getresponse()
            raw = response.read(MAX_BODY + 1)
        except (OSError, http.client.HTTPException) as error:
            raise Unreachable(type(error).__name__) from None
        finally:
            connection.close()
        if len(raw) > MAX_BODY:
            raise Unreachable("answer too large")
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        return Reply(response.status, data)


def _error_code(data: Any) -> object:
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            return error.get("errorCode")
        return data.get("errorCode")
    return None


class Session:
    """A logged-in session. Can only read `READ_PATHS` and end itself."""

    def __init__(self, transport: Transport, user_id: str, token: str) -> None:
        self._transport = transport
        self._user_id = user_id
        self._token: str | None = token
        _credentials.register_secret(token)

    def get(self, path: str) -> Reply:
        if path not in READ_PATHS:
            raise ForbiddenPath(path)
        if self._token is None:
            raise GatewayError("session ended")
        timeout = (
            HOSTS_TIMEOUT if path.startswith("/network/hosts") else REQUEST_TIMEOUT
        )
        return self._transport.request("GET", path, token=self._token, timeout=timeout)

    def logout(self) -> bool:
        """End the session; True when the gateway confirmed. Safe to call twice."""
        if self._token is None:
            return True
        token, self._token = self._token, None
        try:
            reply = self._transport.request(
                "DELETE", f"/user/{self._user_id}/token/{token}", token=token
            )
        except GatewayError:
            return False
        return reply.status in (200, 202, 204)


class Gateway:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def probe(self, path: str) -> int | None:
        """Status code of an unauthenticated `GET`, for a path in `READ_PATHS` or the
        localization. None when there was no answer."""
        if path != LOCALIZATION and path not in READ_PATHS:
            raise ForbiddenPath(path)
        try:
            return self._transport.request("GET", path).status
        except Unreachable:
            return None

    def localization(self) -> dict[str, Any] | None:
        """The public identification (model), without a password; None if unavailable."""
        try:
            reply = self._transport.request("GET", LOCALIZATION)
        except Unreachable:
            return None
        data = reply.data
        if reply.status == 200 and isinstance(data, dict):
            block = data.get("localization")
            return block if isinstance(block, dict) else None
        return None

    def lockout(self) -> tuple[int, int] | None:
        """(failed attempts in a row, seconds of lockout) from the public login status."""
        try:
            reply = self._transport.request("GET", LOGIN)
        except Unreachable:
            return None
        data = reply.data
        details = data.get("loginDetails") if isinstance(data, dict) else None
        if reply.status != 200 or not isinstance(details, dict):
            return None
        failures, seconds = (
            details.get("numberOfContiguousFailures"),
            details.get("lockoutTime"),
        )
        if isinstance(failures, int) and isinstance(seconds, int):
            return failures, seconds
        return None

    def login(self, password: str) -> Session:
        """One login attempt. Never repeated: the first refusal raises `LoginRefused`."""
        _credentials.register_secret(password)
        reply = self._transport.request("POST", LOGIN, body={"password": password})
        if reply.status == 503 or _error_code(reply.data) == BUSY_ERROR_CODE:
            raise LoginRefused("busy")
        created = reply.data.get("created") if isinstance(reply.data, dict) else None
        if reply.status in (200, 201) and isinstance(created, dict):
            token, user_id = created.get("token"), created.get("userId")
            if isinstance(token, str) and token and user_id is not None:
                return Session(self._transport, str(user_id), token)
        raise LoginRefused("refused")
