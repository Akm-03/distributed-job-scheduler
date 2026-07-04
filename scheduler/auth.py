from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

from .config import auth_secret


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return "pbkdf2_sha256$120000$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, rounds, salt_b64, digest_b64 = stored.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_b64)
        expected = base64.urlsafe_b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(rounds))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def create_token(user: dict, ttl_seconds: int = 24 * 3600) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user["id"],
        "org_id": user["org_id"],
        "email": user["email"],
        "role": user["role"],
        "exp": int(time.time()) + ttl_seconds,
    }
    unsigned = ".".join(
        [_b64(json.dumps(header, separators=(",", ":")).encode()), _b64(json.dumps(payload, separators=(",", ":")).encode())]
    )
    sig = hmac.new(auth_secret(), unsigned.encode(), hashlib.sha256).digest()
    return f"{unsigned}.{_b64(sig)}"


@dataclass(frozen=True)
class Principal:
    id: int
    org_id: int
    email: str
    role: str


def parse_token(token: str) -> Principal:
    try:
        header_b64, payload_b64, sig_b64 = token.split(".", 2)
        unsigned = f"{header_b64}.{payload_b64}"
        expected = hmac.new(auth_secret(), unsigned.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(sig_b64)):
            raise ValueError("bad signature")
        payload = json.loads(_unb64(payload_b64))
        if int(payload["exp"]) < int(time.time()):
            raise ValueError("expired")
        return Principal(int(payload["sub"]), int(payload["org_id"]), payload["email"], payload["role"])
    except Exception as exc:
        raise ValueError("invalid token") from exc
