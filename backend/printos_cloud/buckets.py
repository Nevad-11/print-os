"""Contents kept in an S3-compatible bucket instead of a folder of the server (PRINTOS_CLOUD_S3_…).

Same methods as the engine's `Folders`, the name of an object being the key. Only what every such store offers is used
(PUT, GET, HEAD, DELETE, copy, list), by its address (`https://host/bucket`, no name of bucket in the host), signed with
AWS Signature Version 4. An object is written whole or not at all, as a file is. What a program must read as a file is
copied to the folder of the uploads for as long as it is needed.

The service is always between the bucket and the people: no address of an object leaves it, so who may read what is
decided in one place, and the bucket stays closed to the public.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import mimetypes
import os
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterator
from urllib.parse import quote, unquote, urlsplit

import httpx
from fastapi import HTTPException
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.responses import Response, StreamingResponse

from printos.core.i18n import tr

log = logging.getLogger("printos.cloud.files")
EMPTY = hashlib.sha256(b"").hexdigest()
PIECE = 1 << 18
ATTEMPTS = 3
_BUSY = (429, 500, 502, 503, 504)


class StorageDown(OSError):
    """The bucket does not answer, or refuses."""


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


class Bucket:
    def __init__(self, url: str, region: str, key_id: str, secret: str, incoming: Path) -> None:
        u = urlsplit(url)
        self.host, self.root = u.netloc, "/" + quote(u.path.strip("/"), safe="/-_.~")
        self.region, self.key_id, self._secret, self._incoming = region, key_id, secret, incoming
        self.http = httpx.Client(base_url=f"{u.scheme}://{u.netloc}", timeout=httpx.Timeout(60.0, connect=5.0), follow_redirects=False,
                                 limits=httpx.Limits(max_connections=64, max_keepalive_connections=16, keepalive_expiry=4))

    # -------------------------------------------------------------- requests
    def _signed(self, method: str, path: str, query: str, sha256: str, headers: dict[str, str]) -> dict[str, str]:
        now = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        given = {"host": self.host, "x-amz-content-sha256": sha256, "x-amz-date": now} | {k.lower(): v for k, v in headers.items() if k.lower().startswith("x-amz-")}
        names = ";".join(sorted(given))
        request = "\n".join((method, path, query, "".join(f"{k}:{given[k].strip()}\n" for k in sorted(given)), names, sha256))
        scope = f"{now[:8]}/{self.region}/s3/aws4_request"
        key = b"AWS4" + self._secret.encode()
        for part in scope.split("/"):
            key = _hmac(key, part)
        text = "\n".join(("AWS4-HMAC-SHA256", now, scope, hashlib.sha256(request.encode()).hexdigest()))
        signature = _hmac(key, text).hex()
        return headers | {k: v for k, v in given.items() if k != "host"} | {
            "Authorization": f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, SignedHeaders={names}, Signature={signature}", "Accept-Encoding": "identity"}

    def _path(self, key: str) -> str:
        parts = PurePosixPath(key).parts
        if not parts or key != "/".join(parts) or any(x in ("..", ".", "/") for x in parts):
            raise FileNotFoundError(key)
        return f"{self.root}/{quote(key, safe='/-_.~')}"

    def _ask(self, method: str, path: str, query: dict[str, str] | None = None, headers: dict[str, str] | None = None, data: Path | bytes = b"",
             sha256: str = EMPTY, expect: tuple[int, ...] = (200,)) -> httpx.Response:
        """The answer, whose body is still to be read or closed by the caller. Everything asked here can be asked again."""
        q = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted((query or {}).items()))
        for attempt in range(1, ATTEMPTS + 1):
            signed = self._signed(method, path, q, sha256, headers or {})
            body: Any = open(data, "rb") if isinstance(data, Path) else data
            if method in ("PUT", "POST"):
                signed["Content-Length"] = str(data.stat().st_size if isinstance(data, Path) else len(data))
            why: str
            try:
                r = self.http.send(self.http.build_request(method, path + ("?" + q if q else ""), headers=signed, content=body), stream=True)
                if r.status_code in expect:
                    return r
                r.read()
                why = f"{r.status_code} {_code(r)}"
                again = r.status_code in _BUSY
                r.close()
            except httpx.HTTPError as e:
                why, again = type(e).__name__, True
            finally:
                if isinstance(data, Path):
                    body.close()
            if not again or attempt == ATTEMPTS:
                break
            time.sleep(0.2 * 4 ** (attempt - 1))
        log.error("bucket: %s: %s", method, why)
        raise StorageDown(tr("Les fichiers sont momentanément indisponibles. Réessayez dans un instant."))

    def check(self) -> None:
        """At the start: a key without the right to list makes a missing object look forbidden, and nothing would work."""
        self.incoming()
        self.exists("printos-check/nothing-here")

    # -------------------------------------------------------------- what storage.py uses
    def incoming(self) -> Path:
        self._incoming.mkdir(parents=True, exist_ok=True)
        return self._incoming

    def exists(self, key: str) -> bool:
        r = self._ask("HEAD", self._path(key), expect=(200, 404))
        r.close()
        return r.status_code == 200

    def put(self, key: str, data: Path | bytes, same: bool = False, sha256: str | None = None) -> None:
        if same and self.exists(key):
            if isinstance(data, Path):
                data.unlink(missing_ok=True)
            return
        if isinstance(data, Path):
            with data.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
        else:
            digest = hashlib.sha256(data).hexdigest()
        try:
            self._ask("PUT", self._path(key), data=data, sha256=digest).close()
        finally:
            if isinstance(data, Path):                # as a folder does, which moves it
                data.unlink(missing_ok=True)

    def copy(self, source: str, key: str) -> None:
        r = self._ask("PUT", self._path(key), headers={"x-amz-copy-source": self._path(source)}, expect=(200, 404))
        body = r.read()
        r.close()
        if r.status_code == 404:
            raise FileNotFoundError(source)
        if b"<Error" in body:                         # a failure after the answer began, which S3 announces that way
            log.error("bucket: copy: %s", _code(r))
            raise StorageDown(tr("Les fichiers sont momentanément indisponibles. Réessayez dans un instant."))

    def delete(self, key: str) -> None:
        self._ask("DELETE", self._path(key), expect=(200, 204, 404)).close()

    def forget(self, folder: str) -> None:
        """A folder of a disk goes in one stroke. Here each object is deleted from the list the database made of them."""

    def _get(self, key: str, headers: dict[str, str] | None = None) -> httpx.Response:
        r = self._ask("GET", self._path(key), headers=headers, expect=(200, 206, 404, 416))
        if r.status_code == 404:
            r.close()
            raise FileNotFoundError(key)
        return r

    def _fetch(self, key: str, out: BinaryIO) -> None:
        r = self._get(key)
        try:
            for piece in r.iter_raw(1 << 20):
                out.write(piece)
        except httpx.HTTPError as e:
            log.error("bucket: GET: %s", type(e).__name__)
            raise StorageDown(tr("Les fichiers sont momentanément indisponibles. Réessayez dans un instant.")) from None
        finally:
            r.close()

    def open(self, key: str) -> BinaryIO:
        f: Any = tempfile.TemporaryFile(dir=self.incoming())
        try:
            self._fetch(key, f)
            f.seek(0)
            return f
        except BaseException:
            f.close()
            raise

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        fd, name = tempfile.mkstemp(prefix=".upload-", suffix=PurePosixPath(key).suffix, dir=self.incoming())
        try:
            with os.fdopen(fd, "wb") as f:
                self._fetch(key, f)
            yield Path(name)
        finally:
            Path(name).unlink(missing_ok=True)

    def all(self, prefix: str = "") -> Iterator[dict[str, Any]]:
        """Every object whose key begins with this: key, size."""
        _, _, below = self.root.strip("/").partition("/")                   # the bucket, then a folder in it, if any
        start = f"{below}/" if below else ""
        more: dict[str, str] = {}
        while True:
            r = self._ask("GET", "/" + self.root.strip("/").split("/")[0], {"list-type": "2", "prefix": unquote(start) + prefix} | more)
            page = ET.fromstring(r.read())
            r.close()
            ns = page.tag.rpartition("}")[0] + "}" if page.tag.startswith("{") else ""
            for x in page.iter(f"{ns}Contents"):
                yield {"key": (x.findtext(f"{ns}Key") or "").removeprefix(unquote(start)), "size": int(x.findtext(f"{ns}Size") or 0)}
            following = page.findtext(f"{ns}NextContinuationToken")
            if page.findtext(f"{ns}IsTruncated") != "true" or not following:
                return
            more = {"continuation-token": following}

    def response(self, key: str, media_type: str | None = None, headers: dict[str, str] | None = None) -> Response:
        return _Object(self, key, media_type, headers)


def _code(r: httpx.Response) -> str:
    """The name of the error (AccessDenied…), without what else the answer holds."""
    try:
        return next((x.text or "" for x in ET.fromstring(r.content).iter() if x.tag.rpartition("}")[2] == "Code"), "")
    except ET.ParseError:
        return ""


class _Object(Response):
    """An object given as FileResponse gives a file: a part of it when the browser asks (films, large models)."""

    def __init__(self, bucket: Bucket, key: str, media_type: str | None, headers: dict[str, str] | None) -> None:
        super().__init__(headers=headers, media_type=media_type or mimetypes.guess_type(key)[0] or "text/plain")
        self.bucket, self.key = bucket, key

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        asked = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        part = asked.get("range", "")
        given = {"Range": part} if part.startswith("bytes=") and "," not in part else {}
        try:
            r = await run_in_threadpool(self.bucket._get, self.key, given)
            if r.status_code == 206 and asked.get("if-range") not in (None, r.headers.get("etag"), r.headers.get("last-modified")):
                r.close()                                              # another content since: the whole of it
                r = await run_in_threadpool(self.bucket._get, self.key)
        except FileNotFoundError:
            raise HTTPException(404, tr("Fichier introuvable")) from None
        headers = {k: v for k, v in self.headers.items() if k != "content-length"} | {"accept-ranges": "bytes"} \
            | {k: r.headers[k] for k in ("content-length", "content-range", "etag", "last-modified") if k in r.headers}
        try:
            if r.status_code == 416 or scope["method"] == "HEAD":
                if r.status_code == 416:
                    headers["content-length"] = "0"
                await Response(status_code=r.status_code, headers=headers)(scope, receive, send)
            else:
                await StreamingResponse(iterate_in_threadpool(r.iter_raw(PIECE)), r.status_code, headers)(scope, receive, send)
        finally:
            r.close()
