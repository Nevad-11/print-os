"""Files between the workshop and the cloud: fetched with resumption, brought up in pieces.

Always over HTTPS, asked by the Bridge, to the cloud of its association and never to an address found in a command.
What each request may do is signed with the Bridge's key (protocol.signed_…).
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from ..core.i18n import get_lang, tr
from . import protocol as p
from .pairing import sign, tls


def digest(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def said(r: httpx.Response) -> str:
    """Why the cloud refused."""
    try:
        d = r.json().get("detail")
    except (ValueError, AttributeError):
        d = None
    return d if isinstance(d, str) else tr("Le cloud a répondu {0}", r.status_code)


def headers(link: dict[str, Any], signed: bytes) -> dict[str, str]:
    return {"X-PrintOS-Request": "bridge", "X-PrintOS-Lang": get_lang(), "X-Bridge": link["device_id"], "X-Bridge-Signature": sign(signed)}


def ask(link: dict[str, Any], method: str, path: str, signed: Callable[[str], bytes], data: bytes = b"", timeout: float = 60) -> httpx.Response:
    """One request. `signed`: what is signed, given the SHA-256 of what is sent. A 200 always holds a JSON object."""
    sha256 = hashlib.sha256(data).hexdigest() if data else ""
    r = httpx.request(method, link["cloud"] + path, content=data, timeout=timeout, verify=tls(), headers=headers(link, signed(sha256)) | {"X-Content-SHA256": sha256})
    if r.status_code == 200 and not isinstance(r.json(), dict):
        raise ValueError("unexpected answer")
    return r


def fetch(url: str, headers: dict[str, str], part: Path, size: int, told: Callable[[float], None], go_on: Callable[[], None]) -> None:
    """Goes on where an earlier attempt stopped. `go_on` raises when the file is not wanted any more.

    httpx.HTTPError: to be tried again. ValueError: refused. The content is still to be checked by the caller."""
    have, at = part.stat().st_size if part.is_file() else 0, 0.0
    headers = headers | {"Accept-Encoding": "identity"} | ({"Range": f"bytes={have}-"} if have else {})
    with httpx.stream("GET", url, headers=headers, timeout=20, verify=tls()) as r:
        if r.status_code >= 500 or r.status_code == 429:
            raise httpx.HTTPStatusError(str(r.status_code), request=r.request, response=r)
        if r.status_code not in (200, 206):
            r.read()
            raise Refusal(r)
        if r.status_code == 206 and not r.headers.get("content-range", "").startswith(f"bytes {have}-"):
            raise ValueError(tr("Le cloud a répondu {0}", r.status_code))
        with open(part, "ab" if r.status_code == 206 else "wb") as f:
            have = have if r.status_code == 206 else 0
            for chunk in r.iter_raw(1 << 18):
                have += len(chunk)
                f.write(chunk)
                if have > size:
                    return                     # not what was announced: the check that follows refuses it
                go_on()
                if time.monotonic() - at > 0.3:
                    at = time.monotonic()
                    told(have / size)


class Refusal(ValueError):
    """The cloud said no."""

    def __init__(self, r: httpx.Response) -> None:
        super().__init__(said(r))
        self.status = r.status_code


def bring(path: Path, have: int, put: Callable[[int, bytes], httpx.Response], told: Callable[[float], None], go_on: Callable[[], bool]) -> int:
    """Brings up what is missing after the first `have` bytes; each answer says how much is there ("received").
    Returns 200 when all is there, the code of a refusal, 0 when it was interrupted here."""
    size = path.stat().st_size
    for _ in range(2 * size // p.FILM_PART + 10):
        if have >= size:
            return 200
        told(have / size)
        if not go_on():
            return 0
        with open(path, "rb") as f:                           # not kept open: Windows would refuse its deletion
            f.seek(have)
            piece = f.read(p.FILM_PART)
        r = put(have, piece)
        if r.status_code != 200:
            return r.status_code
        have = int(r.json()["received"])
    return 0 if have < size else 200
