"""Who may call the API (DESIGN §11, §15).

One admin token. It is sent as ``Authorization: Bearer``, or exchanged once for
a session cookie, either with the token itself or with a pairing code that a
signed-in computer showed (to sign a phone in).

A session is not stored: the cookie carries its expiry and a MAC under a key
derived from the token. So a restart signs nobody out, and changing the token
signs everybody out.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path

TOKEN_FILE = "token"
SESSION_COOKIE = "odt_session"
SESSION_TTL_S = 30 * 24 * 3600
CODE_TTL_S = 300

#: No 0, 1, I, L, O or U: a code is read off one screen and typed on another.
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_CODE_LENGTH = 10
_MAX_CODES = 20

#: Refused sign-ins one client may make in a minute before it has to wait.
FAILURE_LIMIT = 10
_FAILURE_WINDOW_S = 60.0


def load_token(data_dir: Path, configured: str | None = None) -> tuple[str, Path | None]:
    """The admin token, and the file it was just written to if it is new.

    ``configured`` (``ODT_ADMIN_TOKEN``) wins and is never written down.
    Otherwise the token in ``data_dir/token`` is used, and created there (mode
    0600) on the first start.
    """
    if configured:
        return configured, None
    path = data_dir / TOKEN_FILE
    existing = _read_token(path)
    if existing:
        return existing, None
    token = secrets.token_urlsafe(32)
    # Written whole beside the real name, then linked to it: another process
    # starting now sees either no file or a complete one, and only one wins.
    scratch = data_dir / f".{TOKEN_FILE}.{os.getpid()}.{secrets.token_hex(4)}"
    descriptor = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(token + "\n")
        if path.exists() and not _read_token(path):
            path.unlink()  # an empty file holds no token
        try:
            os.link(scratch, path)
        except FileExistsError:
            winner = _read_token(path)
            if not winner:
                raise RuntimeError(f"{path} exists but holds no token") from None
            return winner, None
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(scratch)
    return token, path


def _read_token(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    if text and path.stat().st_mode & 0o077:
        with contextlib.suppress(OSError):
            path.chmod(0o600)
    return text


def same_secret(given: str, expected: str) -> bool:
    return hmac.compare_digest(
        given.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass")
    )


class Sessions:
    """Issues and checks the value of the session cookie."""

    def __init__(self, token: str) -> None:
        # Slow on purpose: a stolen cookie must not make a weak token cheap to guess.
        self._key = hashlib.scrypt(
            token.encode("utf-8", "surrogatepass"),
            salt=b"odt-session-v1",
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        )

    def issue(self, now: float | None = None) -> tuple[str, int]:
        """A new cookie value and the Unix time it stops working."""
        expires = int(now if now is not None else time.time()) + SESSION_TTL_S
        body = f"v1.{expires}.{secrets.token_hex(12)}"
        return f"{body}.{self._sign(body)}", expires

    def valid(self, value: str, now: float | None = None) -> bool:
        body, _, signature = value.rpartition(".")
        if not body or not same_secret(signature, self._sign(body)):
            return False
        parts = body.split(".")
        if len(parts) != 3 or parts[0] != "v1" or not parts[1].isdigit():
            return False
        return int(parts[1]) > (now if now is not None else time.time())

    def _sign(self, body: str) -> str:
        return hmac.new(
            self._key, body.encode("utf-8", "surrogatepass"), hashlib.sha256
        ).hexdigest()


def _normal(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


class PairingCodes:
    """Single-use codes that sign another device in, valid for five minutes.

    Held in memory: a restart forgets them, which only means asking for a new one.
    """

    def __init__(self) -> None:
        self._codes: dict[str, float] = {}
        self._lock = threading.Lock()

    def create(self, now: float | None = None) -> tuple[str, float]:
        now = now if now is not None else time.time()
        raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))
        expires = now + CODE_TTL_S
        with self._lock:
            self._codes = {code: at for code, at in self._codes.items() if at > now}
            while len(self._codes) >= _MAX_CODES:
                del self._codes[min(self._codes, key=self._codes.__getitem__)]
            self._codes[raw] = expires
        return f"{raw[:5]}-{raw[5:]}", expires

    def redeem(self, code: str, now: float | None = None) -> bool:
        """True once for each live code."""
        now = now if now is not None else time.time()
        with self._lock:
            expires = self._codes.pop(_normal(code), None)
        return expires is not None and expires > now


class LoginLimiter:
    """Slows down guessing: after ten refusals a client waits out the minute."""

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, client: str, now: float | None = None) -> bool:
        now = now if now is not None else time.monotonic()
        with self._lock:
            times = self._failures.get(client)
            if times is None:
                return False
            while times and times[0] <= now - _FAILURE_WINDOW_S:
                times.popleft()
            if not times:
                del self._failures[client]
                return False
            return len(times) >= FAILURE_LIMIT

    def failed(self, client: str, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        with self._lock:
            self._failures.setdefault(client, deque(maxlen=FAILURE_LIMIT)).append(now)
