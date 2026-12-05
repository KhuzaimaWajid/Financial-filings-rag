"""Password hashing and login tokens, standard library + PyJWT only.

Passwords: scrypt (memory-hard, in hashlib) with a random 16-byte salt, stored as
    scrypt$<N>$<r>$<p>$<salt b64>$<hash b64>
so the cost parameters can be raised later without breaking old hashes.
Tokens: HS256 JWTs carrying the user id (`sub`), email and expiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
from typing import Any, Dict, Optional

import jwt

_N, _R, _P = 2**14, 8, 1
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8


class InvalidToken(Exception):
    """Token missing, malformed, expired or not signed by us."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_valid_email(email: str) -> bool:
    return len(email) <= 320 and bool(_EMAIL_RE.match(email))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str, *, salt: Optional[bytes] = None) -> str:
    salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def create_token(user_id: int, email: str, secret: str, ttl_minutes: int, now: Optional[float] = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = {"sub": str(user_id), "email": email, "iat": issued, "exp": issued + ttl_minutes * 60}
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(token: str, secret: str) -> Dict[str, Any]:
    try:
        payload: Dict[str, Any] = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise InvalidToken(str(exc)) from exc
    return payload
