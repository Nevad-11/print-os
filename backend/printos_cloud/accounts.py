"""Accounts: sign-up, sign-in, sessions, password, e-mail check, personal data (export, deletion)."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from printos.core.i18n import get_lang, tr

from . import factor, security
from .access import ORG_BILLING, ORG_ROLES, access_to, workspaces_of
from .context import Service, User, client_ip, visitor, current_user, limit, security_log, service
from .entitlements import RUNNING

log = logging.getLogger("printos.cloud.accounts")
router = APIRouter()
_EMAIL = re.compile(r"[^@\s,;<>\"]{1,64}@[^@\s,;<>\"]+\.[^@\s,;<>\".]{2,}")
VERIFY_HOURS, RESET_MINUTES = 48, 30


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


def clean_email(v: str) -> str:
    v = v.strip()
    if len(v) > 254 or not _EMAIL.fullmatch(v):
        raise ValueError(tr("Adresse e-mail invalide"))
    return v


def check_new_password(v: str) -> str:
    if len(v) < security.PASSWORD_MIN:
        raise ValueError(tr("Mot de passe trop court : {0} caractères au moins.", security.PASSWORD_MIN))
    return v


def refuse_known(s: Service, password: str, *about: str) -> None:
    """A password that attackers try first: the person's own name or address, or one already in a public leak."""
    if password.strip().casefold() in {x.casefold() for a in about for x in (a, a.split("@")[0])}:
        raise HTTPException(422, tr("Ce mot de passe est trop facile à deviner : choisissez-en un autre."))
    if s.settings.leaked_passwords and security.leaked(password, s.settings.leaked_passwords):
        raise HTTPException(422, tr("Ce mot de passe figure dans une fuite de données publique : choisissez-en un autre, et changez-le partout où il sert."))


class SignupIn(_M):
    email: str
    password: str = Field(max_length=200)
    name: str = Field(min_length=1, max_length=120)
    invitation: str | None = Field(default=None, max_length=100)

    _email = field_validator("email")(clean_email)
    _password = field_validator("password")(check_new_password)


class LoginIn(_M):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    code: str = Field(default="", max_length=40)


class EmailIn(_M):
    email: str
    _email = field_validator("email")(clean_email)


class TokenIn(_M):
    token: str = Field(max_length=100)


class ResetIn(TokenIn):
    password: str = Field(max_length=200)
    _password = field_validator("password")(check_new_password)


class PasswordIn(_M):
    current: str = Field(max_length=200)
    password: str = Field(max_length=200)
    _password = field_validator("password")(check_new_password)


class ProfileIn(_M):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    lang: Literal["fr", "en", "es"] | None = None


class ConfirmedIn(_M):
    password: str = Field(max_length=200)
    code: str = Field(default="", max_length=40)


# ------------------------------------------------------------------ sessions

def open_session(s: Service, c: psycopg.Connection[Any], user_id: str, request: Request, response: Response) -> None:
    token = security.new_token()
    ends = datetime.now(timezone.utc) + timedelta(days=s.settings.session_days)
    c.execute("INSERT INTO cloud.sessions(user_id, token_hash, user_agent, expires_at) VALUES (%s, %s, %s, %s)",
              (user_id, security.digest(token), (request.headers.get("user-agent") or "")[:300], ends))
    response.set_cookie(s.settings.cookie_name, token, max_age=s.settings.session_days * 86400, path="/",
                        httponly=True, secure=s.settings.secure, samesite="lax")


def close_cookie(s: Service, response: Response) -> None:
    response.delete_cookie(s.settings.cookie_name, path="/", httponly=True, secure=s.settings.secure, samesite="lax")


def user_of(s: Service, token: str | None) -> User | None:
    if not token or len(token) > 100:
        return None
    with s.db.tx() as c:
        r = c.execute("SELECT u.id, u.email, u.name, u.lang, u.email_verified_at, x.id AS session_id, "
                      "x.last_seen_at < now() - interval '5 minutes' AS stale "
                      "FROM cloud.sessions x JOIN cloud.users u ON u.id = x.user_id "
                      "WHERE x.token_hash = %s AND x.expires_at > now() AND u.disabled_at IS NULL",
                      (security.digest(token),)).fetchone()
        if r and r["stale"]:
            c.execute("UPDATE cloud.sessions SET last_seen_at = now() WHERE id = %s", (r["session_id"],))
    return User(r["id"], r["email"], r["name"], r["lang"], r["email_verified_at"] is not None, r["session_id"]) if r else None


def still_allowed(s: Service, token: str | None, workspace_id: str, permission: str) -> bool:
    """For what stays open after the request was accepted: signed out, removed from the workspace, other role."""
    u = user_of(s, token)
    if u is None:
        return False
    with s.db.tx(user=u.id) as c:
        a = access_to(c, u.id, workspace_id, s.plans)
    return a is not None and permission in a.permissions


def one_time_link(s: Service, c: psycopg.Connection[Any], user_id: str, purpose: str, lasts: timedelta, email: str | None = None, page: str | None = None) -> str:
    token = security.new_token()
    if purpose != "restore_email":                # each of those gives back a different address
        c.execute("DELETE FROM cloud.user_tokens WHERE user_id = %s AND purpose = %s", (user_id, purpose))
    c.execute("INSERT INTO cloud.user_tokens(token_hash, user_id, purpose, expires_at, email) VALUES (%s, %s, %s, %s, %s)",
              (security.digest(token), user_id, purpose, datetime.now(timezone.utc) + lasts, email))
    page = page or {"verify_email": "verify", "reset_password": "reset", "change_email": "email", "restore_email": "restore"}[purpose]
    return f"{s.settings.public_url}/#/{page}?token={token}"          # after "#": never sent to a server log


def _use_link(c: psycopg.Connection[Any], token: str, purpose: str) -> dict[str, Any]:
    r = c.execute("DELETE FROM cloud.user_tokens WHERE token_hash = %s AND purpose = %s RETURNING user_id, email, created_at, "
                  "expires_at > now() AS valid", (security.digest(token), purpose)).fetchone()
    if not r or not r["valid"]:
        raise HTTPException(400, tr("Ce lien a expiré ou a déjà servi."))
    return r


def _send_verification(s: Service, c: psycopg.Connection[Any], user_id: str, email: str, tasks: BackgroundTasks) -> None:
    link = one_time_link(s, c, user_id, "verify_email", timedelta(hours=VERIFY_HOURS))
    tasks.add_task(s.mailer.send, email, tr("Confirmez votre adresse e-mail"),
                   tr("Pour confirmer cette adresse sur PRINT OS Cloud, ouvrez ce lien (valable {0} h) :\n\n{1}\n\n"
                      "Si vous n'avez pas créé de compte, ignorez ce message.", VERIFY_HOURS, link))


@router.get("/auth/config")
def auth_config(s: Service = Depends(service)) -> dict[str, Any]:
    return {"signup": s.settings.signup, "password_min": security.PASSWORD_MIN,
            "development": s.settings.env == "development", "second_factor": s.vault is not None, "links": s.settings.links, "billing": s.billing is not None}


@router.post("/auth/signup", status_code=201)
def signup(body: SignupIn, request: Request, response: Response, tasks: BackgroundTasks, s: Service = Depends(service)) -> dict[str, Any]:
    ip = client_ip(request)
    limit(s, f"signup:{visitor(request)}", 10, 3600)
    if s.settings.signup == "closed":
        raise HTTPException(403, tr("Les inscriptions sont fermées."))
    if s.settings.signup == "invite":
        with s.db.tx() as c:
            ok = c.execute("SELECT 1 FROM cloud.invitations WHERE token_hash = %(t)s AND email_key = %(e)s AND accepted_at IS NULL AND expires_at > now() "
                           "UNION ALL SELECT 1 FROM cloud.welcomes WHERE token_hash = %(t)s AND email_key = %(e)s AND expires_at > now()",
                           {"t": security.digest(body.invitation or ""), "e": body.email.lower()}).fetchone()
        if not ok:
            raise HTTPException(403, tr("Une invitation envoyée à cette adresse est nécessaire pour créer un compte."))
    refuse_known(s, body.password, body.email, body.name)
    hashed = security.hash_password(body.password)
    try:
        with s.db.tx() as c:
            u = c.execute("INSERT INTO cloud.users(email, email_key, name, password_hash, lang) VALUES (%s, %s, %s, %s, %s) "
                          "RETURNING id", (body.email, body.email.lower(), body.name, hashed, get_lang())).fetchone()
            assert u
            # everyone has a personal organisation; professional ones are created separately
            org = c.execute("INSERT INTO cloud.organizations(name, kind) VALUES (%s, 'personal') RETURNING id", (body.name,)).fetchone()
            assert org
            c.execute("INSERT INTO cloud.organization_members VALUES (%s, %s, 'owner')", (org["id"], u["id"]))
            c.execute("INSERT INTO cloud.subscriptions(organization_id, plan, status) VALUES (%s, %s, 'active')",
                      (org["id"], s.plans.default.key))
            security_log(c, "account.create", user=u["id"], ip=ip)
            c.execute("DELETE FROM cloud.welcomes WHERE email_key = %s", (body.email.lower(),))
            _send_verification(s, c, u["id"], body.email, tasks)
            open_session(s, c, u["id"], request, response)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, tr("Inscription impossible avec cette adresse : connectez-vous ou réinitialisez le mot de passe.")) from None
    return {"ok": True}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, s: Service = Depends(service)) -> dict[str, Any]:
    ip, key = client_ip(request), body.email.strip().lower()
    who, account = visitor(request), security.digest(key)
    limit(s, f"login:{who}", 30, 600)
    limit(s, f"login:{security.digest(f'{account} {who}')}", 10, 600)
    limit(s, f"login:{account}", 200, 3600)                    # from everywhere: high, or anybody could keep someone out of their account
    with s.db.tx() as c:
        u = c.execute("SELECT id, password_hash, disabled_at FROM cloud.users WHERE email_key = %s", (key,)).fetchone()
    ok = security.check_password(body.password, u["password_hash"] if u else None)
    if ok and u and not u["disabled_at"]:                      # said only to whoever knows the password
        with s.db.tx() as c:
            second = factor.state(c, u["id"])["on"]
        if second and not body.code.strip():
            return {"ok": False, "second_factor": True}
        if second and not factor.check(s, u["id"], body.code):
            with s.db.tx() as c:
                security_log(c, "login.refused", user=u["id"], ip=ip, factor=True)
            raise HTTPException(401, tr("Code incorrect, expiré ou déjà utilisé."))
    with s.db.tx() as c:
        if not ok or not u or u["disabled_at"]:
            security_log(c, "login.refused", user=u["id"] if u else None, ip=ip)
        else:
            c.execute("DELETE FROM cloud.sessions WHERE user_id = %s AND expires_at < now()", (u["id"],))
            open_session(s, c, u["id"], request, response)
            security_log(c, "login", user=u["id"], ip=ip)
            return {"ok": True}
    raise HTTPException(401, tr("Adresse ou mot de passe incorrect."))


@router.post("/auth/logout")
def logout(request: Request, response: Response, s: Service = Depends(service)) -> dict[str, Any]:
    token = request.cookies.get(s.settings.cookie_name)
    if token:
        with s.db.tx() as c:
            c.execute("DELETE FROM cloud.sessions WHERE token_hash = %s", (security.digest(token),))
    close_cookie(s, response)
    return {"ok": True}


@router.post("/auth/forgot")
def forgot(body: EmailIn, request: Request, tasks: BackgroundTasks, s: Service = Depends(service)) -> dict[str, Any]:
    """Same answer whether the account exists or not."""
    limit(s, f"forgot:{visitor(request)}", 10, 3600)
    limit(s, f"forgot:{security.digest(body.email.lower())}", 3, 3600)
    with s.db.tx() as c:
        u = c.execute("SELECT id, email FROM cloud.users WHERE email_key = %s AND disabled_at IS NULL", (body.email.lower(),)).fetchone()
        if u:
            link = one_time_link(s, c, u["id"], "reset_password", timedelta(minutes=RESET_MINUTES))
            tasks.add_task(s.mailer.send, u["email"], tr("Nouveau mot de passe PRINT OS Cloud"),
                           tr("Pour choisir un nouveau mot de passe, ouvrez ce lien (valable {0} min) :\n\n{1}\n\n"
                              "Si vous n'avez rien demandé, ignorez ce message : rien ne change.", RESET_MINUTES, link))
    return {"ok": True}


@router.post("/auth/reset")
def reset(body: ResetIn, request: Request, tasks: BackgroundTasks, s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"token:{visitor(request)}", 20, 3600)
    refuse_known(s, body.password)
    hashed = security.hash_password(body.password)
    with s.db.tx() as c:
        uid = _use_link(c, body.token, "reset_password")["user_id"]
        # the link was received at this address: it is also verified. Every open session ends.
        c.execute("UPDATE cloud.users SET password_hash = %s, email_verified_at = coalesce(email_verified_at, now()) WHERE id = %s",
                  (hashed, uid))
        c.execute("DELETE FROM cloud.sessions WHERE user_id = %s", (uid,))
        security_log(c, "password.reset", user=uid, ip=client_ip(request))
        email = c.execute("SELECT email FROM cloud.users WHERE id = %s", (uid,)).fetchone()["email"]  # type: ignore[index]
    _tell_changed(s, tasks, email)
    return {"ok": True}


def _tell_changed(s: Service, tasks: BackgroundTasks, email: str) -> None:
    tasks.add_task(s.mailer.send, email, tr("Mot de passe changé"),
                   tr("Le mot de passe de votre compte PRINT OS Cloud vient de changer, et les autres sessions sont fermées.\n\n"
                      "Si ce n'est pas vous, choisissez-en un nouveau avec « Mot de passe oublié ? » : {0}", s.settings.public_url))


@router.post("/auth/verify")
def verify(body: TokenIn, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"token:{visitor(request)}", 20, 3600)
    with s.db.tx() as c:
        uid = _use_link(c, body.token, "verify_email")["user_id"]
        c.execute("UPDATE cloud.users SET email_verified_at = now() WHERE id = %s", (uid,))
        security_log(c, "email.verified", user=uid)
    return {"ok": True}


# ------------------------------------------------------------------ my account

@router.get("/me")
def me(u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        spaces, second = workspaces_of(c, u.id, s.plans), factor.state(c, u.id) | {"available": s.vault is not None}
        orgs = c.execute("SELECT o.id, o.name, o.kind, o.factor_required, m.role, x.plan, x.status, x.provider_status, "
                         "(SELECT count(*) FROM cloud.workspaces w WHERE w.organization_id = o.id) AS workspaces "
                         "FROM cloud.organization_members m JOIN cloud.organizations o ON o.id = m.organization_id "
                         "LEFT JOIN cloud.subscriptions x ON x.organization_id = o.id WHERE m.user_id = %s ORDER BY o.name", (u.id,)).fetchall()
    return {"user": {"id": u.id, "email": u.email, "name": u.name, "lang": u.lang, "verified": u.verified, "second_factor": second},
            "organizations": [{"id": o["id"], "name": o["name"], "kind": o["kind"], "role": o["role"], "workspaces": o["workspaces"], "factor_required": o["factor_required"],
                               "permissions": sorted(ORG_ROLES[o["role"]]), "plan": s.plans.of(o["plan"], o["status"]).public(),
                               "subscription": o["provider_status"] if s.billing and ORG_BILLING in ORG_ROLES[o["role"]] and o["provider_status"] in RUNNING else None} for o in orgs],
            "billing": s.billing is not None,
            "workspaces": [a.public() for a in spaces]}


@router.patch("/me")
def update_me(body: ProfileIn, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx(user=u.id) as c:
        c.execute("UPDATE cloud.users SET name = coalesce(%s, name), lang = coalesce(%s, lang) WHERE id = %s", (body.name, body.lang, u.id))
    return {"ok": True}


@router.post("/me/verification")
def resend(tasks: BackgroundTasks, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"verify:{u.id}", 3, 3600)
    if not u.verified:
        with s.db.tx() as c:
            _send_verification(s, c, u.id, u.email, tasks)
    return {"ok": True}


def _confirm_password(s: Service, u: User, password: str) -> None:
    limit(s, f"password:{u.id}", 10, 600)
    with s.db.tx() as c:
        r = c.execute("SELECT password_hash FROM cloud.users WHERE id = %s", (u.id,)).fetchone()
    if not security.check_password(password, r["password_hash"] if r else None):
        raise HTTPException(403, tr("Mot de passe actuel incorrect."))


def confirm(s: Service, u: User, password: str, code: str) -> bool:
    """The password, and the second factor when there is one. Returns whether there is one."""
    _confirm_password(s, u, password)
    with s.db.tx() as c:
        on = factor.state(c, u.id)["on"]
    if on and not factor.check(s, u.id, code):
        raise HTTPException(403, tr("Code incorrect, expiré ou déjà utilisé."))
    return on


@router.post("/me/password")
def change_password(body: PasswordIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    _confirm_password(s, u, body.current)
    refuse_known(s, body.password, u.email, u.name)
    hashed = security.hash_password(body.password)
    with s.db.tx() as c:
        c.execute("UPDATE cloud.users SET password_hash = %s WHERE id = %s", (hashed, u.id))
        c.execute("DELETE FROM cloud.sessions WHERE user_id = %s AND id <> %s", (u.id, u.session_id))
        security_log(c, "password.change", user=u.id, ip=client_ip(request))
    _tell_changed(s, tasks, u.email)
    return {"ok": True}


@router.get("/me/sessions")
def sessions(u: User = Depends(current_user), s: Service = Depends(service)) -> list[dict[str, Any]]:
    with s.db.tx() as c:
        rows = c.execute("SELECT id, user_agent, created_at, last_seen_at FROM cloud.sessions WHERE user_id = %s AND expires_at > now() "
                         "ORDER BY last_seen_at DESC", (u.id,)).fetchall()
    return [r | {"current": r["id"] == u.session_id} for r in rows]


@router.delete("/me/sessions/{session_id}")
def close_session(session_id: str, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    with s.db.tx() as c:
        c.execute("DELETE FROM cloud.sessions WHERE id::text = %s AND user_id = %s", (session_id, u.id))
        security_log(c, "session.close", user=u.id)
    return {"ok": True}


@router.get("/me/export")
def export_me(u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Personal data of the account, and the conversations with the assistant, which nobody else can export. The rest of
    a workspace is exported from the workspace."""
    with s.db.tx(user=u.id) as c:
        mine = [a for a in workspaces_of(c, u.id, s.plans) if not a.locked]
    talks = []
    for a in mine:
        with s.db.tx(workspace=a.workspace_id, user=u.id) as c:
            for t in c.execute("SELECT id, title, created_at FROM workshop.conversations ORDER BY id").fetchall():
                said = c.execute("SELECT role, content, created_at FROM workshop.messages WHERE conversation_id = %s ORDER BY id", (t.pop("id"),)).fetchall()
                talks.append({"workspace": a.workspace, **t, "messages": said})
    with s.db.tx(user=u.id) as c:
        one = lambda sql: c.execute(sql, (u.id,)).fetchall()  # noqa: E731
        return {"assistant": talks, "account": one("SELECT email, name, lang, email_verified_at, created_at FROM cloud.users WHERE id = %s")[0],
                "organizations": one("SELECT o.name, o.kind, m.role, m.created_at FROM cloud.organization_members m "
                                     "JOIN cloud.organizations o ON o.id = m.organization_id WHERE m.user_id = %s"),
                "workspaces": one("SELECT w.name, m.role, m.created_at FROM cloud.workspace_members m "
                                  "JOIN cloud.workspaces w ON w.id = m.workspace_id WHERE m.user_id = %s"),
                "emails_refused": one("SELECT w.name, r.created_at FROM cloud.email_refusals r JOIN cloud.workspaces w ON w.id = r.workspace_id WHERE r.user_id = %s"),
                "second_factor_since": one("SELECT confirmed_at FROM cloud.user_factors WHERE user_id = %s AND confirmed_at IS NOT NULL"),
                "devices_told": one("SELECT w.name, d.alerts_only, d.created_at FROM cloud.push_devices d JOIN cloud.workspaces w ON w.id = d.workspace_id WHERE d.user_id = %s"),
                "contracts_ended": one("SELECT kind, plan, name, email, subscription, asked_at, ends_at FROM cloud.contract_ends WHERE user_id = %s"),
                "sessions": one("SELECT user_agent, created_at, last_seen_at FROM cloud.sessions WHERE user_id = %s"),
                "security_log": one("SELECT at, action, ip FROM cloud.security_log WHERE user_id = %s ORDER BY at DESC LIMIT 5000")}


def _end_subscriptions(s: Service, u: User) -> None:
    with s.db.tx(user=u.id) as c:
        paid = c.execute(
            "SELECT m.organization_id, x.provider_status FROM cloud.organization_members m JOIN cloud.subscriptions x ON x.organization_id = m.organization_id "
            "WHERE m.user_id = %(u)s AND m.role = 'owner' AND x.provider_customer IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM cloud.organization_members o WHERE o.organization_id = m.organization_id AND o.user_id <> %(u)s)", {"u": u.id}).fetchall()
    from .billing import StripeError
    from .contracts import finish
    if s.billing is None and not any(r["provider_status"] in RUNNING for r in paid):
        return
    try:
        if s.billing is None:
            raise StripeError(None, "payments are turned off")
        for r in paid:
            finish(s, s.billing, r["organization_id"])
            s.billing.end(r["organization_id"])
    except StripeError as e:
        log.error("account not deleted, its subscription is still running: %s", e)
        raise HTTPException(503, tr("Votre abonnement n'a pas pu être résilié : le compte n'est pas supprimé. Réessayez dans un instant.")) from None


@router.post("/me/delete")
def delete_me(body: ConfirmedIn, request: Request, response: Response, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Deletes the account, and the organisations nobody else belongs to with everything in them. Their subscriptions end first."""
    confirm(s, u, body.password, body.code)
    _end_subscriptions(s, u)
    with s.db.tx(user=u.id) as c:
        # two owners who leave at the same moment wait for each other: the second one is then the last
        c.execute("SELECT 1 FROM cloud.organizations o WHERE o.id IN (SELECT organization_id FROM cloud.organization_members WHERE user_id = %s AND role = 'owner') "
                  "ORDER BY o.id FOR UPDATE", (u.id,))
        shared = c.execute("SELECT o.name FROM cloud.organization_members m JOIN cloud.organizations o ON o.id = m.organization_id "
                           "WHERE m.user_id = %(u)s AND m.role = 'owner' "
                           "AND EXISTS (SELECT 1 FROM cloud.organization_members x WHERE x.organization_id = o.id AND x.user_id <> %(u)s) "
                           "AND NOT EXISTS (SELECT 1 FROM cloud.organization_members x WHERE x.organization_id = o.id AND x.user_id <> %(u)s "
                           "AND x.role = 'owner')", {"u": u.id}).fetchall()
        if shared:
            raise HTTPException(409, tr("Vous êtes seul propriétaire de « {0} », que d'autres personnes utilisent : nommez un autre propriétaire "
                                        "ou retirez ses membres d'abord.", shared[0]["name"]))
        gone = [r["id"] for r in c.execute(
            "SELECT w.id FROM cloud.workspaces w WHERE w.organization_id IN (SELECT organization_id FROM cloud.organization_members "
            "WHERE user_id = %(u)s AND role = 'owner') AND NOT EXISTS (SELECT 1 FROM cloud.organization_members x "
            "WHERE x.organization_id = w.organization_id AND x.user_id <> %(u)s)", {"u": u.id})]
        c.execute("DELETE FROM cloud.organizations o WHERE EXISTS (SELECT 1 FROM cloud.organization_members m WHERE m.organization_id = o.id "
                  "AND m.user_id = %(u)s AND m.role = 'owner') AND NOT EXISTS (SELECT 1 FROM cloud.organization_members x "
                  "WHERE x.organization_id = o.id AND x.user_id <> %(u)s)", {"u": u.id})
        c.execute("DELETE FROM cloud.users WHERE id = %s", (u.id,))
        security_log(c, "account.delete", user=u.id, ip=client_ip(request))
    for ws in gone:
        s.hub.workspace_deleted(ws)
    close_cookie(s, response)
    return {"ok": True}
