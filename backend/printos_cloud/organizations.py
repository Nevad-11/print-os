"""Organisations: who owns them, who pays, what is asked of their members. A workspace is in workspaces.py."""
from __future__ import annotations

from typing import Any, Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import Field

from printos.core import tenancy
from printos.core.i18n import tr

from .access import ORG_PEOPLE, ORG_ROLES, ORG_SECURITY, WITHOUT_FACTOR
from .accounts import ConfirmedIn, _M, confirm
from .context import Service, User, client_ip, current_user, limit, security_log, service
from .entitlements import require_new_organization

router = APIRouter()
_WHOLE = ("owner", "admin")                       # administrators of every workspace, without being listed in any


class OrganizationIn(_M):
    name: str = Field(min_length=1, max_length=120)


class FactorIn(ConfirmedIn):
    required: bool


class PersonIn(ConfirmedIn):
    role: Literal["owner", "admin", "billing", "member"]


def _mine(c: psycopg.Connection[Any], organization_id: str, u: User, permission: str, lock: bool = False) -> dict[str, Any]:
    """An organisation of someone else does not exist; a member without the right is told so. `lock`: two owners who change
    the same organisation wait for each other, so that one always stays."""
    if lock:                                     # apart: what comes next then sees what the other one did
        c.execute("SELECT 1 FROM cloud.organizations WHERE id::text = %s FOR UPDATE", (organization_id,))
    o = c.execute("SELECT o.id, o.name, o.factor_required, om.role, " + WITHOUT_FACTOR + " AS locked FROM cloud.organization_members om "
                  "JOIN cloud.organizations o ON o.id = om.organization_id WHERE o.id::text = %s AND om.user_id = %s", (organization_id, u.id)).fetchone()
    if not o:
        raise HTTPException(404, tr("Organisation introuvable"))
    if permission not in ORG_ROLES[o["role"]]:
        raise HTTPException(403, tr("Seul le propriétaire de l'organisation peut le décider."))
    return o


def _not_locked(o: dict[str, Any]) -> None:
    if o["locked"]:
        raise HTTPException(403, tr("« {0} » demande la double authentification : activez-la d'abord.", o["name"]))


@router.post("/organizations", status_code=201)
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


@router.patch("/organizations/{organization_id}")
def rename(organization_id: str, body: OrganizationIn, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        o = _mine(c, organization_id, u, ORG_PEOPLE)
        _not_locked(o)
        c.execute("UPDATE cloud.organizations SET name = %s WHERE id = %s", (body.name, o["id"]))
        security_log(c, "organization.rename", user=u.id, organization=o["id"])
    return {"ok": True}


# ------------------------------------------------------------------ people

@router.get("/organizations/{organization_id}/members")
def people(organization_id: str, u: User = Depends(current_user), s: Service = Depends(service)) -> list[dict[str, Any]]:
    with s.db.tx(user=u.id) as c:
        o = _mine(c, organization_id, u, ORG_PEOPLE)
        _not_locked(o)
        return c.execute("SELECT u.id, u.name, u.email, om.role, (SELECT count(*) FROM cloud.workspace_members wm JOIN cloud.workspaces w ON w.id = wm.workspace_id "
                         "WHERE wm.user_id = u.id AND w.organization_id = om.organization_id) AS workspaces "
                         "FROM cloud.organization_members om JOIN cloud.users u ON u.id = om.user_id WHERE om.organization_id = %s "
                         "ORDER BY array_position(ARRAY['owner','admin','billing','member'], om.role), u.name", (o["id"],)).fetchall()


def _target(c: psycopg.Connection[Any], o: dict[str, Any], user_id: str, stays_owner: bool) -> dict[str, Any]:
    p = c.execute("SELECT u.id, u.email, u.name, u.lang, om.role FROM cloud.organization_members om JOIN cloud.users u ON u.id = om.user_id "
                  "WHERE om.organization_id = %s AND u.id::text = %s", (o["id"], user_id)).fetchone()
    if not p:
        raise HTTPException(404, tr("Membre introuvable"))
    if p["role"] == "owner" and not stays_owner and not c.execute(
            "SELECT 1 FROM cloud.organization_members WHERE organization_id = %s AND role = 'owner' AND user_id <> %s", (o["id"], p["id"])).fetchone():
        raise HTTPException(409, tr("« {0} » doit garder au moins un propriétaire : nommez-en un autre d'abord.", o["name"]))
    return p


def _tell(s: Service, tasks: BackgroundTasks, c: psycopg.Connection[Any], o: dict[str, Any], p: dict[str, Any], by: User, role: str | None) -> None:
    """The person concerned, and the owners when it is about one of them: an organisation is not taken in silence."""
    told = {p["email"]: p["lang"]}
    if "owner" in (p["role"], role):
        told |= {x["email"]: x["lang"] for x in c.execute("SELECT u.email, u.lang FROM cloud.organization_members om JOIN cloud.users u ON u.id = om.user_id "
                                                         "WHERE om.organization_id = %s AND om.role = 'owner'", (o["id"],))}
    for email, lang in told.items():
        with tenancy.use_language(lang):
            names = {"owner": tr("propriétaire"), "admin": tr("administration"), "billing": tr("facturation"), "member": tr("membre")}
            text = tr("{0} a changé le rôle de {1} dans « {2} » : {3} → {4}.", by.name, p["name"], o["name"], names[p["role"]], names[role]) if role else \
                tr("{0} a retiré {1} de « {2} ».", by.name, p["name"], o["name"])
            tasks.add_task(s.mailer.send, email, tr("Changement dans « {0} »", o["name"]), text + "\n\n" + tr("Si ce n'est pas attendu, voyez-le avec les propriétaires de l'organisation."))


@router.patch("/organizations/{organization_id}/members/{user_id}")
def change_role(organization_id: str, user_id: str, body: PersonIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user),
                s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:                # refused before the password is asked for nothing
        _not_locked(_mine(c, organization_id, u, ORG_PEOPLE))
    confirm(s, u, body.password, body.code)
    with s.db.tx(user=u.id) as c:
        o = _mine(c, organization_id, u, ORG_PEOPLE, lock=True)
        p = _target(c, o, user_id, stays_owner=body.role == "owner")
        if p["role"] == body.role:
            return {"ok": True}
        if p["role"] in _WHOLE and body.role not in _WHOLE:
            # every workspace was open to them: those that did not list them go on, to be read only
            c.execute("INSERT INTO cloud.workspace_members(workspace_id, user_id, role) SELECT id, %s, 'viewer' FROM cloud.workspaces WHERE organization_id = %s "
                      "ON CONFLICT DO NOTHING", (p["id"], o["id"]))
        c.execute("UPDATE cloud.organization_members SET role = %s WHERE organization_id = %s AND user_id = %s", (body.role, o["id"], p["id"]))
        security_log(c, "organization.role", user=u.id, organization=o["id"], ip=client_ip(request), member=p["id"], role=body.role)
        _tell(s, tasks, c, o, p, u, body.role)
    return {"ok": True}


@router.post("/organizations/{organization_id}/members/{user_id}/remove")
def remove(organization_id: str, user_id: str, body: ConfirmedIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user),
           s: Service = Depends(service)) -> dict[str, Any]:
    """Out of the organisation and of all its workspaces. An owner may leave, not the last one."""
    with s.db.tx(user=u.id) as c:
        _not_locked(_mine(c, organization_id, u, ORG_PEOPLE))
    confirm(s, u, body.password, body.code)
    with s.db.tx(user=u.id) as c:
        o = _mine(c, organization_id, u, ORG_PEOPLE, lock=True)
        p = _target(c, o, user_id, stays_owner=False)
        c.execute("DELETE FROM cloud.organization_members WHERE organization_id = %s AND user_id = %s", (o["id"], p["id"]))
        c.execute("DELETE FROM cloud.workspace_members wm USING cloud.workspaces w WHERE w.id = wm.workspace_id AND w.organization_id = %s AND wm.user_id = %s", (o["id"], p["id"]))
        security_log(c, "organization.remove", user=u.id, organization=o["id"], ip=client_ip(request), member=p["id"])
        _tell(s, tasks, c, o, p, u, None)
    return {"ok": True}


# ------------------------------------------------------------------ what is asked of everybody

@router.put("/organizations/{organization_id}/second-factor")
def require_factor(organization_id: str, body: FactorIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user),
                   s: Service = Depends(service)) -> dict[str, Any]:
    """Asked of every member, the owner first: nobody can close the door on themself."""
    with s.db.tx(user=u.id) as c:
        o = _mine(c, organization_id, u, ORG_SECURITY)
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
