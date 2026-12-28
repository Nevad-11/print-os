"""Finding printers: every driver's own discovery plus an HTTP probe of the local network.

* SDCP (Elegoo / Chitu): UDP broadcast "M99999" on port 3000 — answered by the printers.
* Bambu Lab: SSDP NOTIFY messages the printers broadcast on UDP 2021.
* USB / serial: ports seen by the computer.
* Moonraker, OctoPrint, PrusaLink: no broadcast protocol is required by them, so the /24 network
  of this computer is probed on their usual ports with short timeouts (only when asked).
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

from . import drivers
from .adapters import web_address

log = logging.getLogger("printos.discovery")


def local_networks() -> list[ipaddress.IPv4Network]:
    """The /24 of each local IPv4 address (no packet is sent to the internet)."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))      # picks the outgoing interface; nothing is transmitted
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    nets = []
    for ip in ips:
        a = ipaddress.IPv4Address(ip)
        if a.is_private and not a.is_loopback and not a.is_link_local:
            nets.append(ipaddress.IPv4Network(f"{ip}/24", strict=False))
    return sorted(set(nets), key=str)


# (driver id, port, path, test on the response)
PROBES: list[tuple[str, int, str]] = [
    ("moonraker", 7125, "/server/info"),
    ("moonraker", 80, "/server/info"),
    ("prusalink", 80, "/api/version"),
    ("octoprint", 80, "/api/version"),
    ("octoprint", 5000, "/api/version"),
]


def identify(driver: str, r: httpx.Response) -> dict[str, Any] | None:
    """Recognises a printer service from one HTTP answer (works without credentials)."""
    try:
        body = r.json() if r.content else {}
    except ValueError:
        body = {}
    if driver == "moonraker" and r.status_code == 200 and isinstance(body.get("result"), dict) \
            and "klippy_state" in body["result"]:
        return {"name": None, "firmware": body["result"].get("moonraker_version")}
    if driver == "prusalink" and (r.status_code == 401 and "digest" in r.headers.get("www-authenticate", "").lower()
                                  or r.status_code == 200 and "prusalink" in str(body.get("text", "")).lower()):
        return {"name": body.get("hostname"), "firmware": body.get("server")}
    if driver == "octoprint" and "moonraker" in str(body.get("text", "")).lower():
        return None                     # Moonraker answers slicers as an OctoPrint would ("OctoPrint (Moonraker v0.3.1)"): one printer, not two
    if driver == "octoprint" and (r.status_code == 200 and "octoprint" in str(body.get("text", "")).lower()
                                  or r.status_code == 403 and "octoprint" in r.headers.get("server", "").lower() + r.text.lower()):
        return {"name": None, "firmware": body.get("server")}
    return None


def probe_host(ip: str, timeout: float = 0.6) -> list[dict[str, Any]]:
    out, seen = [], set()
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=timeout)) as c:
        open_ports: dict[int, bool] = {}
        for drv, port, path in PROBES:
            if (drv, ip) in seen:
                continue
            if open_ports.get(port) is False:
                continue
            try:
                r = c.get(f"http://{ip}:{port}{path}")
                open_ports[port] = True
            except httpx.HTTPError:
                open_ports[port] = False
                continue
            hit = identify(drv, r)
            if hit:
                seen.add((drv, ip))
                base = f"http://{ip}" + ("" if port == 80 else f":{port}")
                out.append({"driver": drv, "host": ip, "name": hit.get("name") or ip, "firmware": hit.get("firmware"),
                            "connection": {"type": drv, "base_url": base}})
    return out


def http_scan(nets: list[ipaddress.IPv4Network] | None = None, timeout: float = 0.6, workers: int = 64) -> list[dict[str, Any]]:
    hosts = [str(h) for n in (nets or local_networks()) for h in n.hosts()]
    found: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for fut in as_completed([pool.submit(probe_host, h, timeout) for h in hosts]):
            try:
                found += fut.result()
            except Exception:  # noqa: BLE001
                log.debug("probe failed", exc_info=True)
    return found


def discover_all(timeout: float = 3.0, scan_network: bool = False) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    jobs = {d.id: d.discover for d in drivers.all_drivers() if d.discover}
    with ThreadPoolExecutor(max_workers=len(jobs) + 1) as pool:
        futs = {pool.submit(fn, timeout): name for name, fn in jobs.items()}
        if scan_network:
            futs[pool.submit(http_scan)] = "http"
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                for r in fut.result():
                    r.setdefault("driver", name)
                    results.append(r)
            except Exception as e:  # noqa: BLE001
                errors[name] = str(e)
    # already registered printers are flagged so the interface does not offer them twice
    from ..modules import registry
    known = {web_address(p["connection"][k]) if k == "base_url" else p["connection"][k] for p in registry.printers.list(limit=500)
             for k in ("host", "base_url", "port_name", "serial") if (p.get("connection") or {}).get(k)}
    for r in results:
        c = r.get("connection") or {}
        r["known"] = any(c.get(k) in known for k in ("host", "base_url", "port_name", "serial") if c.get(k))
    return {"found": results, "errors": errors, "networks": [str(n) for n in local_networks()] if scan_network else []}
