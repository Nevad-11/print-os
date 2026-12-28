"""The two standards of the notifications pushed to a browser: encrypted for it alone (RFC 8291), signed by the service
that it said yes to (RFC 8292). The key is PRINTOS_CLOUD_PUSH_KEY; `python -m printos_cloud push-key` makes one."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_key() -> str:
    return b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def read_key(text: str) -> ec.EllipticCurvePrivateKey:
    try:
        raw = unb64(text.strip())
        if len(raw) != 32:
            raise ValueError
        return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    except (ValueError, binascii.Error):
        raise ValueError("expected the 43 characters given by: python -m printos_cloud push-key") from None


def point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def check_browser_key(key: bytes, auth: bytes) -> None:
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)
    if len(key) != 65 or len(auth) != 16:
        raise ValueError("not the keys of a browser")


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def sealed(message: bytes, theirs: bytes, auth: bytes, mine: ec.EllipticCurvePrivateKey | None = None, salt: bytes | None = None) -> bytes:
    """RFC 8291: only the browser that holds the other half of `theirs` reads it. One key pair per message."""
    mine, salt = mine or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    shared = mine.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    here = point(mine.public_key())
    secret = _hmac(_hmac(auth, shared), b"WebPush: info\0" + theirs + here + b"\1")
    prk = _hmac(salt, secret)
    key, nonce = _hmac(prk, b"Content-Encoding: aes128gcm\0\1")[:16], _hmac(prk, b"Content-Encoding: nonce\0\1")[:12]
    return salt + (4096).to_bytes(4, "big") + bytes([len(here)]) + here + AESGCM(key).encrypt(nonce, message + b"\2", None)


def vapid(key: ec.EllipticCurvePrivateKey, endpoint: str, who: str, now: float) -> str:
    """RFC 8292: this message comes from the service the person said yes to. Valid for that push service, for a while."""
    u = urlsplit(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(now) + 6 * 3600, "sub": who}
    text = ".".join(b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(key.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={text}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={b64(point(key.public_key()))}"
