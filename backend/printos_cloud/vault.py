"""The few secrets the service must be able to read: keys of AI providers given by a workspace, and what the codes of a
person's second factor are computed from.

Encrypted with a key that is in the environment, never in the database or its backups: a copy of one without the other
opens nothing. Each value is tied to its workspace or person and its name, so it is worth nothing in another row. Once saved, a
key is never shown again, not even to those who may change it. Printer credentials are not accepted: they stay on the
Bridge, in the workshop.
"""
from __future__ import annotations

import base64
import binascii
import logging
import os

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from printos.core import tenancy
from printos.core.db import connect, transaction

log = logging.getLogger("printos.cloud.vault")
_V1 = b"\x01"


def read_keys(text: str) -> list[bytes]:
    """PRINTOS_CLOUD_SECRET_KEY: the key in use, then older ones still needed to read, separated by commas."""
    keys = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        try:
            key = base64.b64decode(part, validate=True)
        except (binascii.Error, ValueError):
            key = b""
        if len(key) != 32:
            raise ValueError("expected 32 random bytes in base64 (openssl rand -base64 32)")
        keys.append(key)
    return keys


class Vault:
    def __init__(self, keys: list[bytes]) -> None:
        self._keys = [AESGCM(k) for k in keys]

    def seal(self, owner: str, name: str, value: str) -> bytes:
        nonce = os.urandom(12)
        return _V1 + nonce + self._keys[0].encrypt(nonce, value.encode(), f"{owner}/{name}".encode())

    def open(self, owner: str, name: str, sealed: bytes) -> str | None:
        if sealed[:1] == _V1:
            for k in self._keys:
                try:
                    return k.decrypt(sealed[1:13], sealed[13:], f"{owner}/{name}".encode()).decode()
                except InvalidTag:
                    continue
        log.error("the secret %s of %s cannot be read: PRINTOS_CLOUD_SECRET_KEY changed?", name, owner)
        return None

    # -------------------------------------------------------------- for core/secrets.py, inside a workspace
    @staticmethod
    def holds(name: str) -> bool:
        return name.startswith("ai:")

    def set(self, name: str, value: str) -> None:
        t = tenancy.current()
        assert t
        with transaction() as c:
            c.raw.execute("INSERT INTO cloud.workspace_secrets(name, value) VALUES (%s, %s) ON CONFLICT (workspace_id, name) "  # type: ignore[attr-defined]
                          "DO UPDATE SET value = excluded.value, updated_at = now()", (name, self.seal(t.id, name, value)))

    def get(self, name: str) -> str | None:
        t = tenancy.current()
        assert t
        with connect() as c:
            r = c.raw.execute("SELECT value FROM cloud.workspace_secrets WHERE name = %s", (name,)).fetchone()  # type: ignore[attr-defined]
        return self.open(t.id, name, bytes(r["value"])) if r else None

    def delete(self, name: str) -> None:
        with transaction() as c:
            c.raw.execute("DELETE FROM cloud.workspace_secrets WHERE name = %s", (name,))  # type: ignore[attr-defined]


def rekey(owner_url: str, vault: Vault) -> tuple[int, int]:
    """Everything encrypted again with the first key: the others can then be forgotten. (done, unreadable)"""
    done = lost = 0
    with psycopg.connect(owner_url) as c:
        for table, column, owner_id, name in (("workspace_secrets", "value", "workspace_id", "name"), ("user_factors", "secret", "user_id", "'totp'")):
            for owner, what, value in c.execute(f"SELECT {owner_id}::text, {name}, {column} FROM cloud.{table} FOR UPDATE").fetchall():  # type: ignore[arg-type]
                plain = vault.open(owner, what, bytes(value))
                if plain is None:
                    lost += 1
                    continue
                c.execute(f"UPDATE cloud.{table} SET {column} = %s WHERE {owner_id} = %s AND {name} = %s", (vault.seal(owner, what, plain), owner, what))  # type: ignore[arg-type]
                done += 1
    return done, lost
