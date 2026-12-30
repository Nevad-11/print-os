"""Ending a paid contract without looking for how: termination (kept until the end of the period paid) and withdrawal
(during the first days, everything refunded). Asked for by someone signed in, or with a link sent to the address of the
account, so that a lost password keeps nobody in a contract.

What is asked is written down first, with its time, and acknowledged by e-mail; Stripe is told next, again and again if it
does not answer. The rules this follows, and what a lawyer must still confirm: docs/saas/billing.md.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import Field, field_validator

from printos.core import tenancy
from printos.core.i18n import get_lang, tr

from . import security
from .access import ORG_BILLING, ORG_ROLES
from .accounts import _M, clean_email, one_time_link
from .billing import _UNIT, Billing, StripeError, _billing, _when, withdraw_until
from .context import Service, client_ip, limit, security_log, service, visitor
from .entitlements import RUNNING

log = logging.getLogger("printos.cloud.contracts")
router = APIRouter()

LINK_MINUTES = 60
LONG_PERIOD = timedelta(days=100)               # a year paid at once: its renewal is announced
RENEWAL_NOTICE = timedelta(days=60)             # between three months and one month before


def _day(at: datetime, hour: bool = False) -> str:
    text = at.astimezone(timezone.utc).strftime("%Y-%m-%d" if get_lang() == "en" else "%d/%m/%Y")
    return tr("{0} à {1} (UTC)", text, at.astimezone(timezone.utc).strftime("%H:%M")) if hour else text


def _money(amount: int, currency: str) -> str:
    unit = _UNIT.get(currency, 100)
    text = f"{amount / unit:.{len(str(unit)) - 1}f}"
    return f"{text if get_lang() == 'en' else text.replace('.', ',')} {currency.upper()}"


# ------------------------------------------------------------------ what is asked

class _Token(_M):
    token: str | None = Field(default=None, max_length=100)


class LinkIn(_M):
    email: str
    kind: Literal["termination", "withdrawal"] = "termination"
    _email = field_validator("email")(clean_email)


class EndIn(_Token):
    kind: Literal["termination", "withdrawal"]
    name: str = Field(min_length=1, max_length=120)
    email: str
    _email = field_validator("email")(clean_email)

    @field_validator("name")
    @classmethod
    def _one_line(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(tr("Indiquez votre nom."))
        return " ".join(v.split())


def _person(s: Service, request: Request, token: str | None) -> dict[str, Any]:
    """Whoever is signed in, or holds the link sent to the address of the account."""
    if not token:
        u = getattr(request.state, "user", None)
        if u is None:
            raise HTTPException(401, tr("Connectez-vous pour continuer."))
        return {"id": u.id, "email": u.email, "name": u.name}
    with s.db.tx() as c:
        r = c.execute("SELECT u.id, u.email, u.name FROM cloud.user_tokens t JOIN cloud.users u ON u.id = t.user_id WHERE t.token_hash = %s "
                      "AND t.purpose = 'end_contract' AND t.expires_at > now() AND u.disabled_at IS NULL", (security.digest(token),)).fetchone()
    if not r:
        limit(s, f"token:{visitor(request)}", 20, 3600)
        raise HTTPException(400, tr("Ce lien a expiré ou a déjà servi."))
    return r


def _contracts(s: Service, b: Billing, user_id: str) -> list[dict[str, Any]]:
    """The subscriptions that this person may end, running at Stripe."""
    roles = [r for r, may in ORG_ROLES.items() if ORG_BILLING in may]
    with s.db.tx(user=user_id) as c:
        return c.execute(
            "SELECT x.*, o.name AS organization, o.kind AS organization_kind, "
            "(SELECT jsonb_object_agg(e.kind, e.asked_at) FROM cloud.contract_ends e WHERE e.organization_id = o.id AND e.done_at IS NULL) AS asked "
            "FROM cloud.organization_members m JOIN cloud.organizations o ON o.id = m.organization_id JOIN cloud.subscriptions x ON x.organization_id = o.id "
            "WHERE m.user_id = %s AND m.role = ANY(%s) AND x.provider = %s AND x.provider_status = ANY(%s) ORDER BY o.name",
            (user_id, roles, b.provider, list(RUNNING))).fetchall()


def _public(s: Service, r: dict[str, Any]) -> dict[str, Any]:
    return {"organization": {"id": r["organization_id"], "name": r["organization"]}, "reference": r["provider_subscription"],
            "plan": s.plans.all[r["plan"]].name if r["plan"] in s.plans.all else r["plan"], "started_at": r["started_at"],
            "ends_at": _termination(r), "terminated": r["ends_at"] is not None, "withdraw_until": withdraw_until(r), "asked": sorted(r["asked"] or {})}


def _termination(r: dict[str, Any]) -> datetime:
    """When it would end: with the period paid; at once when nothing is paid any more."""
    now = datetime.now(timezone.utc)
    if r["provider_status"] in ("unpaid", "paused"):
        return now
    return max(now, r["ends_at"] or r["period_end"] or now)


# ------------------------------------------------------------------ done at Stripe

def _settle(s: Service, b: Billing, e: dict[str, Any]) -> None:
    """One request. Can be done again from anywhere it stopped. Raises StripeError when it could not be finished."""
    path = f"/v1/subscriptions/{quote(e['subscription'], safe='')}"
    why = {"cancellation_details": {"comment": f"{e['kind']} asked for in PRINT OS on {e['asked_at']:%Y-%m-%d %H:%M} UTC, request {e['id']}"}}
    sub, ends, refunded, currency = b.stripe.call("GET", path), e["ends_at"], None, None
    over = sub["status"] in ("canceled", "incomplete_expired")
    if not over and sub.get("schedule"):                             # a change of plan waiting for the end of the period
        b.stripe.call("POST", f"/v1/subscription_schedules/{quote(sub['schedule'], safe='')}/release", once=f"release-{e['id']}")
    if e["kind"] == "termination" and not over:
        if sub["status"] in ("active", "trialing", "past_due"):
            sub = b.stripe.call("POST", path, {"cancel_at_period_end": "true", **why}, once=f"end-{e['id']}")
            ends = _when(sub.get("cancel_at")) or ends
        else:
            b.stripe.call("DELETE", path, {"prorate": "false", "invoice_now": "false"})
    elif e["kind"] == "withdrawal":
        if not over:
            b.stripe.call("DELETE", path, {"prorate": "false", "invoice_now": "false", **why})
        refunded = 0
        for i in b.stripe.call("GET", "/v1/invoices", {"subscription": e["subscription"], "limit": 100})["data"]:
            invoice, currency = f"/v1/invoices/{quote(i['id'], safe='')}", i["currency"]
            if i["status"] in ("open", "uncollectible"):
                b.stripe.call("POST", f"{invoice}/void", once=f"void-{i['id']}")
            elif i["status"] == "paid":
                left = i["amount_paid"] - i["post_payment_credit_notes_amount"]
                if left > 0:                                         # a credit note, which the accounts need, and the refund with it
                    b.stripe.call("POST", "/v1/credit_notes", {"invoice": i["id"], "amount": left, "refund_amount": left, "reason": "order_change"},
                                  once=f"credit-{i['id']}-{left}")
                refunded += i["amount_paid"]
    with s.db.tx() as c:
        c.execute("UPDATE cloud.contract_ends SET done_at = now(), ends_at = %s, refunded = %s, currency = %s, problem = NULL WHERE id = %s",
                  (ends, refunded, currency, e["id"]))
    e |= {"ends_at": ends, "refunded": refunded, "currency": currency, "done_at": datetime.now(timezone.utc)}
    b.sync(e["organization_id"])


def _try(s: Service, b: Billing, e: dict[str, Any]) -> bool:
    try:
        _settle(s, b, e)
        return True
    except Exception as x:  # noqa: BLE001 - it is written down: said, tried again, and the others go on
        log.error("%s of organisation %s, asked on %s, not done at Stripe yet: %r", e["kind"], e["organization_id"], e["asked_at"], x, exc_info=not isinstance(x, StripeError))
        with s.db.tx() as c:
            c.execute("UPDATE cloud.contract_ends SET problem = %s WHERE id = %s AND done_at IS NULL", (str(x)[:300], e["id"]))
        return e["done_at"] is not None                              # only the state of the organisation is left, which is read every hour


_REQUEST = ("SELECT e.*, o.name AS organization FROM cloud.contract_ends e JOIN cloud.organizations o ON o.id = e.organization_id "
            "WHERE e.provider = %s AND ")


def finish(s: Service, b: Billing, organization_id: str) -> None:
    """Before an organisation goes away with what it asked for. Raises StripeError."""
    with s.db.tx() as c:
        left = c.execute(_REQUEST + "e.done_at IS NULL AND e.organization_id = %s ORDER BY e.asked_at", (b.provider, organization_id)).fetchall()
    for e in left:
        _settle(s, b, e)


# ------------------------------------------------------------------ said by e-mail

def _tell(s: Service, e: dict[str, Any]) -> None:
    """The acknowledgement: what was asked, when, from when it counts, and what follows."""
    with tenancy.use_language(e["lang"]):
        asked = _day(e["asked_at"], hour=True)
        about = tr("Demandeur : {0}\nContrat : formule « {1} » de « {2} », référence {3}\nDemande reçue le : {4}\nNuméro de la demande : {5}",
                   e["name"], e["plan"], e["organization"], e["subscription"], asked, e["id"])
        if e["kind"] == "withdrawal":
            back = tr("Le remboursement de {0} est parti vers votre moyen de paiement.", _money(e["refunded"], e["currency"])) if e["refunded"] else \
                tr("Rien n'avait été payé : il n'y a rien à rembourser.") if e["refunded"] == 0 else \
                tr("Tout ce que vous avez payé pour ce contrat vous est remboursé, au plus tard dans les 14 jours, par le même moyen de paiement.")
            subject, text = tr("Accusé de réception de votre rétractation"), tr(
                "Nous avons bien reçu votre rétractation : vous renoncez au contrat ci-dessous. Il prend fin aujourd'hui.\n\n{0}\n\n{1}\n\n"
                "Vos données restent : la formule gratuite s'applique, et seuls les ajouts sont limités.", about, back)
        else:
            subject, text = tr("Accusé de réception de votre résiliation"), tr(
                "Nous avons bien reçu la résiliation du contrat ci-dessous.\n\n{0}\n\nLe contrat prend fin le {1}. Votre formule reste active jusque-là, et rien ne sera "
                "plus prélevé pour la suite.\n\nVos données restent : la formule gratuite s'appliquera, et seuls les ajouts seront limités.", about, _day(e["ends_at"]))
        with s.db.tx() as c:
            account = c.execute("SELECT email FROM cloud.users WHERE id = %s", (e["user_id"],)).fetchone()
        for to in dict.fromkeys((e["email"], (account or e)["email"])):          # also to the address of the account, if another was typed
            s.mailer.send(to, subject, text, id_=f"end-{e['id']}")
    with s.db.tx() as c:
        c.execute("UPDATE cloud.contract_ends SET told_at = now() WHERE id = %s", (e["id"],))


def _acknowledge(s: Service, e: dict[str, Any]) -> None:
    try:
        _tell(s, e)
    except Exception:  # noqa: BLE001 - tried again every hour
        log.exception("acknowledgement %s not sent", e["id"])


def _announce(s: Service, b: Billing) -> int:
    """A year is about to be renewed: said in time to refuse it."""
    now = datetime.now(timezone.utc)
    roles = [r for r, may in ORG_ROLES.items() if ORG_BILLING in may]
    with s.db.tx() as c:
        due = c.execute(
            "SELECT x.organization_id, x.plan, x.status, x.period_end, o.name FROM cloud.subscriptions x JOIN cloud.organizations o ON o.id = x.organization_id "
            "WHERE x.provider = %s AND x.provider_status IN ('active','trialing','past_due') AND x.ends_at IS NULL AND x.period_end BETWEEN %s AND %s "
            "AND x.period_end - x.period_start > %s AND x.renewal_told IS DISTINCT FROM x.period_end LIMIT 500",
            (b.provider, now, now + RENEWAL_NOTICE, LONG_PERIOD)).fetchall()
    done = 0
    for x in due:
        with s.db.tx() as c:
            people = c.execute("SELECT u.email, u.lang FROM cloud.organization_members m JOIN cloud.users u ON u.id = m.user_id "
                               "WHERE m.organization_id = %s AND m.role = ANY(%s) AND u.disabled_at IS NULL", (x["organization_id"], roles)).fetchall()
        try:
            for p in people:
                with tenancy.use_language(p["lang"]):
                    s.mailer.send(p["email"], tr("Votre abonnement se renouvelle le {0}", _day(x["period_end"])), tr(
                        "L'abonnement « {0} » de « {1} » se renouvelle pour une nouvelle période le {2}.\n\nSi vous ne voulez pas le renouveler, résiliez-le avant "
                        "cette date, en trois clics :\n{3}\n\nSinon, vous n'avez rien à faire.", s.plans.of(x["plan"], x["status"]).name, x["name"],
                        _day(x["period_end"]), f"{s.settings.public_url}/#/contract-end"),
                        id_=f"renewal-{x['organization_id']}-{x['period_end']:%Y%m%d}")
        except Exception:  # noqa: BLE001 - the next hour
            log.exception("renewal of organisation %s not announced", x["organization_id"])
            continue
        with s.db.tx() as c:
            c.execute("UPDATE cloud.subscriptions SET renewal_told = %s WHERE organization_id = %s", (x["period_end"], x["organization_id"]))
        done += 1
    return done


def every_hour(s: Service) -> None:
    """What could not be done or said at once, then the state of the subscriptions, then what must be announced."""
    b = s.billing
    if b is None:
        return
    with s.db.tx() as c:
        left = c.execute(_REQUEST + "(e.done_at IS NULL OR e.told_at IS NULL) AND e.asked_at < now() - interval '2 minutes' ORDER BY e.asked_at LIMIT 200",
                         (b.provider,)).fetchall()
    for e in left:
        if e["done_at"] is None:
            _try(s, b, e)
        if e["told_at"] is None:
            _acknowledge(s, e)
    b.reconcile()
    _announce(s, b)


# ------------------------------------------------------------------ routes

@router.post("/contracts/link")
def link(body: LinkIn, request: Request, tasks: BackgroundTasks, b: Billing = Depends(_billing), s: Service = Depends(service)) -> dict[str, Any]:
    """Same answer whether there is a contract or not."""
    limit(s, f"forgot:{visitor(request)}", 10, 3600)
    limit(s, f"contract:{security.digest(body.email.lower())}", 3, 3600)
    with s.db.tx() as c:
        u = c.execute("SELECT id, email FROM cloud.users WHERE email_key = %s AND disabled_at IS NULL", (body.email.lower(),)).fetchone()
    if u and _contracts(s, b, u["id"]):
        with s.db.tx() as c:
            url = one_time_link(s, c, u["id"], "end_contract", timedelta(minutes=LINK_MINUTES), page="contract-end" if body.kind == "termination" else "contract-withdrawal")
        subject = tr("Résilier votre contrat") if body.kind == "termination" else tr("Renoncer à votre contrat")
        tasks.add_task(s.mailer.send, u["email"], subject, tr("Pour continuer, sans mot de passe, ouvrez ce lien (valable {0} min) :\n\n{1}\n\n"
                                                              "Si vous n'avez rien demandé, ignorez ce message : rien ne change.", LINK_MINUTES, url))
    return {"ok": True}


@router.post("/contracts/show")
def show(body: _Token, request: Request, b: Billing = Depends(_billing), s: Service = Depends(service)) -> dict[str, Any]:
    p = _person(s, request, body.token)
    found = _contracts(s, b, p["id"])
    if any(r["started_at"] is None for r in found):                  # known before these dates were kept
        for r in found:
            try:
                b.sync(r["organization_id"])
            except StripeError as e:
                log.warning("Stripe: %s", e)
        found = _contracts(s, b, p["id"])
    return {"name": p["name"], "email": p["email"], "contracts": [_public(s, r) for r in found]}


@router.post("/contracts/{organization_id}/end")
def end(organization_id: str, body: EndIn, request: Request, tasks: BackgroundTasks, b: Billing = Depends(_billing), s: Service = Depends(service)) -> dict[str, Any]:
    p = _person(s, request, body.token)
    limit(s, f"contract-end:{p['id']}", 10, 86400)
    r = next((x for x in _contracts(s, b, p["id"]) if x["organization_id"] == organization_id), None)
    if r is None:
        raise HTTPException(404, tr("Il n'y a pas de contrat en cours à cet endroit."))
    if body.kind == "withdrawal" and withdraw_until(r) is None:
        raise HTTPException(409, tr("Le délai de rétractation est passé, ou ce contrat est celui d'une entreprise. Vous pouvez le résilier."))
    if body.kind == "termination" and r["ends_at"]:
        raise HTTPException(409, tr("Ce contrat est déjà résilié : il prend fin le {0}.", _day(r["ends_at"])))
    public = _public(s, r)
    with s.db.tx(user=p["id"]) as c:
        e = c.execute(
            "INSERT INTO cloud.contract_ends(organization_id, user_id, kind, provider, subscription, plan, name, email, lang, ends_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (organization_id, kind) WHERE done_at IS NULL DO NOTHING RETURNING *",
            (organization_id, p["id"], body.kind, b.provider, r["provider_subscription"], public["plan"], body.name, body.email, get_lang(),
             public["ends_at"] if body.kind == "termination" else datetime.now(timezone.utc))).fetchone()
        if e is None:
            raise HTTPException(409, tr("Cette demande est déjà enregistrée. Un accusé de réception vous a été envoyé."))
        security_log(c, f"contract.{body.kind}", user=p["id"], organization=organization_id, ip=client_ip(request), by_link=body.token is not None)
    e["organization"] = r["organization"]
    done = _try(s, b, e)
    tasks.add_task(_acknowledge, s, e)
    return {"id": e["id"], "kind": e["kind"], "asked_at": e["asked_at"], "ends_at": e["ends_at"], "done": done, "email": e["email"],
            "refunded": e["refunded"] / _UNIT.get(e["currency"], 100) if e["refunded"] else e["refunded"], "currency": (e["currency"] or "").upper() or None}
