"""Password hashes, the signed session cookie, and the limit on failed logins.

The formats are the same in the Node edition, so both can share one database.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

SESSION_COOKIE = "super_admin_session"
SESSION_SECONDS = 2 * 60 * 60
REMEMBER_SECONDS = 30 * 24 * 60 * 60

# What a new hash costs. A stored hash names its own cost, so a change here keeps old passwords working.
COST = {"n": 2**14, "r": 8, "p": 5}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **COST)
    return f"scrypt${COST['n']}${COST['r']}${COST['p']}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        name, n, r, p, salt, key = stored.split("$")
        if name != "scrypt":
            return False
        found = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(found, _unb64(key))
    except ValueError:
        return False


# Checked when the username is unknown, so that the answer takes as long as for a wrong password.
DUMMY_HASH = hash_password(secrets.token_hex(16))


@dataclass
class Session:
    """What the signed cookie holds. It is signed, not encrypted: keep secrets out of it."""

    user: str = ""
    mark: str = ""
    """Derived from the password hash and the two-factor secret, so that a new one ends the other sessions."""
    csrf: str = field(default_factory=lambda: _b64(secrets.token_bytes(24)))
    issued: int = 0
    remember: bool = False
    pending: str = ""
    """The account whose password was right and that still has to give a code. Not signed in."""
    until: int = 0
    """When the pending login ends."""
    notice: str = ""
    problem: str = ""


class Signer:
    def __init__(self, secret: str) -> None:
        if len(secret) < 32:
            raise ValueError("Super Admin: the secret must have at least 32 characters.")
        self._key = hashlib.sha256(b"super-admin.session" + secret.encode()).digest()
        self._vault, self._seal, self._codes = (
            hashlib.sha256(name + secret.encode()).digest() for name in (b"super-admin.vault", b"super-admin.seal", b"super-admin.codes")
        )

    def encrypt(self, text: str) -> str:
        """For what the database keeps but nobody may read there. The nonce is random, so equal texts look different."""
        nonce, data = secrets.token_bytes(16), text.encode()
        body = nonce + bytes(a ^ b for a, b in zip(data, self._stream(nonce, len(data))))
        return f"v1.{_b64(body)}.{_b64(hmac.new(self._seal, body, hashlib.sha256).digest())}"

    def decrypt(self, sealed: str) -> str:
        """The text, or nothing when it was changed or encrypted with another secret."""
        version, _, rest = sealed.partition(".")
        body, _, tag = rest.partition(".")
        try:
            data = _unb64(body)
        except ValueError:
            return ""
        if version != "v1" or not hmac.compare_digest(_b64(hmac.new(self._seal, data, hashlib.sha256).digest()).encode(), tag.encode()):
            return ""
        return bytes(a ^ b for a, b in zip(data[16:], self._stream(data[:16], len(data) - 16))).decode()

    def _stream(self, nonce: bytes, size: int) -> bytes:
        """HMAC-SHA256 as a stream cipher in counter mode: the standard library has no AES."""
        blocks = (hmac.new(self._vault, nonce + n.to_bytes(4, "big"), hashlib.sha256).digest() for n in range(size // 32 + 1))
        return b"".join(blocks)[:size]

    def digest(self, code: str) -> str:
        """What is stored of a recovery code. The code is random, so it needs no slow hash."""
        return hmac.new(self._codes, code.encode(), hashlib.sha256).hexdigest()

    def _sign(self, text: str) -> str:
        return _b64(hmac.new(self._key, text.encode(), hashlib.sha256).digest())

    def mark(self, password_hash: str, two_factor: str = "") -> str:
        """``two_factor`` is the encrypted secret once two-factor login is on, so that turning it on or off ends other sessions."""
        return self._sign("mark:" + password_hash + ("|" + two_factor if two_factor else ""))[:22]

    def dump(self, session: Session) -> str:
        session.issued = int(time.time())
        data: dict[str, Any] = {k: v for k, v in session.__dict__.items() if v}
        body = _b64(json.dumps(data, separators=(",", ":")).encode())
        return f"{body}.{self._sign(body)}"

    def load(self, cookie: str) -> Session | None:
        """The session, or None when the cookie is missing, changed or too old."""
        body, _, signature = cookie.partition(".")
        if not body or not hmac.compare_digest(signature.encode(), self._sign(body).encode()):
            return None
        try:
            session = Session(**json.loads(_unb64(body)))
        except (TypeError, ValueError):
            return None
        lifetime = REMEMBER_SECONDS if session.remember else SESSION_SECONDS
        return session if time.time() - session.issued < lifetime else None


class Throttle:
    """Counts failed attempts, in the memory of this process."""

    def __init__(self, limit: int = 5, seconds: int = 60) -> None:
        self.limit, self.seconds = limit, seconds
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        with self._lock:
            recent = [t for t in self._fails.get(key, []) if time.monotonic() - t < self.seconds]
            if recent:
                self._fails[key] = recent
            else:
                self._fails.pop(key, None)
            return len(recent) >= self.limit

    def wait(self, key: str) -> int:
        """The seconds until another attempt is allowed."""
        with self._lock:
            recent = self._fails.get(key, [])[-self.limit :]
            return max(0, int(recent[0] + self.seconds - time.monotonic()) + 1) if len(recent) == self.limit else 0

    def fail(self, key: str) -> None:
        with self._lock:
            if len(self._fails) > 10_000:
                now = time.monotonic()
                self._fails = {k: v for k, v in self._fails.items() if now - v[-1] < self.seconds}
            self._fails.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)
