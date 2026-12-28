"""What protects an account beyond its password: second factor, and a change of address that its owner can undo."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import Field

from printos.core.i18n import tr

from . import factor, security
from .accounts import ConfirmedIn, EmailIn, TokenIn, _confirm_password, _M, _one_time_link, _use_link, confirm
from .context import Service, User, client_ip, visitor, current_user, limit, security_log, service

router = APIRouter()
CHANGE_HOURS, RESTORE_DAYS = 24, 7


class CodeIn(_M):
    code: str = Field(min_length=1, max_length=40)


class NewEmailIn(EmailIn, ConfirmedIn):
    pass


# ------------------------------------------------------------------ second factor

@router.post("/me/factor")
def start(body: ConfirmedIn, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, str]:
    if s.vault is None:
        raise HTTPException(409, tr("La double authentification n'est pas disponible sur ce service."))
    _confirm_password(s, u, body.password)
    with s.db.tx() as c:
        out = factor.start(s, c, u.id, u.email)
    if out is None:
        raise HTTPException(409, tr("La double authentification est déjà activée."))
    return out


@router.post("/me/factor/confirm")
def turn_on(body: CodeIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """The first code proves that the application has the secret. The sessions opened with the password alone end."""
    if not factor.check(s, u.id, body.code, confirmed=False):
        raise HTTPException(400, tr("Code incorrect. Vérifiez que l'heure du téléphone est réglée automatiquement."))
    with s.db.tx() as c:
        codes = factor.new_codes(c, u.id)
        c.execute("DELETE FROM cloud.sessions WHERE user_id = %s AND id <> %s", (u.id, u.session_id))
        security_log(c, "factor.on", user=u.id, ip=client_ip(request))
    tasks.add_task(s.mailer.send, u.email, tr("Double authentification activée"),
                   tr("Un code sera demandé à chaque connexion à votre compte PRINT OS Cloud.\n\nSi ce n'est pas vous, changez votre mot de passe tout de suite."))
    return {"codes": codes}


@router.post("/me/factor/codes")
def other_codes(body: ConfirmedIn, request: Request, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    if not confirm(s, u, body.password, body.code):
        raise HTTPException(409, tr("La double authentification n'est pas activée."))
    with s.db.tx() as c:
        codes = factor.new_codes(c, u.id)
        security_log(c, "factor.codes", user=u.id, ip=client_ip(request))
    return {"codes": codes}


@router.post("/me/factor/delete")
def turn_off(body: ConfirmedIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    if confirm(s, u, body.password, body.code):
        with s.db.tx() as c:
            factor.off(c, u.id)
            security_log(c, "factor.off", user=u.id, ip=client_ip(request))
        tasks.add_task(s.mailer.send, u.email, tr("Double authentification désactivée"),
                       tr("Votre mot de passe suffit de nouveau pour ouvrir votre compte PRINT OS Cloud.\n\nSi ce n'est pas vous, changez-le tout de suite."))
    return {"ok": True}


# ------------------------------------------------------------------ e-mail address

@router.post("/me/email")
def ask_change(body: NewEmailIn, request: Request, tasks: BackgroundTasks, u: User = Depends(current_user), s: Service = Depends(service)) -> dict[str, Any]:
    """Nothing changes before the link sent to the new address is opened."""
    limit(s, f"email:{u.id}", 5, 86400)
    confirm(s, u, body.password, body.code)
    with s.db.tx() as c:
        if c.execute("SELECT 1 FROM cloud.users WHERE email_key = %s", (body.email.lower(),)).fetchone():
            raise HTTPException(409, tr("Cette adresse ne peut pas être utilisée."))
        link = _one_time_link(s, c, u.id, "change_email", timedelta(hours=CHANGE_HOURS), body.email)
        security_log(c, "email.ask", user=u.id, ip=client_ip(request))
    tasks.add_task(s.mailer.send, body.email, tr("Confirmez votre nouvelle adresse e-mail"),
                   tr("Pour utiliser cette adresse avec votre compte PRINT OS Cloud, ouvrez ce lien (valable {0} h) :\n\n{1}\n\n"
                      "Si vous n'avez rien demandé, ignorez ce message : rien ne change.", CHANGE_HOURS, link))
    return {"ok": True}


@router.post("/auth/email")
def change(body: TokenIn, request: Request, tasks: BackgroundTasks, s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"token:{visitor(request)}", 20, 3600)
    try:
        with s.db.tx() as c:
            t = _use_link(c, body.token, "change_email")
            old = c.execute("SELECT email, email_verified_at FROM cloud.users WHERE id = %s FOR UPDATE", (t["user_id"],)).fetchone()
            assert old
            c.execute("UPDATE cloud.users SET email = %s, email_key = %s, email_verified_at = now() WHERE id = %s", (t["email"], t["email"].lower(), t["user_id"]))
            # links already sent to the former address no longer open anything, except the ones that give it back
            c.execute("DELETE FROM cloud.user_tokens WHERE user_id = %s AND purpose <> 'restore_email'", (t["user_id"],))
            # an address never confirmed may be a typing mistake, and belong to someone else
            link = old["email_verified_at"] and _one_time_link(s, c, t["user_id"], "restore_email", timedelta(days=RESTORE_DAYS), old["email"])
            security_log(c, "email.change", user=t["user_id"], ip=client_ip(request))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, tr("Cette adresse ne peut pas être utilisée.")) from None
    if link:
        tasks.add_task(s.mailer.send, old["email"], tr("L'adresse de votre compte a changé"),
                       tr("Votre compte PRINT OS Cloud utilise maintenant une autre adresse e-mail.\n\nSi ce n'est pas vous, ouvrez ce lien (valable {0} jours) : "
                          "il rend cette adresse au compte, ferme toutes les sessions et vous fait choisir un nouveau mot de passe.\n\n{1}", RESTORE_DAYS, link))
    return {"ok": True}


@router.post("/auth/restore")
def restore(body: TokenIn, request: Request, s: Service = Depends(service)) -> dict[str, Any]:
    """For whoever lost their account: what was changed since goes, and the password known by someone else with it."""
    limit(s, f"token:{visitor(request)}", 20, 3600)
    unusable = security.hash_password(security.new_token())
    try:
        with s.db.tx() as c:
            t = _use_link(c, body.token, "restore_email")
            c.execute("UPDATE cloud.users SET email = %s, email_key = %s, email_verified_at = now(), password_hash = %s WHERE id = %s",
                      (t["email"], t["email"].lower(), unusable, t["user_id"]))
            c.execute("DELETE FROM cloud.sessions WHERE user_id = %s", (t["user_id"],))
            # an older link of this kind stays: the first owner's, when the address changed twice
            c.execute("DELETE FROM cloud.user_tokens WHERE user_id = %s AND (purpose <> 'restore_email' OR created_at >= %s)", (t["user_id"], t["created_at"]))
            if c.execute("SELECT 1 FROM cloud.user_factors WHERE user_id = %s AND confirmed_at > %s", (t["user_id"], t["created_at"])).fetchone():
                factor.off(c, t["user_id"])                 # turned on by the other person, after the change
            token = _one_time_link(s, c, t["user_id"], "reset_password", timedelta(minutes=30)).split("token=")[1]
            security_log(c, "email.restore", user=t["user_id"], ip=client_ip(request))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, tr("Cette adresse sert maintenant à un autre compte.")) from None
    return {"reset": token}
