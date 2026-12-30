"""Automations of a workspace: the engine's own scenarios (printos/modules/automation.py), plus what only the
service can do for them: send, later and with retries, e-mails to the members and webhooks to public servers.

A run writes down what it has to send in its own transaction (`cloud.outgoing`); workers send it. Nothing is lost by
a restart. A message can then be sent twice if the service stops at the very moment it was accepted, never silently
dropped: webhooks carry a number (X-PrintOS-Delivery) to recognise it.
"""
from __future__ import annotations

import logging
import smtplib
import threading
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from psycopg.types.json import Jsonb

from printos.api import schemas as sc
from printos.api import system
from printos.core import db as engine_db
from printos.core import tenancy
from printos.core.db import transaction
from printos.core.events import EVENT_TYPES
from printos.core.i18n import N_, tr
from printos.modules import automation, registry

from . import security, webhooks
from .access import AUTOMATIONS, READ, WITHOUT_FACTOR, Access, plan_of
from .context import Service, User, client_ip, visitor, current_user, limit, security_log, service
from .workshop import needs

log = logging.getLogger("printos.cloud.automations")

EMAILS_PER_DAY, WEBHOOKS_PER_DAY = 200, 2000      # per workspace: against a scenario that runs wild, not an offer
MOST, MOST_PARTS = 100, 20                        # automations of a workspace; actions, conditions, recipients of one
RETRIES = (60.0, 600.0, 3600.0)                   # seconds before the 2nd, 3rd and 4th attempts
LEASE = 120.0                                     # seconds after which a worker that said nothing is given up

EVENTS = {k: v for k, v in EVENT_TYPES.items() if k not in ("backup.completed", "backup.failed", "analysis.completed")} | {
    "bridge.offline": N_("Bridge hors ligne depuis 10 minutes"), "bridge.online": N_("Bridge de nouveau connecté")}

# Who can be written to: members of the workspace whose address is confirmed and who did not refuse.
_PEOPLE = ("SELECT u.id, u.email FROM cloud.workspaces w JOIN cloud.organizations o ON o.id = w.organization_id JOIN cloud.organization_members om ON om.organization_id = w.organization_id "
           "JOIN cloud.users u ON u.id = om.user_id LEFT JOIN cloud.workspace_members wm ON wm.workspace_id = w.id AND wm.user_id = u.id "
           "WHERE w.id = %(ws)s AND (om.role IN ('owner','admin') OR wm.role IS NOT NULL) "
           "AND u.email_verified_at IS NOT NULL AND u.disabled_at IS NULL AND NOT " + WITHOUT_FACTOR + " "
           "AND NOT EXISTS (SELECT 1 FROM cloud.email_refusals r WHERE r.workspace_id = w.id AND r.user_id = u.id)")


class Automations:
    """What the engine asks (automation.Service), and the workers."""
    action_types = ("notify", "email", "report", "stock_check", "webhook")
    event_types = EVENTS
    sends = ("email", "webhook")
    min_minutes = 5
    WORKERS = ("email", "email", "webhook", "webhook", "webhook", "webhook")      # slow servers never hold up the e-mails
    IDLE = 5.0

    def __init__(self, s: Service) -> None:
        self.s = s
        self._stop, self._wake = threading.Event(), threading.Event()
        self._threads: list[threading.Thread] = []

    # ---------------------------------------------------------------- for the engine
    def allowed(self) -> bool:
        ws = tenancy.current_id()
        assert ws
        with self.s.db.tx() as c:
            return plan_of(c, ws, self.s.plans)[0].includes("automations")

    def check(self, action: dict[str, Any]) -> None:
        for k, most in (("title", 200), ("body", 2000)):
            if not isinstance(action.get(k) or "", str) or len(action.get(k) or "") > most:
                raise ValueError(tr("Texte trop long ({0} caractères au plus).", most))
        if action["type"] == "webhook":
            webhooks.split(action.get("url") or "", self.s.settings.private_webhooks)
        elif action["type"] == "email":
            if not (action.get("title") or "").strip():
                raise ValueError(tr("Un e-mail a besoin d'un objet."))
            to = action.get("to") or []
            if not isinstance(to, list) or len(to) > MOST_PARTS or not all(_is_id(x) for x in to):
                raise ValueError(tr("Destinataires invalides : des membres de l'espace, {0} au plus.", MOST_PARTS))

    def prepare(self, a: dict[str, Any], act: dict[str, Any], payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        t = tenancy.current()
        assert t
        if act["type"] == "webhook":
            self._count(f"webhooks:{t.id}", 1, WEBHOOKS_PER_DAY, tr("Limite de {0} webhooks par jour atteinte pour cet espace.", WEBHOOKS_PER_DAY))
            return tr("webhook vers {0}", webhooks.shown(act["url"])), [
                {"kind": "webhook", "content": {"url": act["url"], "data": automation.plain(payload)}}]
        with self.s.db.tx() as c:
            people = [p["id"] for p in c.execute(_PEOPLE, {"ws": t.id})]
        if wanted := act.get("to"):
            people = [p for p in people if p in wanted]
        if not people:
            raise ValueError(tr("personne à qui écrire (adresse non confirmée, e-mails refusés ou membre parti)"))
        self._count(f"emails:{t.id}", len(people), EMAILS_PER_DAY, tr("Limite de {0} e-mails par jour atteinte pour cet espace.", EMAILS_PER_DAY))
        title, body = automation.texts(act, payload)
        content = {"subject": " ".join(title.split())[:200], "text": body, "automation": automation.localized(a["name"]),
                   "reports": payload.get("reports") or []}
        return tr("e-mail à {0} membre(s)", len(people)), [{"kind": "email", "user_id": p, "content": content} for p in people]

    def _count(self, key: str, n: int, most: int, message: str) -> None:
        try:
            with self.s.db.tx() as c:
                security.hit(c, key, most, 86400, n)
        except security.TooMany:
            raise ValueError(message) from None

    def send_later(self, c: Any, run_id: int, messages: list[dict[str, Any]]) -> None:
        for m in messages:
            c.raw.execute("INSERT INTO cloud.outgoing(run_id, kind, user_id, content) VALUES (%s, %s, %s, %s)",
                          (run_id, m["kind"], m.get("user_id"), Jsonb(m["content"])))
        engine_db.after_commit(self._wake.set)

    # ---------------------------------------------------------------- workers
    def start(self) -> None:
        self._threads = [threading.Thread(target=self._run, args=(kind,), name=f"cloud-{kind}-{i}", daemon=True) for i, kind in enumerate(self.WORKERS)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        for t in self._threads:
            t.join(webhooks.WHOLE + 5)

    def _run(self, kind: str) -> None:
        while not self._stop.is_set():
            try:
                if self.work(kind):
                    continue
            except Exception:  # noqa: BLE001 - tried again when the lease ends
                log.exception("a message could not be handled")
            self._wake.wait(self.IDLE)
            if not self._stop.is_set():
                self._wake.clear()

    def work(self, kind: str) -> bool:
        """Sends the next message of this kind. False when nothing is waiting."""
        with self.s.db.tx() as c:
            n = c.execute("SELECT id, workspace_id FROM cloud.next_outgoing(%s, %s)", (kind, LEASE)).fetchone()
        if n is None:
            return False
        t = self.s.background_tenant(n["workspace_id"])
        if t is None:
            return True                       # the workspace was deleted, and its messages with it
        with tenancy.use(t):
            with self.s.db.tx(workspace=t.id) as c:
                m = c.execute("SELECT * FROM cloud.outgoing WHERE id = %s AND done_at IS NULL", (n["id"],)).fetchone()
                to = c.execute(_PEOPLE + " AND u.id = %(user)s", {"ws": t.id, "user": m["user_id"]}).fetchone() if m and m["user_id"] else None
                space = c.execute("SELECT name FROM cloud.workspaces WHERE id = %s", (t.id,)).fetchone()
                if to:                        # the same address for all the e-mails of this workspace to this person
                    c.execute("INSERT INTO cloud.mail_links(workspace_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (t.id, m["user_id"]))
                    to |= c.execute("SELECT token::text FROM cloud.mail_links WHERE workspace_id = %s AND user_id = %s", (t.id, m["user_id"])).fetchone()
            if m is None or space is None:
                return True
            problem, for_good = None, True
            try:
                if m["kind"] == "webhook":
                    webhooks.post(m["content"]["url"], m["content"]["data"], str(m["id"]), self.s.settings.private_webhooks)
                elif to:                      # otherwise left, or refused, since the run
                    self._email(to["email"], m, space["name"], to["token"])
            except webhooks.Failed as e:
                problem, for_good = str(e), e.for_good
            except smtplib.SMTPRecipientsRefused:
                problem = tr("Adresse refusée par la messagerie.")
            except (OSError, smtplib.SMTPException) as e:
                log.warning("e-mail %s not sent: %s", m["id"], e)
                problem, for_good = tr("La messagerie du service n'a pas répondu."), False
            except Exception:  # noqa: BLE001 - ours: written down, tried again, then given up like the others
                log.exception("message %s not sent", m["id"])
                problem, for_good = tr("Erreur interne du service."), False
            self._finish(m, problem, for_good)
        return True

    def _email(self, to: str, m: dict[str, Any], space: str, token: str) -> None:
        content, url = m["content"], self.s.settings.public_url
        files = []
        for name in content["reports"]:
            try:
                with self.s.files.contents.open(f"{m['workspace_id']}/reports/{name}") as f:
                    files.append((name, f.read()))
            except FileNotFoundError:
                pass
        end = tr("Envoyé par l'automatisation « {0} » de l'espace « {1} ».\n{2}\n\nPour ne plus recevoir les e-mails de cet espace : {3}",
                 content["automation"], space, url + "/", f"{url}/#/refuse?token={token}")
        self.s.mailer.send(to, content["subject"], f"{content['text']}\n\n—\n{end}" if content["text"] else end, files, f"outgoing-{m['id']}", f"{url}/api/emails/refuse/{token}")

    def _finish(self, m: dict[str, Any], problem: str | None, for_good: bool) -> None:
        with transaction() as c:              # one at a time per workspace: the last message of a run ends it, once
            raw = c.raw  # type: ignore[attr-defined]
            if problem and not for_good and m["attempts"] <= len(RETRIES):
                raw.execute("UPDATE cloud.outgoing SET working_until = NULL, next_at = now() + make_interval(secs => %s) WHERE id = %s",
                            (RETRIES[m["attempts"] - 1], m["id"]))
                return
            # what was sent is not kept: only that it was
            raw.execute("UPDATE cloud.outgoing SET working_until = NULL, done_at = now(), problem = %s, content = '{}' WHERE id = %s", (problem, m["id"]))
            r = raw.execute("SELECT count(*) FILTER (WHERE done_at IS NULL) AS waiting, "
                            "array_agg(DISTINCT problem) FILTER (WHERE problem IS NOT NULL) AS problems "
                            "FROM cloud.outgoing WHERE run_id = %s", (m["run_id"],)).fetchone()
            if not r["waiting"]:
                automation.engine.settle(m["run_id"], r["problems"] or [])

    def clean(self) -> None:
        """History and reports of scenarios that may run every five minutes: three months are kept."""
        t = tenancy.current()
        assert t
        with self.s.db.tx(workspace=t.id) as c:
            c.execute("DELETE FROM workshop.automation_runs WHERE ts < extract(epoch FROM now()) - 90 * 86400")
            c.execute("DELETE FROM cloud.outgoing WHERE done_at < now() - interval '90 days'")
            c.execute("DELETE FROM workshop.files WHERE key LIKE 'reports/%%' AND created_at < now() - interval '90 days'")
        self.s.files.clean(t.id)


def _is_id(x: Any) -> bool:
    try:
        return isinstance(x, str) and str(uuid.UUID(x)) == x
    except ValueError:
        return False


# ------------------------------------------------------------------ same paths as the engine, answered here

workspace = APIRouter()
public = APIRouter()


@public.get("/emails/refuse/{token}", include_in_schema=False)
def refuse_page(token: uuid.UUID) -> RedirectResponse:
    """Opened rather than called: the page asks before doing it, since programs that check links open them as well."""
    return RedirectResponse(f"/#/refuse?token={token}", 303)


@public.post("/emails/refuse/{token}")
def refuse(token: uuid.UUID, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    """Called by a mailbox (RFC 8058) or by that page, without a session: whoever holds the e-mail may refuse the next ones."""
    limit(s, f"refuse:{visitor(request)}", 600, 3600)          # a large mailbox calls for many people
    with s.db.tx() as c:
        name = c.execute("SELECT cloud.refuse_mail(%s) AS name", (token,)).fetchone()["name"]
    if name is None:
        raise HTTPException(404, tr("Ce lien n'est plus valable."))
    return {"workspace": name}


def _check_size(data: dict[str, Any]) -> None:
    if any(len(data.get(k) or []) > MOST_PARTS for k in ("actions", "conditions")):
        raise HTTPException(400, tr("Trop d'actions ou de conditions ({0} au plus).", MOST_PARTS))


def _log(s: Service, u: User, a: Access, request: Request, what: str, name: str, actions: list[dict[str, Any]]) -> None:
    with s.db.tx(user=u.id) as c:
        security_log(c, f"automation.{what}", user=u.id, organization=a.organization_id, workspace=a.workspace_id, ip=client_ip(request),
                     name=name, sends=[webhooks.shown(x["url"]) if x["type"] == "webhook" else "e-mail" for x in actions if x["type"] in Automations.sends])


@workspace.get("/automations")
def list_automations(a: Access = Depends(needs("automations", READ))) -> dict[str, Any]:
    out = system.list_automations()
    if AUTOMATIONS not in a.permissions:          # the address of a webhook is often a key by itself
        for x in out["items"]:
            x["actions"] = [act | ({"url": webhooks.shown(act.get("url"))} if act.get("type") == "webhook" else {}) for act in x["actions"]]
    return out


@workspace.post("/automations", status_code=201)
def create_automation(body: sc.AutomationIn, request: Request, a: Access = Depends(needs("automations", AUTOMATIONS)),
                      u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    _check_size(body.model_dump())
    with transaction():
        if registry.automations.count() >= MOST:
            raise HTTPException(400, tr("{0} automatisations au plus par espace.", MOST))
        x = system.create_automation(body)
    _log(s, u, a, request, "create", x["name"], x["actions"])
    return x


@workspace.patch("/automations/{aid}")
def update_automation(aid: int, body: sc.AutomationPatch, request: Request, a: Access = Depends(needs("automations", AUTOMATIONS)),
                      u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    _check_size(body.model_dump())
    x = system.update_automation(aid, body)
    _log(s, u, a, request, "update", x["name"], x["actions"])
    return x


@workspace.delete("/automations/{aid}")
def delete_automation(aid: int, request: Request, a: Access = Depends(needs("automations", AUTOMATIONS)),
                      u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    x = registry.automations.get(aid)
    out = system.delete_automation(aid)
    _log(s, u, a, request, "delete", x["name"], x["actions"])
    return out
