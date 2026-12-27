"""Passwords, one-time tokens and rate limits."""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
from typing import Any

import psycopg
from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

PASSWORD_MIN = 10
# OWASP's first Argon2id profile is 19 MiB / t=2 / p=1; this one costs more. At most 4 at a time (4 × 64 MiB).
_ARGON = {"length": 32, "iterations": 3, "lanes": 1, "memory_cost": 64 * 1024}
_slots = threading.BoundedSemaphore(4)


def hash_password(password: str) -> str:
    with _slots:
        return Argon2id(salt=os.urandom(16), **_ARGON).derive_phc_encoded(password.encode())


def check_password(password: str, stored: str | None) -> bool:
    """Takes as long for an unknown account (stored=None) as for a known one."""
    with _slots:
        try:
            Argon2id.verify_phc_encoded(password.encode(), stored or _DUMMY)
        except InvalidKey:
            return False
    return stored is not None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    """What is stored of a random token: useless to whoever reads the database."""
    return hashlib.sha256(token.encode()).hexdigest()


# 10 characters out of 32 without look-alikes (no I, L, O, U): 50 bits, for a code typed by hand once
_CODE = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_code() -> str:
    c = "".join(secrets.choice(_CODE) for _ in range(10))
    return f"{c[:5]}-{c[5:]}"


def clean_code(typed: str) -> str:
    t = typed.upper().translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))
    return "".join(ch for ch in t if ch in _CODE)


class TooMany(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("too many attempts")
        self.retry_after = retry_after


def hit(c: psycopg.Connection[Any], key: str, limit: int, seconds: int, n: int = 1) -> None:
    """Counts one attempt for `key`; raises TooMany beyond `limit` per window. Run it in its own transaction:
    a refused request must still count."""
    r = c.execute("INSERT INTO cloud.rate_limits(key, window_start, hits) "
                  "VALUES (%(k)s, to_timestamp(floor(extract(epoch FROM now()) / %(s)s) * %(s)s), %(n)s) "
                  "ON CONFLICT (key, window_start) DO UPDATE SET hits = cloud.rate_limits.hits + %(n)s "
                  "RETURNING hits, ceil(extract(epoch FROM window_start) + %(s)s - extract(epoch FROM now()))::int AS wait",
                  {"k": key, "s": seconds, "n": n}).fetchone()
    if r["hits"] > limit:
        raise TooMany(max(1, r["wait"]))


_DUMMY = hash_password(secrets.token_hex(16))
