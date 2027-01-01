"""Second factor: the six digits of an authenticator application (TOTP, RFC 6238), or a recovery code used once."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from typing import Any
from urllib.parse import quote

import psycopg

from printos.core import i18n

from . import security
from .context import Service, limit

PERIOD, DIGITS, CODES = 30, 6, 10
NAME = "totp"                    # of the secret, for vault.py


def totp(secret: bytes, step: int) -> str:
    h = hmac.new(secret, step.to_bytes(8, "big"), hashlib.sha1).digest()
    at = h[-1] & 15
    return str((int.from_bytes(h[at:at + 4], "big") & 0x7FFFFFFF) % 10 ** DIGITS).zfill(DIGITS)


def state(c: psycopg.Connection[Any], user_id: str) -> dict[str, Any]:
    r = c.execute("SELECT f.confirmed_at IS NOT NULL AS on, (SELECT count(*) FROM cloud.recovery_codes r WHERE r.user_id = f.user_id) AS codes "
                  "FROM cloud.user_factors f WHERE f.user_id = %s", (user_id,)).fetchone()
    return {"on": True, "codes": r["codes"]} if r and r["on"] else {"on": False, "codes": 0}


def start(s: Service, c: psycopg.Connection[Any], user_id: str, email: str) -> dict[str, str] | None:
    """A new secret, worth nothing until a code proves that the application has it. None: already on."""
    assert s.vault
    secret = secrets.token_bytes(20)
    text = base64.b32encode(secret).decode()
    r = c.execute("INSERT INTO cloud.user_factors(user_id, secret) VALUES (%s, %s) ON CONFLICT (user_id) DO UPDATE "
                  "SET secret = excluded.secret, last_step = 0, created_at = now() WHERE cloud.user_factors.confirmed_at IS NULL RETURNING user_id",
                  (user_id, s.vault.seal(user_id, NAME, text))).fetchone()
    # PRINT%20OS:address — the issuer is repeated, as authenticator applications ask
    return {"secret": text, "uri": f"otpauth://totp/{quote(i18n.brand)}:{quote(email)}?secret={text}&issuer={quote(i18n.brand)}"} if r else None


def _digits(s: Service, user_id: str, code: str, confirmed: bool) -> bool:
    with s.db.tx() as c:
        r = c.execute("SELECT secret, last_step FROM cloud.user_factors WHERE user_id = %s AND (confirmed_at IS NOT NULL) = %s", (user_id, confirmed)).fetchone()
    text = s.vault.open(user_id, NAME, bytes(r["secret"])) if r and s.vault else None
    if not r or text is None:
        return False
    secret, now = base64.b32decode(text), int(time.time()) // PERIOD
    # the clocks may differ by half a minute; a code already used, or an older one, is refused
    step = next((n for n in (now, now - 1, now + 1) if n > r["last_step"] and hmac.compare_digest(totp(secret, n), code)), None)
    if step is None:
        return False
    with s.db.tx() as c:
        return c.execute("UPDATE cloud.user_factors SET last_step = %s, confirmed_at = coalesce(confirmed_at, now()) "
                         "WHERE user_id = %s AND last_step < %s", (step, user_id, step)).rowcount == 1


def check(s: Service, user_id: str, typed: str, confirmed: bool = True) -> bool:
    """Uses the code up. `confirmed=False`: the first one, which turns the second factor on."""
    code = re.sub(r"[\s-]", "", typed)
    if re.fullmatch(rf"[0-9]{{{DIGITS}}}", code):
        limit(s, f"factor:{user_id}", 5, 900)               # a million possibilities, three of which are right
        limit(s, f"factor-day:{user_id}", 50, 86400)
        return _digits(s, user_id, code, confirmed)
    if not confirmed:
        return False
    limit(s, f"recovery:{user_id}", 10, 3600)
    with s.db.tx() as c:
        return c.execute("DELETE FROM cloud.recovery_codes WHERE user_id = %s AND code_hash = %s",
                         (user_id, security.digest(security.clean_code(typed)))).rowcount == 1


def new_codes(c: psycopg.Connection[Any], user_id: str) -> list[str]:
    codes = [security.new_code(4, 4) for _ in range(CODES)]
    c.execute("DELETE FROM cloud.recovery_codes WHERE user_id = %s", (user_id,))
    for x in codes:
        c.execute("INSERT INTO cloud.recovery_codes(user_id, code_hash) VALUES (%s, %s)", (user_id, security.digest(security.clean_code(x))))
    return codes


def off(c: psycopg.Connection[Any], user_id: str) -> None:
    c.execute("DELETE FROM cloud.user_factors WHERE user_id = %s", (user_id,))
    c.execute("DELETE FROM cloud.recovery_codes WHERE user_id = %s", (user_id,))
