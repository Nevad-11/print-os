"""The workshop in one file, to bring it into a PRINT OS Cloud workspace (read by printos_cloud/importer.py).

Not a backup: only what the service can show today, and nothing that must stay here. How to reach a printer
(address, codes, serial number, camera), API keys, files and local paths are not written, so they cannot leave.
The database is only read.
"""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from typing import Any

from ..core import db
from ..core.config import APP_VERSION
from ..slicing.orca import LOCAL_KEYS
from . import registry, services
from .repo import Repo

FORMAT, VERSION = "printos-workshop", 1


@dataclass(frozen=True)
class Table:
    repo: Repo
    # column -> table it points to, or (another column, what it says -> table)
    refs: dict[str, str | tuple[str, dict[str, str]]] = field(default_factory=dict)
    needs: tuple[str, ...] = ()                             # a row without these has no meaning
    local: tuple[str, ...] = ()                             # columns that stay on this computer
    followed: str | None = None                             # name in the cloud's list of known records (ref)

    @property
    def columns(self) -> list[str]:
        return ["id", *sorted(self.repo.columns - set(self.local))]


# In this order, a row only points to rows already read.
TABLES: dict[str, Table] = {
    "printers": Table(registry.printers, local=("connection", "camera", "detected", "serial"), followed="printer"),
    "materials": Table(registry.materials, followed="material"),
    "consumables": Table(registry.consumables, followed="consumable"),
    "profiles": Table(registry.profiles, {"printer_id": "printers", "material_id": "materials"}, followed="profile"),
    "prints": Table(registry.prints, {"printer_id": "printers", "material_id": "materials", "profile_id": "profiles"},
                    local=("model_id", "external_task_id"), followed="print"),
    "printer_events": Table(registry.printer_events, {"printer_id": "printers"}, needs=("printer_id",)),
    "inventory_movements": Table(registry.movements, {"material_id": "materials", "print_id": "prints"}, needs=("material_id",)),
    "maintenance_tasks": Table(registry.maintenance_tasks, {"printer_id": "printers", "consumable_id": "consumables"}, needs=("printer_id",)),
    "maintenance_log": Table(registry.maintenance_log, {"printer_id": "printers", "task_id": "maintenance_tasks",
                                                       "consumable_id": "consumables"}, needs=("printer_id",)),
    "postprocess_presets": Table(registry.postprocess_presets, {"material_id": "materials"}),
    "postprocess_timers": Table(registry.postprocess_timers, {"print_id": "prints"}),
    "slicer_presets": Table(registry.slicer_presets, local=("status", "status_message", "checked_version")),
    "slicer_links": Table(registry.slicer_links, {"entity_id": ("entity", {"printer": "printers", "material": "materials", "profile": "profiles"})}, needs=("entity_id",)),
}

# Not in the file, and said so: their module is not in the service yet, or they only make sense here.
LEFT = {"models": "models", "photos": "print_photos", "timelapses": "timelapses", "queue": "queue_items", "automations": "automations",
        "conversations": "conversations", "memory": "memory", "slicings": "slice_jobs"}
# what a launch in progress keeps in a print, meaningless elsewhere
_LAUNCH = {"queue_item_id", "autostart", "adopt_any", "sent_file", "start_sent"}


def _json(text: str | None) -> dict[str, Any]:
    try:
        v = json.loads(text or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _print(r: dict[str, Any]) -> dict[str, Any] | None:
    params = _json(r["params"])
    if r["status"] == "printing" or r["status"] == "planned" and params.get("sent_file"):
        return None                                 # under way: this computer ends the record, its Bridge reports it
    params = {k: v for k, v in params.items() if k not in _LAUNCH and not (k in services.LAYERS and services.layer_count(v) is None)}
    r["params"] = json.dumps(services.clean_params(params))
    return r


def _event(r: dict[str, Any]) -> dict[str, Any] | None:
    if r["kind"] == "state":
        return None                                 # every change of state of the machine: a trace, not a history
    if r["kind"] == "printer.offline":
        r["message"] = (r["message"] or "").split(":")[0].strip()      # the reason quotes the address
    data = _json(r["data"])
    r["data"] = json.dumps({"print_id": data["print_id"]} if isinstance(data.get("print_id"), int) else {})
    return r


def _preset(r: dict[str, Any]) -> dict[str, Any]:
    r["overrides"] = json.dumps({k: v for k, v in _json(r["overrides"]).items() if k not in LOCAL_KEYS})       # where a machine is, its key
    return r


_FILTERS = {"prints": _print, "printer_events": _event, "slicer_presets": _preset,
            "postprocess_timers": lambda r: r if r["status"] in ("done", "cancelled") else None}


def collect() -> dict[str, Any]:
    """Everything as it is at one instant."""
    left: dict[str, int] = {}
    tables: dict[str, Any] = {}
    with db.connect() as c:
        c.execute("BEGIN")                          # one picture of the database, while the engine goes on writing
        try:
            for name, t in TABLES.items():
                rows = []
                for r in c.execute(f"SELECT {', '.join(t.columns)} FROM {name} ORDER BY id"):
                    kept = _FILTERS.get(name, lambda x: x)(dict(r))
                    if kept is not None:
                        rows.append([kept[k] for k in t.columns])
                    elif name != "printer_events":
                        key = {"prints": "prints_running", "postprocess_timers": "timers_running"}[name]
                        left[key] = left.get(key, 0) + 1
                tables[name] = {"columns": t.columns, "rows": rows}
            for key, name in LEFT.items():
                if n := c.execute(f"SELECT count(*) FROM {name}").fetchone()[0]:
                    left[key] = n
            costs = c.execute("SELECT value FROM settings WHERE key = 'costs'").fetchone()
        finally:
            c.execute("ROLLBACK")
    return {"format": FORMAT, "version": VERSION, "app_version": APP_VERSION, "schema_version": len(db.MIGRATIONS),
            "created_at": db.now(), "costs": _json(costs[0]) if costs else None, "left": left, "tables": tables}


def write() -> bytes:
    return gzip.compress(json.dumps(collect(), ensure_ascii=False, separators=(",", ":")).encode(), 6)
