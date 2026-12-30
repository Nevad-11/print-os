"""Organisations, workspaces, members and invitations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator

from printos.api.download import attachment
from printos.core import tenancy
from printos.core.i18n import get_lang, tr
from printos.modules import automation

from . import security
from .access import DEVICES, MEMBERS, ORG_ROLES, ORG_SECURITY, ORG_WORKSPACES, READ, WITHOUT_FACTOR, WORKSPACE, Access, access_to
from .accounts import ConfirmedIn, EmailIn, _M, confirm, limit
from .context import Service, User, client_ip, visitor, current_user, require, security_log, service
from .entitlements import LIMITS, require_new_organization, require_room, used

account = APIRouter()        # /api/…             what belongs to a person or an organisation
workspace = APIRouter()      # /api/w/{id}/cloud/…  what belongs to a workspace (membership already checked)
INVITATION_DAYS = 7
Role = Literal["admin", "operator", "viewer"]


def _zone(v: str) -> str:
    try:
        ZoneInfo(v)
    except (KeyError, ValueError, OSError):
        raise ValueError(tr("Fuseau horaire inconnu")) from None
    return v


class OrganizationIn(_M):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceIn(_M):
    organization_id: str = Field(max_length=36)
    name: str = Field(min_length=1, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)
    _tz = field_validator("timezone")(_zone)


class WorkspacePatch(_M):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    lang: Literal["fr", "en", "es"] | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        return _zone(v) if v else v


class FactorIn(ConfirmedIn):
    required: bool


class NameIn(_M):
    name: str = Field(max_length=120)


class EmailsIn(_M):
    receive: bool


class InviteIn(EmailIn):
    role: Role


class RoleIn(_M):
    role: Role


class AcceptIn(_M):
    token: str = Field(max_length=100)


# ------------------------------------------------------------------ organisations

@account.post("/organizations", status_code=201)
def create_organization(body: OrganizationIn, request: Request, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"organization:{u.id}", 10, 86400)
    with s.db.tx(user=u.id) as c:
        require_new_organization(c, s.plans, u.id)
        o = c.execute("INSERT INTO cloud.organizations(name, kind) VALUES (%s, 'business') RETURNING id", (body.name,)).fetchone()
        assert o
        c.execute("INSERT INTO cloud.organization_members VALUES (%s, %s, 'owner')", (o["id"], u.id))
        c.execute("INSERT INTO cloud.subscriptions(organization_id, plan, status) VALUES (%s, %s, 'active')", (o["id"], s.plans.default.key))
        security_log(c, "organization.create", user=u.id, organization=o["id"], ip=client_ip(request))
    return {"id": o["id"]}


@account.put("/organizations/{organization_id}/second-factor")
def require_factor(organization_id: str, body: FactorIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user),
                   s: Service = Depends(service)) -> dict[str, Any]:
    """Asked of every member, the owner first: nobody can close the door on themself."""
    with s.db.tx(user=u.id) as c:
        o = c.execute("SELECT o.id, o.name, om.role, o.factor_required FROM cloud.organization_members om JOIN cloud.organizations o ON o.id = om.organization_id "
                      "WHERE o.id::text = %s AND om.user_id = %s", (organization_id, u.id)).fetchone()
    if not o:
        raise HTTPException(404, tr("Organisation introuvable"))
    if ORG_SECURITY not in ORG_ROLES[o["role"]]:
        raise HTTPException(403, tr("Seul le propriétaire de l'organisation peut le décider."))
    if not confirm(s, u, body.password, body.code) and body.required:
        raise HTTPException(409, tr("Activez d'abord la double authentification de votre propre compte."))
    if body.required and s.vault is None:
        raise HTTPException(409, tr("La double authentification n'est pas disponible sur ce service."))
    with s.db.tx(user=u.id) as c:
        c.execute("UPDATE cloud.organizations SET factor_required = %s WHERE id = %s", (body.required, o["id"]))
        security_log(c, "factor.required" if body.required else "factor.optional", user=u.id, organization=o["id"], ip=client_ip(request))
        without = c.execute("SELECT u.email, u.lang FROM cloud.organization_members om JOIN cloud.organizations o ON o.id = om.organization_id "
                            "JOIN cloud.users u ON u.id = om.user_id WHERE o.id = %s AND " + WITHOUT_FACTOR, (o["id"],)).fetchall()
    if not o["factor_required"]:
        for p in without:
            with tenancy.use_language(p["lang"]):
                tasks.add_task(s.mailer.send, p["email"], tr("« {0} » demande la double authentification", o["name"]),
                               tr("Pour continuer à ouvrir ses espaces, activez-la à votre prochaine connexion. Il faut un téléphone et deux minutes :\n\n{0}\n\n"
                                  "Rien n'est supprimé, et vos rôles ne changent pas.", s.settings.public_url))
    return {"without": len(without)}


@account.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, request: Request, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        o = c.execute("SELECT om.role, o.name, x.plan, x.status, " + WITHOUT_FACTOR + " AS locked FROM cloud.organization_members om "
                      "JOIN cloud.organizations o ON o.id = om.organization_id LEFT JOIN cloud.subscriptions x "
                      "ON x.organization_id = o.id WHERE o.id::text = %s AND om.user_id = %s",
                      (body.organization_id, u.id)).fetchone()
        if not o:
            raise HTTPException(404, tr("Organisation introuvable"))
        if ORG_WORKSPACES not in ORG_ROLES[o["role"]]:
            raise HTTPException(403, tr("Votre rôle dans cette organisation ne permet pas de créer un espace."))
        if o["locked"]:
            raise HTTPException(403, tr("« {0} » demande la double authentification : activez-la d'abord.", o["name"]))
        require_room(c, s.plans.of(o["plan"], o["status"]), "workspaces", body.organization_id)
        w = c.execute("INSERT INTO cloud.workspaces(organization_id, name, timezone, lang) VALUES (%s, %s, %s, %s) RETURNING id",
                      (body.organization_id, body.name, body.timezone, get_lang())).fetchone()
        assert w
        security_log(c, "workspace.create", user=u.id, organization=body.organization_id, workspace=w["id"], ip=client_ip(request))
        a = access_to(c, u.id, w["id"], s.plans)
    assert a
    with tenancy.use(s.tenant(a.workspace_id, get_lang(), a.timezone, u.id)):
        automation.seed_defaults()
    return a.public()


# ------------------------------------------------------------------ one workspace

@workspace.get("")
def show(a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    from .modules import MAX_MODEL, MAX_PRINT, SERVED
    with s.db.tx(workspace=a.workspace_id) as c:
        usage = {k: used(c, k, a.organization_id) for k in LIMITS}
        refused = c.execute("SELECT 1 FROM cloud.email_refusals WHERE workspace_id = %s AND user_id = %s", (a.workspace_id, u.id)).fetchone()
    return a.public() | {"usage": usage, "emails": refused is None, "max_model": MAX_MODEL, "max_print": MAX_PRINT, "modules": [m for m in SERVED if a.plan.includes(m) and s.offers(m)]}


@workspace.patch("")
def update(body: WorkspacePatch, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user),
           s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        c.execute("UPDATE cloud.workspaces SET name = coalesce(%s, name), timezone = coalesce(%s, timezone), "
                  "lang = coalesce(%s, lang) WHERE id = %s", (body.name, body.timezone, body.lang, a.workspace_id))
        security_log(c, "workspace.update", user=u.id, workspace=a.workspace_id, **body.model_dump(exclude_none=True))
    return {"ok": True}


@workspace.put("/emails")
def emails(body: EmailsIn, a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Whether the automations of this workspace may write to me. Everyone decides for themself, whatever their role."""
    with s.db.tx(user=u.id) as c:
        if body.receive:
            c.execute("DELETE FROM cloud.email_refusals WHERE workspace_id = %s AND user_id = %s", (a.workspace_id, u.id))
        else:
            c.execute("INSERT INTO cloud.email_refusals(workspace_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (a.workspace_id, u.id))
    return {"ok": True}


@workspace.get("/export")
def export(a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Everything the workspace holds, table by table, in a form that can be read without PRINT OS."""
    limit(s, f"export:{a.workspace_id}", 10, 3600)
    out: dict[str, Any] = {"format": "printos-workspace", "version": 1, "exported_at": datetime.now(timezone.utc).isoformat(),
                           "workspace": {"id": a.workspace_id, "name": a.workspace}, "tables": {}}
    with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
        for t in c.execute("SELECT table_name AS n FROM information_schema.tables WHERE table_schema = 'workshop' "
                           "AND table_name <> 'search_index' ORDER BY 1").fetchall():
            rows = c.execute(f"SELECT * FROM workshop.{t['n']}").fetchall()  # type: ignore[arg-type]  # names from the catalogue
            out["tables"][t["n"]] = [{k: v for k, v in r.items() if k != "workspace_id"} for r in rows]
        out["bridges"] = c.execute("SELECT id, name, status, created_at, last_seen_at FROM cloud.devices").fetchall()
        security_log(c, "workspace.export", user=u.id, workspace=a.workspace_id)
    return out


@workspace.get("/export/files")
def export_files(a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user), s: Service = Depends(service)) -> StreamingResponse:
    """The other half of the export: the models, thumbnails and photos themselves."""
    limit(s, f"export:{a.workspace_id}", 10, 3600)
    with s.db.tx(user=u.id) as c:
        security_log(c, "workspace.export", user=u.id, workspace=a.workspace_id, files=True)
    return StreamingResponse(s.files.archive(a.workspace_id, u.id), media_type="application/zip", headers=attachment(f"{a.workspace}.zip"))


@workspace.post("/delete")
def delete(body: NameIn, request: Request, after: BackgroundTasks, a: Access = Depends(require(WORKSPACE)), u: User = Depends(current_user),
           s: Service = Depends(service)) -> dict[str, Any]:
    """Final. The name typed again is the confirmation. The Bridges are told, and the printers go on without us."""
    if body.name.strip() != a.workspace:
        raise HTTPException(400, tr("Le nom saisi ne correspond pas à celui de l'espace."))
    with s.db.tx(user=u.id) as c:
        c.execute("DELETE FROM cloud.workspaces WHERE id = %s", (a.workspace_id,))
        security_log(c, "workspace.delete", user=u.id, organization=a.organization_id, workspace=a.workspace_id,
                     ip=client_ip(request), name=a.workspace)
    s.hub.workspace_deleted(a.workspace_id)
    after.add_task(s.files.clean_all, a.workspace_id)      # what is left by a stop in the middle goes at the next round
    return {"ok": True}


@workspace.get("/security-log")
def log(a: Access = Depends(require(DEVICES)), s: Service = Depends(service)) -> list[dict[str, Any]]:
    with s.db.tx() as c:
        return c.execute("SELECT l.at, l.action, l.details, u.name AS person FROM cloud.security_log l "
                         "LEFT JOIN cloud.users u ON u.id = l.user_id WHERE l.workspace_id = %s "
                         "OR (l.organization_id = %s AND (l.action LIKE 'billing.%%' OR l.action LIKE 'contract.%%' OR l.action LIKE 'factor.%%')) ORDER BY l.at DESC LIMIT 100",
                         (a.workspace_id, a.organization_id)).fetchall()


# ------------------------------------------------------------------ members

@workspace.get("/members")
def members(a: Access = Depends(require(READ)), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx() as c:
        people = c.execute(
            "SELECT u.id, u.name, u.email, om.role AS organization_role, "
            "CASE WHEN om.role IN ('owner','admin') THEN 'admin' ELSE wm.role END AS role, "
            "EXISTS (SELECT 1 FROM cloud.user_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL) AS second_factor, "
            "u.email_verified_at IS NOT NULL AND r.user_id IS NULL AND NOT " + WITHOUT_FACTOR + " AS emails "
            "FROM cloud.organization_members om JOIN cloud.organizations o ON o.id = om.organization_id JOIN cloud.users u ON u.id = om.user_id "
            "LEFT JOIN cloud.email_refusals r ON r.workspace_id = %s AND r.user_id = u.id "
            "LEFT JOIN cloud.workspace_members wm ON wm.user_id = u.id AND wm.workspace_id = %s "
            "WHERE om.organization_id = %s AND (om.role IN ('owner','admin') OR wm.role IS NOT NULL) ORDER BY u.name",
            (a.workspace_id, a.workspace_id, a.organization_id)).fetchall()
        waiting = c.execute("SELECT id, email, role, expires_at FROM cloud.invitations WHERE workspace_id = %s "
                            "AND accepted_at IS NULL AND expires_at > now() ORDER BY created_at DESC", (a.workspace_id,)).fetchall()
    may = MEMBERS in a.permissions
    return {"members": people if may else [{k: p[k] for k in ("id", "name", "role")} for p in people], "invitations": waiting if may else []}


@workspace.post("/invitations", status_code=201)
def invite(body: InviteIn, tasks: BackgroundTasks, request: Request, a: Access = Depends(require(MEMBERS)), u: User = Depends(current_user),
           s: Service = Depends(service)) -> dict[str, Any]:
    if s.settings.env == "production" and not u.verified:
        raise HTTPException(403, tr("Confirmez d'abord votre adresse e-mail."))
    limit(s, f"invite:{a.workspace_id}", 50, 86400)
    token, key = security.new_token(), body.email.lower()
    with s.db.tx(user=u.id) as c:
        if c.execute("SELECT 1 FROM cloud.workspace_members m JOIN cloud.users x ON x.id = m.user_id "
                     "WHERE m.workspace_id = %s AND x.email_key = %s", (a.workspace_id, key)).fetchone():
            raise HTTPException(409, tr("Cette personne est déjà membre."))
        c.execute("DELETE FROM cloud.invitations WHERE workspace_id = %s AND email_key = %s AND accepted_at IS NULL", (a.workspace_id, key))
        if not c.execute("SELECT 1 FROM cloud.organization_members m JOIN cloud.users x ON x.id = m.user_id "
                         "WHERE m.organization_id = %s AND x.email_key = %s", (a.organization_id, key)).fetchone():
            require_room(c, a.plan, "members", a.organization_id)
        i = c.execute("INSERT INTO cloud.invitations(workspace_id, email, email_key, role, token_hash, invited_by, expires_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                      (a.workspace_id, body.email, key, body.role, security.digest(token), u.id,
                       datetime.now(timezone.utc) + timedelta(days=INVITATION_DAYS))).fetchone()
        assert i
        security_log(c, "member.invite", user=u.id, workspace=a.workspace_id, ip=client_ip(request), role=body.role)
    link = f"{s.settings.public_url}/#/invitation?token={token}"
    tasks.add_task(s.mailer.send, body.email, tr("{0} vous invite sur PRINT OS Cloud", u.name),
                   tr("{0} vous invite à rejoindre l'atelier « {1} ».\n\nOuvrez ce lien (valable {2} jours) :\n\n{3}",
                      u.name, a.workspace, INVITATION_DAYS, link))
    return {"id": i["id"], "link": link}


@workspace.delete("/invitations/{invitation_id}")
def cancel_invitation(invitation_id: str, a: Access = Depends(require(MEMBERS)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        c.execute("DELETE FROM cloud.invitations WHERE id::text = %s AND workspace_id = %s AND accepted_at IS NULL", (invitation_id, a.workspace_id))
    return {"ok": True}


@workspace.patch("/members/{user_id}")
def change_role(user_id: str, body: RoleIn, a: Access = Depends(require(MEMBERS)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        n = c.execute("UPDATE cloud.workspace_members SET role = %s WHERE workspace_id = %s AND user_id::text = %s",
                      (body.role, a.workspace_id, user_id)).rowcount
        if not n:
            raise HTTPException(404, tr("Membre introuvable (le rôle d'un administrateur de l'organisation ne se change pas ici)."))
        security_log(c, "member.role", user=u.id, workspace=a.workspace_id, member=user_id, role=body.role)
    return {"ok": True}


@workspace.delete("/members/{user_id}")
def remove_member(user_id: str, a: Access = Depends(require(READ)), u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """An administrator removes anyone; anyone may leave."""
    if user_id != u.id and MEMBERS not in a.permissions:
        raise HTTPException(403, tr("Votre rôle dans cet espace ne permet pas cette action."))
    with s.db.tx(user=u.id) as c:
        n = c.execute("DELETE FROM cloud.workspace_members WHERE workspace_id = %s AND user_id::text = %s", (a.workspace_id, user_id)).rowcount
        if not n:
            raise HTTPException(404, tr("Membre introuvable (le rôle d'un administrateur de l'organisation ne se change pas ici)."))
        # a simple member with no workspace left also leaves the organisation
        c.execute("DELETE FROM cloud.organization_members m WHERE m.organization_id = %s AND m.user_id::text = %s AND m.role = 'member' "
                  "AND NOT EXISTS (SELECT 1 FROM cloud.workspace_members x JOIN cloud.workspaces w ON w.id = x.workspace_id "
                  "WHERE x.user_id = m.user_id AND w.organization_id = m.organization_id)", (a.organization_id, user_id))
        security_log(c, "member.remove", user=u.id, workspace=a.workspace_id, member=user_id)
    return {"ok": True}


@account.post("/invitations/show")
def show_invitation(body: AcceptIn, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"token:{visitor(request)}", 60, 3600)
    with s.db.tx() as c:
        r = c.execute("SELECT i.email, i.role, w.name AS workspace, o.name AS organization FROM cloud.invitations i "
                      "JOIN cloud.workspaces w ON w.id = i.workspace_id JOIN cloud.organizations o ON o.id = w.organization_id "
                      "WHERE i.token_hash = %s AND i.accepted_at IS NULL AND i.expires_at > now()", (security.digest(body.token),)).fetchone()
    if not r:
        raise HTTPException(404, tr("Cette invitation a expiré ou a déjà servi."))
    return r


@account.post("/invitations/accept")
def accept(body: AcceptIn, request: Request, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        i = c.execute("SELECT i.id, i.email_key, i.role, i.workspace_id, w.organization_id FROM cloud.invitations i "
                      "JOIN cloud.workspaces w ON w.id = i.workspace_id WHERE i.token_hash = %s AND i.accepted_at IS NULL "
                      "AND i.expires_at > now() FOR UPDATE OF i", (security.digest(body.token),)).fetchone()
        if not i:
            raise HTTPException(404, tr("Cette invitation a expiré ou a déjà servi."))
        if i["email_key"] != u.email.lower():
            raise HTTPException(403, tr("Cette invitation est destinée à une autre adresse e-mail."))
        c.execute("INSERT INTO cloud.organization_members VALUES (%s, %s, 'member') ON CONFLICT DO NOTHING", (i["organization_id"], u.id))
        c.execute("INSERT INTO cloud.workspace_members(workspace_id, user_id, role) VALUES (%s, %s, %s) "
                  "ON CONFLICT (workspace_id, user_id) DO UPDATE SET role = excluded.role", (i["workspace_id"], u.id, i["role"]))
        c.execute("UPDATE cloud.invitations SET accepted_at = now() WHERE id = %s", (i["id"],))
        security_log(c, "member.join", user=u.id, workspace=i["workspace_id"], ip=client_ip(request), role=i["role"])
    return {"workspace_id": i["workspace_id"]}
