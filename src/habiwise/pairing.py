"""Pair a phone with the household once, with a short code shown on the host.

Anyone on the home network can reach the service, so reaching it grants nothing.
A code is created only from the host's own screen, lives five minutes, works
once and is never written to disk or to a log. Five wrong guesses lock pairing
for ten minutes and discard the code. A paired phone holds a random device
token; only its SHA-256 hash is stored, so the file cannot be used to sign in.
"""

import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habiwise import local_credentials

CODE_LIFETIME = timedelta(minutes=5)
LOCK_LIFETIME = timedelta(minutes=10)
MAX_WRONG = 5
MAX_DEVICES = 20
CODE_DIGITS = 6
FILE_NAME = "devices.local.json"


class Locked(Exception):
    def __init__(self, until: datetime) -> None:
        super().__init__("Pairing is locked.")
        self.until = until


class Pairing:
    def __init__(
        self, path: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._code: str | None = None
        self._expires = datetime.min.replace(tzinfo=UTC)
        self._wrong = 0
        self._locked_until: datetime | None = None
        self._hashes = self._load()

    def new_code(self) -> tuple[str, timedelta]:
        """Create a code, replacing any earlier one. Call it only for the host's screen."""
        with self._lock:
            now = self._clock()
            if self._locked_until and now < self._locked_until:
                raise Locked(self._locked_until)
            self._locked_until = None
            self._code = f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"
            self._expires = now + CODE_LIFETIME
            self._wrong = 0
            return self._code, CODE_LIFETIME

    def redeem(self, code: str) -> str | None:
        """Return a new device token for the right code, else None."""
        with self._lock:
            now = self._clock()
            if self._locked_until and now < self._locked_until:
                raise Locked(self._locked_until)
            live = self._code is not None and now < self._expires
            if (
                live
                and self._code is not None
                and hmac.compare_digest(code.encode(), self._code.encode())
            ):
                self._code = None
                token = secrets.token_urlsafe(32)
                if len(self._hashes) >= MAX_DEVICES:
                    self._hashes = self._hashes[1:]
                self._hashes = [*self._hashes, _hash(token)]
                self._save()
                return token
            if live:
                self._wrong += 1
                if self._wrong >= MAX_WRONG:
                    self._code = None
                    self._locked_until = now + LOCK_LIFETIME
            return None

    def attempts_left(self) -> int:
        with self._lock:
            return max(0, MAX_WRONG - self._wrong)

    def is_paired(self, token: str) -> bool:
        if not token:
            return False
        candidate = _hash(token)
        with self._lock:
            return any(hmac.compare_digest(candidate, known) for known in self._hashes)

    def device_count(self) -> int:
        with self._lock:
            return len(self._hashes)

    def forget_all(self) -> None:
        with self._lock:
            self._hashes = []
            self._save()

    def _load(self) -> list[str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            hashes = data["devices"]
            if isinstance(hashes, list) and all(
                isinstance(item, str) and len(item) == 64 for item in hashes
            ):
                return hashes[-MAX_DEVICES:]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return []

    def _save(self) -> None:
        local_credentials.write_private_text(
            self._path, json.dumps({"devices": self._hashes}) + "\n"
        )


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
