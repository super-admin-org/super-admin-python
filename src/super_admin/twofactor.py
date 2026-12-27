"""The codes of two-factor login: those of RFC 6238 that authenticator apps show, and the recovery codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

PERIOD = 30
WINDOW = 1
"""How many codes before and after the current one are accepted, for a phone whose clock is off."""
RECOVERY_CODES = 8


def new_secret() -> str:
    """A random secret of 160 bits, as RFC 4226 recommends."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def current_step() -> int:
    return int(time.time()) // PERIOD


def code_at(secret: str, step: int) -> str:
    """The 6-digit code of a time step."""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f"{(int.from_bytes(digest[start : start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def match(secret: str, code: str) -> int | None:
    """The time step of a code that is accepted now."""
    code, now = "".join(code.split()), current_step()
    for step in range(now - WINDOW, now + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None


def setup_link(issuer: str, account: str, secret: str) -> str:
    """What an authenticator app reads from the QR code. Apps show a plus sign as it is, so a space is %20."""
    issuer, account = quote(issuer, safe=""), quote(account, safe="")
    return f"otpauth://totp/{issuer}:{account}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period={PERIOD}"


def new_recovery_codes() -> list[str]:
    """Codes such as k7q2x-m4dzp, of 50 random bits each."""
    texts = [base64.b32encode(secrets.token_bytes(10)).decode().lower() for _ in range(RECOVERY_CODES)]
    return [f"{text[:5]}-{text[5:10]}" for text in texts]
