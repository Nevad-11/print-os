"""Dashboard, search, notifications, automations, assistant, settings, backups, jobs, live events."""
from __future__ import annotations

import json
import mimetypes
import queue
import time
import uuid
from pathlib import Path
from typing import Any, Iterator, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from .download import attachment
from ..assistant import agent
from ..assistant.providers import ProviderError, ai_config, get_provider, secret_name as ai_secret
from ..assistant.skills import load_all as load_skills
from ..core import db
from ..core.config import APP_VERSION, get_settings
from ..core.events import bus
from ..core.jobs import jobs
from ..core.search import search
from ..core.secrets import secrets_store
from ..modules import automation, backup, registry, services
from ..printers.monitor import monitor
from . import schemas as sc
from ..core.i18n import LANGS, get_lang, set_lang, tr

router = APIRouter()


@router.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "version": APP_VERSION, "schema": db.schema_version()}


@router.get("/dashboard")
def dashboard() -> dict[str, Any]:
    printers = []
    for p in registry.printers.list(limit=200):
        printers.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "model": p.get("model"),
                         "manufacturer": p.get("manufacturer"), "live": monitor.status(p["id"])})
    active = registry.prints.list(where={"status": "printing"}, limit=50)
    return {
        "printers": printers,
        "active_prints": active,
        "recent_prints": registry.prints.list(limit=8),
        "low_stock": services.low_stock_items(),
        "alerts": [n for n in registry.notifications.list(extra_sql="read = 0 AND level IN ('warning','error')", limit=20)
                   if (n.get("data") or {}).get("event") != "stock.low" and n.get("source") != "maintenance"][:10],
        # low stock and maintenance are listed live
        "stats": services.statistics(30),
        "jobs": [j.public() | {"result": None} for j in jobs.list()[:10] if j.status in ("queued", "running")],
        **_planning_summary(),
    }


def _planning_summary() -> dict[str, Any]:
    from ..modules import maintenance, postprocess, printqueue
    q = printqueue.list_items()
    return {
        "queue": q[:8],
        "queue_total": len(q),
        "maintenance": [t for t in maintenance.list_tasks() if t["state"] in ("due", "soon")][:10],
        "timers": postprocess.open_runs(10),
        "postprocess_todo": postprocess.todo(7)[:10],
    }


@router.get("/stats")
def stats(days: int = 30) -> dict[str, Any]:
    return services.statistics(max(1, min(days, 3650)))


@router.get("/search")
def global_search(q: str, kinds: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    return search(q, kinds.split(",") if kinds else None, limit=min(limit, 200))


# ------------------------------------------------------------------ notifications

@router.get("/notifications")
def notifications(unread: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    rows = registry.notifications.list(where={"read": 0} if unread else None, limit=limit, offset=offset)
    return {"items": rows, "unread": registry.notifications.count("read = 0")}


@router.post("/notifications/{nid}/read")
def mark_read(nid: int) -> dict[str, Any]:
    registry.notifications.update(nid, {"read": 1})
    return {"ok": True}


@router.post("/notifications/read-all")
def mark_all_read() -> dict[str, Any]:
    with db.transaction() as c:
        c.execute("UPDATE notifications SET read = 1 WHERE read = 0")
    return {"ok": True}


@router.delete("/notifications")
def clear_notifications() -> dict[str, Any]:
    with db.transaction() as c:
        c.execute("DELETE FROM notifications WHERE read = 1")
    return {"ok": True}


# ------------------------------------------------------------------ automations

@router.get("/automations")
def list_automations() -> dict[str, Any]:
    items = [{**a, "name": automation.localized(a["name"]),
              "actions": [{**x, **{k: automation.localized(x[k]) for k in ("title", "body") if x.get(k)}}
                          for x in a.get("actions") or []]} for a in registry.automations.list(limit=1000)]
    return {"items": items, "event_types": {k: tr(v) for k, v in automation.event_types().items()},
            "action_types": list(automation.action_types()), "operators": list(automation.OPS)}


@router.post("/automations", status_code=201)
def create_automation(body: sc.AutomationIn) -> dict[str, Any]:
    data = body.model_dump()
    try:
        automation.validate(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return registry.automations.create(data)


@router.patch("/automations/{aid}")
def update_automation(aid: int, body: sc.AutomationPatch) -> dict[str, Any]:
    cur = registry.automations.get(aid)
    patch = body.model_dump(exclude_unset=True)
    try:
        automation.validate(cur | patch)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return registry.automations.update(aid, patch)


@router.delete("/automations/{aid}")
def delete_automation(aid: int) -> dict[str, Any]:
    registry.automations.delete(aid)
    return {"deleted": aid}


@router.post("/automations/{aid}/run")
def run_automation(aid: int) -> dict[str, Any]:
    a = registry.automations.get(aid)
    return automation.engine.execute(a, {"event": "manual", "name": tr("Test manuel"), "printer_name": "—"})


@router.get("/automations/{aid}/runs")
def automation_runs(aid: int) -> list[dict[str, Any]]:
    return registry.automation_runs.list(where={"automation_id": aid}, limit=50)


# ------------------------------------------------------------------ memory

@router.get("/memory")
def list_memory() -> list[dict[str, Any]]:
    return registry.memory.list(limit=2000)


@router.post("/memory", status_code=201)
def create_memory(body: sc.MemoryIn) -> dict[str, Any]:
    return registry.memory.create(body.model_dump() | {"source": "user"})


@router.patch("/memory/{mid}")
def update_memory(mid: int, body: sc.MemoryPatch) -> dict[str, Any]:
    # every memory column is NOT NULL: an explicit null means "unchanged"
    return registry.memory.update(mid, body.model_dump(exclude_unset=True, exclude_none=True))


@router.delete("/memory/{mid}")
def delete_memory(mid: int) -> dict[str, Any]:
    registry.memory.delete(mid)
    return {"deleted": mid}


# ------------------------------------------------------------------ assistant

@router.get("/assistant/conversations")
def conversations() -> list[dict[str, Any]]:
    rows = registry.conversations.list(limit=500)
    return [{k: r[k] for k in ("id", "title", "provider_id", "created_at", "updated_at")} | {"pending": bool(r.get("pending"))}
            for r in rows]


@router.post("/assistant/conversations", status_code=201)
def new_conversation(provider_id: str | None = None) -> dict[str, Any]:
    c = agent.create_conversation(provider_id=provider_id)
    return {k: c[k] for k in ("id", "title", "provider_id", "created_at", "updated_at")}


@router.get("/assistant/conversations/{cid}")
def conversation(cid: int) -> dict[str, Any]:
    c = registry.conversations.get(cid)
    return {"id": c["id"], "title": c["title"], "provider_id": c["provider_id"], "pending": c.get("pending"),
            "messages": registry.messages.list(where={"conversation_id": cid}, limit=5000)}


@router.patch("/assistant/conversations/{cid}")
def rename_conversation(cid: int, body: dict[str, str]) -> dict[str, Any]:
    title = (body.get("title") or "").strip()[:120]
    if not title:
        raise HTTPException(400, tr("Titre requis"))
    registry.conversations.update(cid, {"title": title})
    return {"ok": True}


@router.delete("/assistant/conversations/{cid}")
def delete_conversation(cid: int) -> dict[str, Any]:
    registry.conversations.delete(cid)
    return {"deleted": cid}


@router.post("/assistant/conversations/{cid}/messages")
def chat(cid: int, body: sc.ChatIn) -> dict[str, Any]:
    try:
        return agent.send(cid, body.text, body.attachment_ids, body.provider_id)
    except ProviderError as e:
        raise HTTPException(400, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/assistant/conversations/{cid}/decide")
def decide(cid: int, body: sc.DecisionIn) -> dict[str, Any]:
    try:
        return agent.decide(cid, body.decisions)
    except (ProviderError, ValueError) as e:
        raise HTTPException(400, str(e)) from e


ATT_MAX = 30 * 1024 * 1024


@router.post("/assistant/attachments", status_code=201)
async def upload_attachment(file: UploadFile = File(...), conversation_id: int | None = None) -> dict[str, Any]:
    if conversation_id is not None:
        registry.conversations.get(conversation_id)   # 404 before anything is written
    data = await file.read()
    if len(data) > ATT_MAX:
        raise HTTPException(400, tr("Pièce jointe trop volumineuse (30 Mo max)"))
    name = Path(file.filename or "fichier").name
    mime = file.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime == "application/octet-stream":
        mime = mimetypes.guess_type(name)[0] or mime
    rel = f"{time.strftime('%Y%m')}/{uuid.uuid4().hex}{Path(name).suffix.lower()}"
    dest = get_settings().attachments_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return registry.attachments.create({"conversation_id": conversation_id, "file_name": name, "mime": mime,
                                        "path": rel, "size": len(data), "created_at": db.now()})


@router.get("/assistant/attachments/{aid}")
def get_attachment(aid: int) -> FileResponse:
    a = registry.attachments.get(aid)
    return FileResponse(get_settings().attachments_dir / a["path"], media_type=a.get("mime"),
                        headers=attachment(a["file_name"]))


@router.get("/assistant/skills")
def skills() -> list[dict[str, Any]]:
    return [{"name": s.name, "title": s.title, "keywords": s.keywords, "source": s.source, "body": s.body,
             "description": s.description, "related": s.related}
            for s in load_skills().values()]


# ------------------------------------------------------------------ settings

@router.get("/settings")
def get_all_settings() -> dict[str, Any]:
    from ..simulation.fea import tools_status
    from .. import modules  # noqa: F401
    cfg = ai_config()
    providers = [p | {"api_key": secrets_store.masked(ai_secret(p["id"]))} for p in cfg["providers"]]
    return {
        "general": db.get_setting("general", sc.GeneralSettings().model_dump()),
        "costs": db.get_setting("costs", sc.CostSettings().model_dump()),
        "backup": db.get_setting("backup", sc.BackupSettings().model_dump()),
        "simulation": db.get_setting("simulation", sc.SimulationSettings().model_dump()) | {"tools": tools_status()},
        "ai": {"default_provider": cfg["default_provider"], "providers": providers, "max_steps": cfg["max_steps"]},
        "security": {"secret_store": secrets_store.describe(), "api_bind": f"{get_settings().host}:{get_settings().port}",
                     "auth": tr("Jeton aléatoire par session, transmis par l'application de bureau")},
        "about": {"version": APP_VERSION, "data_dir": str(get_settings().data_dir), "schema": db.schema_version()},
    }


class LanguageIn(sc.BaseModel):
    language: str


@router.get("/settings/language")
def get_language() -> dict[str, Any]:
    return {"language": get_lang(), "available": list(LANGS)}


@router.put("/settings/language")
def put_language(body: LanguageIn) -> dict[str, Any]:
    """Language of the engine's messages (errors, notifications, plan, reports, assistant replies)."""
    if body.language not in LANGS:
        raise HTTPException(422, tr("Langue non prise en charge"))
    set_lang(body.language)
    return {"language": body.language}


@router.put("/settings/general")
def put_general(body: sc.GeneralSettings) -> dict[str, Any]:
    db.set_setting("general", body.model_dump())
    return body.model_dump()


@router.put("/settings/costs")
def put_costs(body: sc.CostSettings) -> dict[str, Any]:
    db.set_setting("costs", body.model_dump())
    return body.model_dump()


@router.put("/settings/backup")
def put_backup(body: sc.BackupSettings) -> dict[str, Any]:
    db.set_setting("backup", body.model_dump())
    return body.model_dump()


@router.put("/settings/simulation")
def put_sim(body: sc.SimulationSettings) -> dict[str, Any]:
    try:
        exists = bool(body.ccx_path) and Path(body.ccx_path).exists()
    except (OSError, ValueError):   # name too long, invalid characters
        exists = False
    if body.ccx_path and not exists:
        raise HTTPException(400, tr("Fichier introuvable : ") + body.ccx_path[:300])
    db.set_setting("simulation", body.model_dump())
    return body.model_dump()


@router.put("/settings/ai")
def put_ai(body: sc.AiSettings) -> dict[str, Any]:
    ids = [p.id for p in body.providers]
    if len(ids) != len(set(ids)):
        raise HTTPException(400, tr("Identifiants de fournisseurs en double"))
    if body.default_provider not in ids:
        raise HTTPException(400, tr("Fournisseur par défaut inconnu"))
    db.set_setting("ai", body.model_dump())
    db.audit("user", "settings.ai", {"providers": ids})
    return body.model_dump()


@router.put("/settings/ai/{provider_id}/api-key")
def put_ai_key(provider_id: str, body: sc.SecretIn) -> dict[str, Any]:
    if provider_id not in [p["id"] for p in ai_config()["providers"]]:
        raise HTTPException(404, tr("Fournisseur inconnu"))
    secrets_store.set(ai_secret(provider_id), body.value.strip())
    db.audit("user", "secret.set", {"name": ai_secret(provider_id)})
    return secrets_store.masked(ai_secret(provider_id))


@router.delete("/settings/ai/{provider_id}/api-key")
def delete_ai_key(provider_id: str) -> dict[str, Any]:
    secrets_store.delete(ai_secret(provider_id))
    db.audit("user", "secret.delete", {"name": ai_secret(provider_id)})
    return {"configured": False}


@router.get("/settings/ai/{provider_id}/models")
def provider_models(provider_id: str) -> list[str]:
    cfg = next((p for p in ai_config()["providers"] if p["id"] == provider_id), None)
    if not cfg:
        raise HTTPException(404, tr("Fournisseur inconnu"))
    try:
        from ..assistant.providers import AnthropicProvider, OpenAIProvider
        cls = AnthropicProvider if cfg["type"] == "anthropic" else OpenAIProvider
        return cls(cfg | {"model": cfg.get("model") or "probe"}).list_models()
    except ProviderError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, tr("Impossible de lister les modèles : {0}", e)) from e


@router.post("/settings/ai/{provider_id}/test")
def test_provider(provider_id: str) -> dict[str, Any]:
    try:
        p = get_provider(provider_id)
        t0 = time.time()
        turn = p.complete(tr("Réponds uniquement « OK »."), "", [p.text_message("user", tr("Test de connexion"))], [])
        return {"ok": True, "model": turn.model, "reply": turn.text[:200], "latency_s": round(time.time() - t0, 2)}
    except ProviderError as e:
        return {"ok": False, "error": str(e)}


@router.get("/audit")
def audit_log(limit: int = 200) -> list[dict[str, Any]]:
    with db.connect() as c:
        return [db.row_to_dict(r, ["details"]) for r in  # type: ignore[misc]
                c.execute("SELECT * FROM audit_log ORDER BY ts DESC LIMIT ?", (min(limit, 2000),))]


# ------------------------------------------------------------------ backups

@router.get("/backups")
def list_backups() -> list[dict[str, Any]]:
    return backup.list_backups()


@router.post("/backups")
def make_backup() -> dict[str, Any]:
    inc = bool(db.get_setting("backup", {}).get("include_simulations"))
    return jobs.submit("backup", tr("Sauvegarde manuelle"), lambda ctx: backup.create_backup("manual", inc)).public()


@router.get("/backups/{name}/download")
def download_backup(name: str) -> FileResponse:
    try:
        return FileResponse(backup.backup_path(name), headers=attachment(name), media_type="application/zip")
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Sauvegarde introuvable")) from e


@router.post("/backups/{name}/verify")
def verify_backup(name: str) -> dict[str, Any]:
    try:
        m = backup.verify(backup.backup_path(name))
        return {"ok": True, "entries": len(m["entries"]), "schema_version": m["schema_version"],
                "created_at": m["created_at"], "app_version": m["app_version"]}
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Sauvegarde introuvable")) from e
    except ValueError as e:
        return {"ok": False, "error": str(e)}


@router.post("/backups/{name}/restore")
def restore_backup(name: str) -> dict[str, Any]:
    try:
        return backup.restore(backup.backup_path(name))
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Sauvegarde introuvable")) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/backups/import", status_code=201)
def import_backup(file: UploadFile = File(...)) -> dict[str, Any]:
    name = Path(file.filename or "import.zip").name
    if not name.endswith(".zip"):
        raise HTTPException(400, tr("Archive .zip attendue"))
    dest = get_settings().backups_dir / f"imported-{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    with open(dest, "wb") as out:
        while chunk := file.file.read(1 << 20):   # sync route: runs in a worker thread, the app stays responsive
            out.write(chunk)
    try:
        backup.verify(dest)
    except ValueError as e:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, str(e)) from e
    return {"name": dest.name}


@router.delete("/backups/{name}")
def delete_backup(name: str) -> dict[str, Any]:
    try:
        backup.backup_path(name).unlink()
    except FileNotFoundError as e:
        raise HTTPException(404, tr("Sauvegarde introuvable")) from e
    return {"deleted": name}


# ------------------------------------------------------------------ jobs & live events

@router.get("/jobs")
def list_jobs() -> list[dict[str, Any]]:
    return [j.public() | {"result": None} for j in jobs.list()[:50]]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(404, tr("Tâche introuvable"))
    return j.public()


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    return {"ok": jobs.cancel(job_id)}


# ------------------------------------------------------------------ phone access

class RemoteIn(sc._M):
    enabled: bool
    port: int = sc.Field(default=8770, ge=1024, le=65535)
    tailscale: bool | None = None   # from anywhere, through the user's private Tailscale network


@router.get("/remote")
def remote_status() -> dict[str, Any]:
    """Phone access on the local network (desktop only: refused through the phone listener)."""
    from ..core.remote import remote
    return remote.status()


@router.put("/remote")
def remote_save(body: RemoteIn) -> dict[str, Any]:
    from ..core.remote import remote
    out = remote.save(body.enabled, body.port, body.tailscale)
    db.audit("user", "remote.settings", {"enabled": body.enabled, "port": body.port, "running": out["running"],
                                         "tailscale": out["tailscale"]["enabled"]})
    return out


TAILSCALE_PAGES = {"dns": "https://login.tailscale.com/admin/dns"}


@router.post("/remote/tailscale/open/{page}")
def remote_tailscale_open(page: str) -> dict[str, Any]:
    """Opens the Tailscale sign-in page (or the admin console's DNS page) in this computer's web browser."""
    import webbrowser
    from ..core.tailnet import tailnet
    url = tailnet.status().get("auth_url") if page == "login" else TAILSCALE_PAGES.get(page)
    if not url or not url.startswith("https://"):
        raise ValueError(tr("Page indisponible pour le moment."))
    return {"opened": bool(webbrowser.open(url)), "url": url}


@router.post("/remote/tailscale/logout")
def remote_tailscale_logout() -> dict[str, Any]:
    """Signs this computer out of Tailscale: phones can no longer reach it from outside."""
    from ..core.remote import remote
    out = remote.tailscale_logout()
    db.audit("user", "remote.tailscale.logout", {})
    return out


@router.post("/remote/revoke")
def remote_revoke() -> dict[str, Any]:
    """New access key: every paired phone has to scan the QR code again."""
    from ..core.remote import remote
    remote.revoke()
    db.audit("user", "remote.revoke", {})
    return remote.status()


# ------------------------------------------------------------------ PRINT OS Cloud (this computer as a Bridge)

class BridgeCodeIn(sc._M):
    cloud: str = sc.Field(min_length=1, max_length=300)
    code: str = sc.Field(min_length=8, max_length=20)


class BridgePairIn(BridgeCodeIn):
    name: str = sc.Field(min_length=1, max_length=80)


class BridgePermissionIn(sc._M):
    what: Literal["discovery", "machine_control", "remote_prints"]
    allowed: bool


@router.get("/bridge")
def bridge_status() -> dict[str, Any]:
    from ..bridge.service import bridge
    return bridge.status()


@router.post("/bridge/check")
def bridge_check(body: BridgeCodeIn) -> dict[str, Any]:
    from ..bridge.service import bridge
    return bridge.check(body.cloud, body.code)


@router.post("/bridge/pair")
def bridge_pair(body: BridgePairIn) -> dict[str, Any]:
    from ..bridge.service import bridge
    return bridge.pair(body.cloud, body.code, body.name)


@router.put("/bridge/permissions")
def bridge_permissions(body: BridgePermissionIn) -> dict[str, Any]:
    from ..bridge.service import bridge
    return bridge.allow(body.what, body.allowed)


@router.get("/bridge/transfer")
def bridge_transfer() -> Response:
    """The workshop in one file, for a PRINT OS Cloud workspace: without addresses, codes nor files."""
    from ..modules import transfer
    db.audit("user", "bridge.transfer")
    return Response(transfer.write(), media_type="application/gzip",
                    headers=attachment(f"printos-atelier-{time.strftime('%Y-%m-%d')}.json.gz"))


@router.delete("/bridge")
def bridge_unpair() -> dict[str, Any]:
    from ..bridge.service import bridge
    return bridge.unpair()


@router.get("/events")
def events() -> StreamingResponse:
    q = bus.open_stream()

    def gen() -> Iterator[str]:
        try:
            yield "retry: 3000\n\n"
            yield f"data: {json.dumps({'type': 'hello', 'printers': monitor.all_status()}, default=str)}\n\n"
            while True:
                try:
                    msg = q.get(timeout=15)
                    yield f"data: {json.dumps(msg, default=str)}\n\n"
                except queue.Empty:
                    yield ": keep-alive\n\n"
        finally:
            bus.close_stream(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
