"""Calls to an address chosen by a person. The service has a network around it (its database, its host's own
addresses) that nobody must reach through it: only public servers are called, over HTTPS.

The name is resolved here, every address it gives is checked, and the connection goes to the address that was
checked: a name that changes its mind in between gains nothing. Redirections are not followed. What the other
server answers is not shown, but for its status.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import threading
from typing import Any
from urllib.parse import urlsplit

from printos.core.i18n import tr

TIMEOUT, WHOLE = 10.0, 15.0               # seconds: for one step, for the whole call
_INTERNET = ipaddress.ip_network("2000::/3")
_TUNNELS = [ipaddress.ip_network(n) for n in ("2001::/32", "2002::/16")]      # an IPv4 address hidden in an IPv6 one
AGAIN = {408, 425, 429}


class Failed(Exception):
    def __init__(self, message: str, for_good: bool = False) -> None:
        super().__init__(message)
        self.for_good = for_good


def is_public(address: str) -> bool:
    a = ipaddress.ip_address(address)
    if a.version == 6:
        return a in _INTERNET and a.is_global and not any(a in n for n in _TUNNELS)
    return a.is_global and not a.is_multicast and not a.is_reserved


def split(url: str, private: bool = False) -> tuple[str, str, int, str]:
    """(scheme, host, port, path) of an acceptable address. `private`: development only, plain HTTP and local servers."""
    refused = ValueError(tr("URL de webhook invalide : attendu https://…, sans identifiant ni mot de passe."))
    if not isinstance(url, str) or len(url) > 2000 or any(ch <= " " or ch == "\x7f" for ch in url):
        raise refused
    try:
        u = urlsplit(url)
        port = u.port or (443 if u.scheme == "https" else 80)
        host = (u.hostname or "").encode("idna" if not (u.hostname or "").isascii() else "ascii").decode()
        path = (u.path or "/").encode("ascii").decode() + (f"?{u.query.encode('ascii').decode()}" if u.query else "")
    except (ValueError, UnicodeError):
        raise refused from None
    if u.scheme not in (("https", "http") if private else ("https",)) or not host or u.username is not None or u.password is not None:
        raise refused
    if not private:
        if port != 443 and port < 1024:
            raise ValueError(tr("Port de webhook refusé : 443, ou 1024 et plus."))
        try:
            literal = is_public(host)
        except ValueError:
            literal = True                    # a name: checked at each call
        if not literal:
            raise ValueError(_unreachable())
    return u.scheme, host, port, path


def shown(url: Any) -> str:
    """An address without what may be a secret in it."""
    u = urlsplit(str(url or ""))
    return f"{u.scheme}://{u.netloc.rsplit('@', 1)[-1]}/…"


def _unreachable() -> str:
    # the same words for a name that does not exist and for one that is not public
    return tr("Serveur introuvable ou non public : un webhook n'appelle que des serveurs joignables depuis Internet.")


def _addresses(host: str, port: int, private: bool) -> list[str]:
    try:
        found = list(dict.fromkeys(str(x[4][0]) for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        raise Failed(_unreachable()) from None
    if not found or not (private or all(is_public(a) for a in found)):
        raise Failed(_unreachable(), for_good=True)
    return found


class _Checked(http.client.HTTPConnection):
    """Connects to the addresses that were checked, the next one when the first is closed, and asks for proof that it is the server named in the URL."""

    def __init__(self, addresses: list[str], host: str, port: int, tls: bool) -> None:
        super().__init__(host, port, timeout=TIMEOUT)
        self.addresses, self.tls, self.too_long = addresses, tls, False
        if tls:
            self.default_port = 443

    def connect(self) -> None:
        for left in range(len(self.addresses) - 1, -1, -1):
            try:
                self.sock = socket.create_connection((self.addresses[-1 - left], self.port), self.timeout)
                break
            except OSError:
                if not left or self.too_long:
                    raise
        if self.tls:
            self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=self.host)

    def cut(self) -> None:
        self.too_long = True
        try:
            if self.sock:
                self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def post(url: str, data: dict[str, Any], delivery: str, private: bool = False) -> int:
    """Sends it once. The status of the answer, or Failed."""
    status = send(url, json.dumps(data, ensure_ascii=False).encode(), {"Content-Type": "application/json", "X-PrintOS-Delivery": delivery}, private)
    if not 200 <= status < 300:
        raise Failed(tr("Le serveur a répondu {0}.", status), for_good=status < 500 and status not in AGAIN)
    return status


def send(url: str, body: bytes, headers: dict[str, str], private: bool = False) -> int:
    """The status of the answer, whatever it is, or Failed when there was none."""
    try:
        scheme, host, port, path = split(url, private)
    except ValueError as e:
        raise Failed(str(e), for_good=True) from None
    c = _Checked(_addresses(host, port, private), host, port, scheme == "https")
    limit = threading.Timer(WHOLE, c.cut)            # a server that answers one byte at a time
    limit.daemon = True
    limit.start()
    try:
        c.request("POST", path, body, {"User-Agent": "PRINT-OS-Cloud"} | headers)
        status = c.getresponse().status
        if c.too_long:                        # a cut answer can look like a whole one
            raise TimeoutError
    except ssl.SSLCertVerificationError:
        raise Failed(tr("Certificat du serveur refusé.")) from None
    except (OSError, http.client.HTTPException):
        raise Failed(tr("Le serveur n'a pas répondu.")) from None
    finally:
        limit.cancel()
        c.close()
    return status
