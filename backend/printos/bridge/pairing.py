"""Association of this Bridge with a workspace, and proof of identity."""
from __future__ import annotations

import base64
import functools
import ipaddress
import platform
import ssl
from typing import Any
from urllib.parse import urlsplit

import certifi
import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..core.config import APP_VERSION
from ..core.db import audit
from ..core.i18n import get_lang, tr
from ..core.secrets import secrets_store
from . import protocol
from .store import KEY_SECRET, BridgeStore


class PairingError(ValueError):
    pass


@functools.cache
def tls() -> ssl.SSLContext:
    """The authorities this computer trusts (a company's own included) and the usual public ones."""
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def cloud_origin(url: str) -> str:
    """Address of the cloud, https only (plain http is accepted for a service on this very computer)."""
    invalid = PairingError(tr("Adresse du cloud invalide : une adresse https:// est attendue."))
    url = url.strip()
    try:
        u = urlsplit(url if "://" in url else f"https://{url}")
        host = u.hostname or ""
        u.port      # raises when it is not a number
    except ValueError as e:
        raise invalid from e
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if not host or u.username or u.query or u.path not in ("", "/") or not (u.scheme == "https" or u.scheme == "http" and local):
        raise invalid
    return f"{u.scheme}://{u.netloc}"


def system() -> str:
    return f"{platform.system()} {platform.machine()}"[:80]


def _call(origin: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        r = httpx.post(origin + path, json=body, headers={"X-PrintOS-Request": "bridge", "X-PrintOS-Lang": get_lang()},
                       timeout=20, verify=tls())
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise PairingError(tr("Cloud injoignable : {0}", e)) from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code != 200:
        d = data.get("detail") if isinstance(data, dict) else None
        raise PairingError(d if isinstance(d, str) else tr("Le cloud a répondu {0}", r.status_code))
    if not isinstance(data, dict) or not isinstance(data.get("workspace"), str) or not isinstance(data.get("organization"), str):
        raise PairingError(tr("Cette adresse n'est pas celle d'un service PRINT OS Cloud."))
    return data


def check_code(origin: str, code: str) -> dict[str, Any]:
    """Which workspace the code belongs to, before anything is accepted: {"workspace", "organization"}."""
    return _call(origin, protocol.PAIR_PATH + "/check", {"code": code})


def pair(store: BridgeStore, origin: str, code: str, name: str) -> dict[str, Any]:
    """Uses the code. The key pair is made here; only its public half leaves."""
    if store.link:
        raise PairingError(tr("Ce Bridge est déjà associé : dissociez-le d'abord."))
    key = Ed25519PrivateKey.generate()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    r = _call(origin, protocol.PAIR_PATH, {"code": code, "public_key": public, "name": name,
                                           "app_version": APP_VERSION, "platform": system()})
    secrets_store.set(KEY_SECRET, base64.b64encode(key.private_bytes_raw()).decode())
    store.associate({"cloud": origin, "device_id": r["device_id"], "workspace": r["workspace"],
                     "organization": r["organization"], "name": name})
    audit("user", "bridge.pair", {"cloud": origin, "device_id": r["device_id"], "workspace": r["workspace"]})
    return {**r, "fingerprint": protocol.fingerprint(public)}


def unpair(store: BridgeStore) -> None:
    link = store.link
    secrets_store.delete(KEY_SECRET)
    store.forget()
    if link:
        audit("user", "bridge.unpair", {"cloud": link["cloud"], "device_id": link["device_id"]})


def private_key() -> Ed25519PrivateKey:
    v = secrets_store.get(KEY_SECRET)
    if not v:
        secrets_store.look_again()                 # started with the computer, before the session's keyring: asked again at the next try
        raise PairingError(tr("Clé du Bridge introuvable : associez-le de nouveau."))
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(v))


def sign(text: bytes) -> str:
    return base64.b64encode(private_key().sign(text)).decode()


def own_fingerprint() -> str:
    return protocol.fingerprint(base64.b64encode(private_key().public_key().public_bytes_raw()).decode())
