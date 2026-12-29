"""How the libraries of the AI providers reach a server whose address a person chose: with the guard of webhooks.py.

Every request goes to an address that was checked, never through a redirection, and ends after a while whatever the
other side does: it may answer one byte at a time, or for ever.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Iterator

import httpx2

from printos.core.i18n import tr

from . import webhooks

MOST = 32 << 20                  # an answer is text


def check(url: str, private: bool = False) -> str:
    """An acceptable address for an AI server, or ValueError. The name itself is checked at each call."""
    try:
        webhooks.split(url, private)
    except ValueError:
        raise ValueError(tr("Adresse du serveur refusée : attendu https://…, joignable depuis Internet, sans identifiant ni mot de passe.")) from None
    return url


class _Body(httpx2.SyncByteStream):
    def __init__(self, stream: Any, end: Any) -> None:
        self.stream, self.end = stream, end

    def __iter__(self) -> Iterator[bytes]:
        size = 0
        for part in self.stream:
            size += len(part)
            if size > MOST:
                raise httpx2.ReadError("answer too long")
            yield part

    def close(self) -> None:
        self.end()
        self.stream.close()


class Guarded(httpx2.HTTPTransport):
    def __init__(self, whole: float, private: bool = False) -> None:
        super().__init__(trust_env=False, limits=httpx2.Limits(max_keepalive_connections=0))
        self.whole, self.private = whole, private

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        try:
            _, host, port, _ = webhooks.split(str(url), self.private)
            addresses = webhooks._addresses(host, port, self.private)
        except (ValueError, webhooks.Failed) as e:
            raise httpx2.ConnectError(str(e), request=request) from None
        streams: list[Any] = []
        over = threading.Event()

        def trace(event: str, info: dict[str, Any]) -> None:
            if event.endswith(("connect_tcp.complete", "start_tls.complete")):
                streams.append(info["return_value"])

        def cut() -> None:
            over.set()
            for s in streams[-1:]:
                try:
                    s.get_extra_info("socket").shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        limit = threading.Timer(self.whole, cut)
        limit.daemon = True
        limit.start()
        # the connection goes to the address; the certificate and the Host header are those of the name
        for left in range(len(addresses) - 1, -1, -1):
            sent = httpx2.Request(request.method, url.copy_with(host=addresses[-1 - left]), headers=request.headers, stream=request.stream,
                                  extensions={**request.extensions, "sni_hostname": host, "trace": trace})
            try:
                r = super().handle_request(sent)
                break
            except (httpx2.ConnectError, httpx2.ConnectTimeout):       # nothing was sent: the next address of the name
                if not left or over.is_set():
                    limit.cancel()
                    raise
            except BaseException:
                limit.cancel()
                raise
        return httpx2.Response(r.status_code, headers=r.headers, stream=_Body(r.stream, limit.cancel), extensions=r.extensions)


def client(whole: float, private: bool = False) -> httpx2.Client:
    return httpx2.Client(transport=Guarded(whole, private), timeout=httpx2.Timeout(whole, connect=10.0), trust_env=False, follow_redirects=False)
