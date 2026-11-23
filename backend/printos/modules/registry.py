"""Repositories for every entity, with their search indexers."""
from __future__ import annotations

import sqlite3
from typing import Callable

from .repo import Repo, join_text

printers = Repo(
    "printers",
    ["name", "kind", "manufacturer", "model", "catalog_id", "serial", "build_x", "build_y", "build_z",
     "specs", "connection", "camera", "power_w", "purchase_price", "lifetime_hours", "hours_used", "notes",
     "detected", "created_at", "updated_at"],
    json_fields=["specs", "connection", "camera", "detected"], kind="printer", default_order="name COLLATE NOCASE",
    index=lambda p: (p["name"], join_text(p.get("manufacturer"), p.get("model"), p.get("kind"),
                                           p.get("serial"), p.get("notes"))),
)

printer_events = Repo("printer_events", ["printer_id", "ts", "kind", "message", "data"],
                      json_fields=["data"], timestamps=False, default_order="ts DESC")

materials = Repo(
    "materials",
    ["kind", "brand", "name", "color", "color_hex", "material_type", "diameter_mm", "density_g_cm3",
     "price", "package_size", "quantity", "low_stock_threshold", "properties", "notes",
     "created_at", "updated_at"],
    json_fields=["properties"], kind="material", default_order="brand COLLATE NOCASE, name COLLATE NOCASE",
    index=lambda m: (join_text(m.get("brand"), m["name"]),
                     join_text(m.get("kind"), m.get("material_type"), m.get("color"), m.get("notes"),
                               m.get("properties"))),
)

movements = Repo("inventory_movements", ["material_id", "ts", "delta", "reason", "print_id", "actor"],
                 timestamps=False, default_order="ts DESC")

profiles = Repo(
    "profiles", ["name", "printer_id", "material_id", "params", "notes", "created_at", "updated_at"],
    json_fields=["params"], kind="profile", default_order="name COLLATE NOCASE",
    index=lambda p: (p["name"], join_text(p.get("notes"), p.get("params"))),
)

consumables = Repo(
    "consumables",
    ["name", "unit", "unit_cost", "quantity", "per_print_resin", "per_print_fdm", "low_stock_threshold",
     "notes", "created_at", "updated_at"],
    kind="consumable", default_order="name COLLATE NOCASE",
    index=lambda c: (c["name"], join_text(c.get("unit"), c.get("notes"))),
)

models = Repo(
    "models",
    ["name", "category", "source", "source_url", "license", "description", "tags", "file_path", "file_name",
     "file_format", "file_size", "sha256", "thumbnail_path", "stats", "analysis", "created_at", "updated_at"],
    json_fields=["tags", "stats", "analysis"], kind="model", default_order="created_at DESC",
    index=lambda m: (m["name"], join_text(m.get("category"), m.get("source"), m.get("description"),
                                           " ".join(m.get("tags") or []), m.get("file_name"))),
)

prints = Repo(
    "prints",
    ["name", "printer_id", "model_id", "material_id", "profile_id", "status", "started_at", "ended_at",
     "duration_s", "material_used", "stock_deducted", "params", "cost", "result_notes", "failure_reason",
     "source", "external_task_id", "created_at", "updated_at"],
    json_fields=["params", "cost"], kind="print", default_order="COALESCE(started_at, created_at) DESC",
    index=lambda p: (p["name"], join_text(p.get("status"), p.get("result_notes"), p.get("failure_reason"),
                                           p.get("params"))),
)

photos = Repo("print_photos", ["print_id", "path", "caption", "created_at"], timestamps=False)

timelapses = Repo(
    "timelapses",
    ["printer_id", "print_id", "name", "status", "mode", "interval_s", "every_n_layers", "delay_s", "fps", "rotate",
     "keep_frames", "frames", "started_at", "ended_at", "video_path", "poster_path", "size", "duration_s", "error",
     "created_at", "updated_at"],
    default_order="created_at DESC",
)

queue_items = Repo(
    "queue_items",
    ["name", "printer_id", "kind", "model_id", "material_id", "file_name", "file_size", "printer_file",
     "printer_file_printer_id", "quantity", "done_count", "material_estimate", "duration_estimate_s", "urgent",
     "position", "status", "due_at", "notes", "current_print_id", "last_result", "duration_source",
     "created_at", "updated_at"],
    kind="queue", default_order="urgent DESC, position ASC, id ASC",
    index=lambda q: (q["name"], join_text(q.get("file_name"), q.get("notes"), q.get("status"))),
)

maintenance_tasks = Repo(
    "maintenance_tasks",
    ["printer_id", "name", "component", "metric", "interval", "warn_pct", "baseline", "last_done_at", "notified",
     "consumable_id", "enabled", "notes", "created_at", "updated_at"],
    default_order="printer_id, name COLLATE NOCASE",
)

maintenance_log = Repo("maintenance_log", ["task_id", "printer_id", "ts", "name", "metric", "usage", "cost", "notes",
                                           "consumable_id"], timestamps=False, default_order="ts DESC")

postprocess_presets = Repo("postprocess_presets", ["name", "step", "duration_s", "material_id", "notes",
                                                   "created_at", "updated_at"],
                           default_order="step, name COLLATE NOCASE")

postprocess_timers = Repo(
    "postprocess_timers",
    ["group_id", "seq", "print_id", "label", "step", "duration_s", "status", "started_at", "ends_at", "remaining_s",
     "finished_at", "notes", "created_at", "updated_at"],
    default_order="created_at DESC, seq ASC",
)

watch_checks = Repo("watch_checks", ["printer_id", "print_id", "ts", "layer", "method", "verdict", "confidence",
                                     "reason", "metrics", "image", "alerted", "dismissed"],
                     json_fields=["metrics"], timestamps=False, default_order="ts DESC")

notifications = Repo("notifications", ["ts", "level", "title", "body", "source", "read", "data"],
                     json_fields=["data"], timestamps=False, default_order="ts DESC")

automations = Repo("automations", ["name", "enabled", "trigger", "conditions", "actions", "last_run_at",
                                   "last_status", "created_at", "updated_at"],
                   json_fields=["trigger", "conditions", "actions"], default_order="name COLLATE NOCASE")

automation_runs = Repo("automation_runs", ["automation_id", "ts", "status", "message"], timestamps=False,
                       default_order="ts DESC")

conversations = Repo(
    "conversations", ["title", "provider_id", "native", "native_provider", "pending", "created_at", "updated_at"],
    json_fields=["native", "pending"], kind="conversation", default_order="updated_at DESC",
    index=lambda c: (c["title"], ""),
)

messages = Repo("messages", ["conversation_id", "role", "content", "meta", "created_at"],
                json_fields=["content", "meta"], timestamps=False, default_order="id ASC")

attachments = Repo("attachments", ["conversation_id", "file_name", "mime", "path", "size", "created_at"],
                   timestamps=False)

memory = Repo(
    "memory", ["category", "content", "source", "pinned", "created_at", "updated_at"],
    kind="memory", default_order="pinned DESC, updated_at DESC",
    index=lambda m: (m["content"][:80], join_text(m.get("category"), m["content"])),
)


slicer_presets = Repo(
    "slicer_presets", ["engine", "type", "name", "inherits", "overrides", "origin", "notes", "status",
                       "status_message", "checked_version", "created_at", "updated_at"],
    json_fields=["overrides"], default_order="type, name",
)
slicer_links = Repo("slicer_links", ["engine", "entity", "entity_id", "preset_type", "preset", "created_at", "updated_at"])
slice_jobs = Repo(
    "slice_jobs", ["engine", "engine_version", "name", "status", "models", "printer_id", "material_id", "presets",
                   "overrides", "options", "job_id", "progress", "message", "stats", "outputs", "warnings", "error",
                   "error_code", "actor", "started_at", "finished_at", "created_at", "updated_at"],
    json_fields=["models", "presets", "overrides", "options", "stats", "outputs", "warnings"],
)

def _reindex_conversations(c: sqlite3.Connection) -> int:
    n = conversations.reindex_all(c)
    from ..core.search import index_append
    for r in c.execute("SELECT conversation_id, content FROM messages ORDER BY id").fetchall():
        index_append(c, "conversation", r["conversation_id"], _message_text(r["content"]))
    return n


def _message_text(raw: str) -> str:
    import json
    try:
        content = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return str(content.get("text", ""))
    return ""


INDEXERS: dict[str, Callable[[sqlite3.Connection], int]] = {
    "printer": printers.reindex_all,
    "material": materials.reindex_all,
    "profile": profiles.reindex_all,
    "consumable": consumables.reindex_all,
    "model": models.reindex_all,
    "print": prints.reindex_all,
    "memory": memory.reindex_all,
    "queue": queue_items.reindex_all,
    "conversation": _reindex_conversations,
}
