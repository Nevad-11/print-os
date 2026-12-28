"""A push service of a browser's maker, and a browser: gives addresses, receives messages, opens them as RFC 8291 says."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def opened(body: bytes, private: ec.EllipticCurvePrivateKey, auth: bytes) -> bytes:
    """The reading side, with the library's own HKDF: nothing shared with what writes."""
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    salt, size, n = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    theirs, text = body[21:21 + n], body[21 + n:]
    assert n == 65 and len(text) <= size == 4096
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    secret = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\0" + public + theirs).derive(shared)
    key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(secret)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(secret)
    plain = AESGCM(key).decrypt(nonce, text, None)
    assert plain[-1:] == b"\2"
    return plain[:-1]


def signer(authorization: str) -> tuple[str, dict]:
    """The public key and what it signed, once the signature is checked."""
    from printos_cloud.webpush import unb64
    kind, _, rest = authorization.partition(" ")
    given = dict(x.strip().split("=", 1) for x in rest.split(","))
    head, claims, signature = given["t"].split(".")
    assert kind == "vapid" and json.loads(unb64(head)) == {"typ": "JWT", "alg": "ES256"} and len(unb64(signature)) == 64
    raw = unb64(signature)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(given["k"])).verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    return given["k"], json.loads(unb64(claims))


class FakePush:
    def __init__(self) -> None:
        self.got: list[tuple[str, dict, bytes]] = []
        self.answers: dict[str, list[int]] = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.got.append((self.path, dict(self.headers), body))
                left = fake.answers.get(self.path) or [201]
                self.send_response(left.pop(0) if len(left) > 1 else left[0])
                self.send_header("Content-Length", "0")
                self.end_headers()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def stop(self) -> None:
        self.http.shutdown()
        self.http.server_close()


class Browser:
    def __init__(self, fake: FakePush, name: str) -> None:
        from printos_cloud.webpush import b64
        self.fake, self.path = fake, f"/send/{name}"
        self.private, self.auth = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        public = self.private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.subscription = {"endpoint": fake.url + self.path, "keys": {"p256dh": b64(public), "auth": b64(self.auth)}}

    def told(self) -> list[dict]:
        """What it showed so far."""
        return [json.loads(opened(body, self.private, self.auth)) for path, _, body in list(self.fake.got) if path == self.path]
