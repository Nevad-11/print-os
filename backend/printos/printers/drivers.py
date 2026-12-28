"""Printer drivers: one registry for every protocol PRINT OS can talk to.

A driver bundles what the rest of the app needs to know about a protocol:
  * the connection fields to ask the user (the form is built from them),
  * the adapter class (status in the common format, commands) and, if the protocol
    allows it, the file operations class (list / upload / start / delete),
  * an optional network discovery function,
  * the brands and machines it covers and how far it has been verified.

Common status format returned by every adapter (see BaseAdapter):
  online, state (idle | printing | paused | finished | error | offline | busy | unknown),
  state_label, progress (0..1), layer_current, layer_total, elapsed_s, remaining_s,
  filename, task_id, temperatures {extruder, extruder_target, heater_bed, …}, error, camera,
  commands (pause / resume / stop / camera_on / camera_off, only those the machine accepts now),
  detected {firmware, protocol_version, model, features: […]} once known.

Third-party drivers: drop a Python file in <data folder>/plugins/ that defines
``DRIVER = Driver(...)`` (or ``DRIVERS = [...]``). Plugins run with the same rights as
PRINT OS: only install files you trust. See docs/drivers.md.
"""
from __future__ import annotations

import importlib.util
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.i18n import N_, tr
from .adapters import BaseAdapter, web_address

log = logging.getLogger("printos.drivers")

# How far a driver has been checked. Shown to the user next to the driver.
SUPPORT = {
    "verified": N_("Vérifié sur une machine réelle"),
    "spec": N_("Selon la documentation officielle, testé contre un simulateur"),
    "community": N_("Selon une documentation communautaire, testé contre un simulateur"),
    "plugin": N_("Pilote externe (non vérifié par PRINT OS)"),
}


@dataclass
class ConnField:
    key: str
    label: str                       # French text, translated when sent to the interface
    type: str = "text"               # text | number | password | serial_port | select
    required: bool = False
    default: Any = None
    placeholder: str | None = None
    hint: str | None = None
    secret: bool = False             # stored in the system credential store, never in the database
    options: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Driver:
    id: str
    name: str
    adapter: type[BaseAdapter]
    files: type | None = None
    fields: list[ConnField] = field(default_factory=list)
    vendors: list[str] = field(default_factory=list)
    machines: str = ""               # French text: machines known to use this protocol
    kinds: tuple[str, ...] = ("resin", "fdm")
    transport: str = "lan"           # lan | usb
    support: str = "spec"
    notes: str = ""                  # French text
    docs_url: str | None = None
    discover: Callable[[float], list[dict[str, Any]]] | None = None
    layers: bool = False             # the machine tells which layer it prints
    http_probe: bool = False         # found by the HTTP probe of the local network (discovery.py)
    version_check: Callable[[dict[str, Any]], str | None] | None = None   # warning for an untested version
    source: str = "builtin"

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": tr(self.name), "vendors": self.vendors, "machines": tr(self.machines) if self.machines else "",
            "kinds": list(self.kinds), "transport": self.transport, "support": self.support,
            "support_label": tr(SUPPORT.get(self.support, self.support)), "notes": tr(self.notes) if self.notes else "",
            "docs_url": self.docs_url, "discovery": self.discover is not None or self.http_probe, "http_probe": self.http_probe,
            "files": self.files is not None,
            "source": self.source,
            "fields": [{"key": f.key, "label": tr(f.label), "type": f.type, "required": f.required, "default": f.default,
                        "placeholder": f.placeholder, "hint": tr(f.hint) if f.hint else None, "secret": f.secret,
                        "options": [[v, tr(lbl)] for v, lbl in f.options]} for f in self.fields],
        }


_DRIVERS: dict[str, Driver] = {}
_PLUGIN_ERRORS: list[dict[str, str]] = []


def register(d: Driver) -> Driver:
    if not d.id or not d.id.replace("_", "").replace("-", "").isalnum():
        raise ValueError(f"invalid driver id: {d.id!r}")
    if d.id in _DRIVERS and _DRIVERS[d.id].source == "builtin" and d.source != "builtin":
        raise ValueError(f"driver id {d.id!r} is already used by a built-in driver")
    _DRIVERS[d.id] = d
    return d


def get(driver_id: str) -> Driver | None:
    _ensure()
    return _DRIVERS.get(driver_id)


def tells_layers(printer: dict[str, Any]) -> bool:
    d = get((printer.get("connection") or {}).get("type") or "none")
    return bool(d and d.layers)


def all_drivers() -> list[Driver]:
    _ensure()
    return list(_DRIVERS.values())


def plugin_errors() -> list[dict[str, str]]:
    return list(_PLUGIN_ERRORS)


_loaded = False


def _ensure() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    from . import builtin_drivers  # noqa: F401 - registers the built-in drivers
    load_plugins()


def plugins_dir() -> Path:
    from ..core.config import get_settings
    return get_settings().data_dir / "plugins"


def load_plugins(folder: Path | None = None) -> list[str]:
    """Import every *.py of the plugins folder. A broken plugin is reported, never fatal."""
    folder = folder or plugins_dir()
    loaded = []
    if not folder.is_dir():
        return loaded
    for f in sorted(folder.glob("*.py")):
        try:
            spec = importlib.util.spec_from_file_location(f"printos_plugin_{f.stem}", f)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            found = list(getattr(mod, "DRIVERS", [])) + ([mod.DRIVER] if hasattr(mod, "DRIVER") else [])
            if not found:
                raise ValueError("no DRIVER or DRIVERS defined")
            for d in found:
                d.source, d.support = f.name, "plugin"
                register(d)
                loaded.append(d.id)
        except Exception as e:  # noqa: BLE001 - a plugin must not stop PRINT OS
            log.exception("plugin %s failed", f.name)
            _PLUGIN_ERRORS.append({"file": f.name, "error": f"{type(e).__name__}: {e}"})
    return loaded


def adapter_for(printer: dict[str, Any], secret: str | None) -> BaseAdapter | None:
    d = get(((printer.get("connection") or {}).get("type")) or "none")
    if not d or d.id == "none":
        return None
    return d.adapter(printer, secret)


def files_for(adapter: BaseAdapter) -> type | None:
    for d in all_drivers():
        if d.adapter is type(adapter):
            return d.files
    return None


def validate_connection(conn: dict[str, Any]) -> dict[str, Any]:
    """Keeps only the fields the driver declares (plus 'type'); checks required ones and types."""
    t = conn.get("type") or "none"
    d = get(t)
    if not d:
        raise ValueError(tr("Pilote inconnu : {0}", t))
    out: dict[str, Any] = {"type": t}
    known = {f.key: f for f in d.fields if not f.secret}
    for k, v in conn.items():
        if k == "type" or v is None or v == "":
            continue
        f = known.get(k)
        if f is None:
            # values detected automatically (e.g. SDCP mainboard id) are kept as plain text
            if k in ("mainboard_id", "serial", "http_port", "camera_url") and isinstance(v, (str, int)):
                out[k] = v
            continue
        if f.type == "number":
            try:
                v = int(v) if float(v).is_integer() else float(v)
            except (TypeError, ValueError):
                raise ValueError(tr("Valeur invalide pour « {0} »", tr(f.label))) from None
        elif not isinstance(v, (str, int, float, bool)):
            raise ValueError(tr("Valeur invalide pour « {0} »", tr(f.label)))
        elif k == "base_url":
            v = web_address(str(v))
        out[k] = v
    for f in d.fields:
        if f.required and not f.secret and out.get(f.key) in (None, ""):
            raise ValueError(tr("Champ requis : {0}", tr(f.label)))
    return out
