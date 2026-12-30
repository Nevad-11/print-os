"""Subscriptions, paid on Stripe's own pages: no card number passes here, and nothing is charged from here.

The plans stay ours (entitlements.py); a Stripe price is worth a plan because the configuration says so. What an
organisation has is never deduced from the page a customer comes back to, nor from the content of an event: both only
mean "look again", and the state is read from Stripe.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from printos.core.i18n import get_lang, tr

from .access import ORG_BILLING, ORG_ROLES, WITHOUT_FACTOR
from .accounts import _M, limit
from .config import STRIPE
from .context import Service, User, client_ip, current_user, security_log, service
from .entitlements import RUNNING

log = logging.getLogger("printos.cloud.billing")
router = APIRouter()
WEBHOOK = "/api/billing/webhook"            # no session and no header of ours: the signature is the proof (app.py lets it in)

VERSION = "2026-12-16.endive"               # the answers keep the shape this file was written for
TOLERANCE = 300                             # seconds between the signature of an event and its arrival
EVENTS = frozenset({"checkout.session.completed", "invoice.paid", "invoice.payment_failed", "customer.subscription.created",
                    "customer.subscription.updated", "customer.subscription.deleted", "customer.subscription.paused",
                    "customer.subscription.resumed", "customer.deleted"})
OFFERS_KEPT = 600.0
# 14 days from the day after, prolonged when the last one is a Sunday or a holiday: the longest of those, for everybody
WITHDRAWAL_DAYS = 18

# what each status of Stripe gives. Unpaid = Stripe gave up asking: no right any more, but the subscription still exists.
_RIGHTS = {"active": "active", "trialing": "trialing", "past_due": "past_due"}
_RANK = {"active": 5, "trialing": 4, "past_due": 3, "unpaid": 2, "paused": 2, "incomplete": 1}

# amounts are in the smallest unit of the currency, which is not always a hundredth (docs.stripe.com/currencies)
_UNIT = {**dict.fromkeys("bif clp djf gnf jpy kmf krw mga pyg rwf vnd vuv xaf xof xpf".split(), 1),
         **dict.fromkeys("bhd jod kwd omr tnd".split(), 1000)}


class StripeError(Exception):
    """Stripe refused or did not answer. The text is for the log of the service, never for the person."""

    def __init__(self, status: int | None, code: str = "", request_id: str = "") -> None:
        super().__init__(f"{status or 'no answer'} {code} {request_id}".strip())
        self.status, self.code = status, code


def _flat(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in (params.items() if isinstance(params, dict) else enumerate(params)):
        name = f"{prefix}[{k}]" if prefix else str(k)
        out.update(_flat(v, name) if isinstance(v, (dict, list)) else {name: str(v)})
    return out


class Stripe:
    def __init__(self, key: str, base: str = STRIPE) -> None:
        self.http = httpx.Client(base_url=base, timeout=httpx.Timeout(10.0, connect=5.0),
                                 headers={"Authorization": f"Bearer {key}", "Stripe-Version": VERSION, "User-Agent": "printos-cloud"})

    def call(self, method: str, path: str, params: dict[str, Any] | None = None, once: str | None = None) -> dict[str, Any]:
        """`once`: the same key gives the same object, even if the first answer was lost."""
        headers = {"Idempotency-Key": once or str(uuid.uuid4())} if method == "POST" else {}
        given = {"data" if method == "POST" else "params": _flat(params or {})}
        for last in (False, True):
            try:
                r = self.http.request(method, path, headers=headers, **given)  # type: ignore[arg-type]
            except httpx.HTTPError as e:
                error = StripeError(None, type(e).__name__)
            else:
                if r.status_code < 300:
                    return r.json()
                try:
                    said = r.json().get("error") or {}
                except (ValueError, AttributeError):
                    said = {}
                error = StripeError(r.status_code, str(said.get("code") or said.get("type") or ""), r.headers.get("request-id", ""))
                if r.status_code < 500 and r.status_code not in (409, 429):
                    raise error
            if not last:
                time.sleep(0.5)
        raise error


def signed(body: bytes, header: str, secret: str, now: float | None = None) -> bool:
    """https://docs.stripe.com/webhooks#verify-manually — only `t` and `v1` count."""
    t, given = "", []
    for part in header.split(","):
        k, _, v = part.strip().partition("=")
        if k == "t":
            t = v
        elif k == "v1":
            given.append(v)
    if not re.fullmatch(r"\d{1,12}", t):
        return False
    wanted = hmac.new(secret.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()
    ok = [hmac.compare_digest(wanted.encode(), v.encode()) for v in given]
    return any(ok) and abs((time.time() if now is None else now) - int(t)) <= TOLERANCE


def _when(seconds: Any) -> datetime | None:
    return datetime.fromtimestamp(seconds, timezone.utc) if seconds else None


def withdraw_until(row: dict[str, Any]) -> datetime | None:
    """Someone who buys for themselves, not a business. None: there is no such right, or it is over."""
    if row["organization_kind"] != "personal" or not row["started_at"]:
        return None
    last = row["started_at"] + timedelta(days=WITHDRAWAL_DAYS)
    return last if last > datetime.now(timezone.utc) else None


def _unavailable(e: StripeError) -> HTTPException:
    log.warning("Stripe: %s", e)
    return HTTPException(503, tr("Le service de paiement ne répond pas. Réessayez dans un instant."))


class Billing:
    def __init__(self, s: Service) -> None:
        c = s.settings
        self.s, self.live = s, c.stripe_live_key
        self.provider = "stripe" if self.live else "stripe-test"
        self.prices = c.stripe_price_plans
        for price, plan in self.prices.items():
            if plan not in s.plans.all or plan == s.plans.default.key:
                raise ValueError(f"PRINTOS_CLOUD_STRIPE_PRICES: {price} is linked to {plan!r}, which is not a plan that can be sold")
        self.stripe = Stripe(c.stripe_secret_key, c.stripe_api)
        self._offers: tuple[float, list[dict[str, Any]]] | None = None
        self._busy: set[str] = set()
        self._guard = threading.Lock()

    # -------------------------------------------------------------- what is known of an organisation

    def row(self, organization_id: str) -> dict[str, Any] | None:
        with self.s.db.tx() as c:
            r = c.execute("SELECT x.*, o.kind AS organization_kind, (SELECT jsonb_agg(e.kind) FROM cloud.contract_ends e "
                          "WHERE e.organization_id = o.id AND e.done_at IS NULL) AS asked FROM cloud.subscriptions x JOIN cloud.organizations o ON o.id = x.organization_id WHERE x.organization_id = %s", (organization_id,)).fetchone()
        if r and r["provider"] != self.provider:                       # a customer of the other mode, or of nobody
            r |= {"provider_customer": None, "provider_subscription": None, "provider_status": None, "period_end": None, "ends_at": None,
                  "started_at": None, "asked": None}
        return r

    def _found(self, customer: str) -> dict[str, Any] | None:
        """The subscription that counts among those of a customer: the one that gives most, then the latest."""
        subs = self.stripe.call("GET", "/v1/subscriptions", {"customer": customer, "status": "all", "limit": 100})["data"]
        running = [x for x in subs if x["status"] in RUNNING]
        if len(running) > 1:
            log.error("customer %s pays for %d subscriptions at once: %s", customer, len(running), ", ".join(x["id"] for x in running))
        return max(subs, key=lambda x: (_RANK.get(x["status"], 0), x["created"]), default=None)

    def _gone(self, customer: str) -> bool:
        """Deleted at Stripe. One it never heard of (a key of another account) raises instead: nobody loses a plan for that."""
        return bool(self.stripe.call("GET", f"/v1/customers/{quote(customer, safe='')}").get("deleted"))

    def sync(self, organization_id: str) -> None:
        """Reads the state again from Stripe."""
        for _ in range(5):
            row = self.row(organization_id)
            if row is None or not row["provider_customer"]:
                return
            try:
                sub = self._found(row["provider_customer"])
            except StripeError as e:
                if e.code != "resource_missing" or not self._gone(row["provider_customer"]):
                    raise
                sub = None
            if self._write(row, sub):
                return
        raise StripeError(None, "the subscription kept changing")

    def _write(self, row: dict[str, Any], sub: dict[str, Any] | None) -> bool:
        plan, status, items = row["plan"], row["status"], (sub or {}).get("items", {}).get("data", [])
        if sub:
            status = _RIGHTS.get(sub["status"], "canceled")
            plans = [self.prices[i["price"]["id"]] for i in items if i["price"]["id"] in self.prices]
            if plans:
                plan = plans[0]
            elif status != "canceled":
                log.error("subscription %s: its price is not in PRINTOS_CLOUD_STRIPE_PRICES; the plan stays %s", sub["id"], plan)
        elif row["provider_subscription"]:
            status = "canceled"
        end = _when(max((i.get("current_period_end") or 0 for i in items), default=0))
        ends = _when((sub or {}).get("cancel_at")) or (end if (sub or {}).get("cancel_at_period_end") else None)
        with self.s.db.tx() as c:
            n = c.execute(
                "UPDATE cloud.subscriptions SET plan = %s, status = %s, provider_subscription = %s, provider_status = %s, period_end = %s, "
                "started_at = %s, period_start = %s, ends_at = %s, checked_at = now(), revision = revision + 1, "
                "updated_at = CASE WHEN (plan, status) = (%s, %s) THEN updated_at ELSE now() END "
                "WHERE organization_id = %s AND revision = %s AND provider_customer = %s",
                (plan, status, sub["id"] if sub else row["provider_subscription"], sub["status"] if sub else row["provider_subscription"] and "canceled",
                 end, _when((sub or {}).get("start_date")), _when(min((i.get("current_period_start") or 0 for i in items), default=0)), ends, plan, status,
                 row["organization_id"], row["revision"], row["provider_customer"])).rowcount
            if n and (plan, status) != (row["plan"], row["status"]):
                now = self.s.plans.of(plan, status)
                security_log(c, "billing.plan", organization=row["organization_id"], plan=now.key, status=status)
        return bool(n)

    # -------------------------------------------------------------- asked by a person

    def offers(self) -> list[dict[str, Any]]:
        """The prices, as Stripe has them: they are written nowhere else."""
        if self._offers and time.monotonic() - self._offers[0] < OFFERS_KEPT:
            return self._offers[1]
        out = []
        for price, plan in self.prices.items():
            p = self.stripe.call("GET", f"/v1/prices/{quote(price, safe='')}")
            every = p.get("recurring") or {}
            if not p["active"]:
                continue                        # still counts for those who have it
            if not every or p.get("unit_amount") is None:
                log.error("price %s cannot be sold here: a fixed amount per period is expected", price)
                continue
            out.append({"price": price, "plan": self.s.plans.all[plan].public(), "currency": p["currency"].upper(), "tax": p.get("tax_behavior"),
                        "amount": p["unit_amount"] / _UNIT.get(p["currency"], 100), "interval": every["interval"], "every": every["interval_count"]})
        order, length = list(self.s.plans.all), ["day", "week", "month", "year"]
        out.sort(key=lambda o: (order.index(o["plan"]["key"]), length.index(o["interval"]), o["every"]))
        self._offers = (time.monotonic(), out)
        return out

    def state(self, organization_id: str) -> dict[str, Any]:
        r = self.row(organization_id) or {}
        plan = self.s.plans.of(r.get("plan"), r.get("status"))
        managed = r.get("provider_status") in RUNNING
        granted = not managed and plan is not self.s.plans.default          # by whoever runs the service: nothing to buy
        return {"test": not self.live, "plan": plan.public(), "status": r.get("provider_status"), "managed": managed, "granted": granted,
                "customer": bool(r.get("provider_customer")), "period_end": r.get("period_end"), "ends_at": r.get("ends_at"),
                "withdraw_until": withdraw_until(r) if managed else None, "asked": sorted(r.get("asked") or []),
                "offers": [] if managed or granted else self.offers()}

    @contextmanager
    def _alone(self, organization_id: str) -> Iterator[None]:
        with self._guard:
            if organization_id in self._busy:
                raise HTTPException(409, tr("Une demande est déjà en cours pour cette organisation."))
            self._busy.add(organization_id)
        try:
            yield
        finally:
            with self._guard:
                self._busy.discard(organization_id)

    def _customer(self, row: dict[str, Any]) -> str:
        """Known to Stripe by our identifier only: the person types the rest there."""
        if row["provider_customer"] and not self._gone(row["provider_customer"]):
            return row["provider_customer"]
        org = row["organization_id"]
        made = self.stripe.call("POST", "/v1/customers", {"metadata": {"organization_id": org}}, once=f"customer-{org}-{row['revision']}")["id"]
        with self.s.db.tx() as c:
            c.execute("UPDATE cloud.subscriptions SET provider = %s, provider_customer = %s, provider_subscription = NULL, provider_status = NULL, "
                      "revision = revision + 1 WHERE organization_id = %s AND revision = %s", (self.provider, made, org, row["revision"]))
        if (self.row(org) or {}).get("provider_customer") != made:
            raise StripeError(None, "customer not recorded")
        return made

    def _close_sessions(self, customer: str) -> None:
        """A payment page left open could be paid later, beside the next one."""
        for x in self.stripe.call("GET", "/v1/checkout/sessions", {"customer": customer, "status": "open", "limit": 100})["data"]:
            self.stripe.call("POST", f"/v1/checkout/sessions/{quote(x['id'], safe='')}/expire")

    def checkout(self, organization_id: str, price: str) -> str:
        if price not in {o["price"] for o in self.offers()}:
            raise HTTPException(400, tr("Cette formule n'est plus proposée. Rechargez la page."))
        with self._alone(organization_id):
            self.sync(organization_id)
            state = self.state(organization_id)
            if state["managed"]:
                raise HTTPException(409, tr("Cette organisation a déjà un abonnement : modifiez-le au lieu d'en prendre un second."))
            if state["granted"]:
                raise HTTPException(409, tr("La formule de cette organisation est gérée par l'exploitant du service."))
            row = self.row(organization_id)
            assert row
            customer = self._customer(row)
            self._close_sessions(customer)
            back = f"{self.s.settings.public_url}/#/settings/billing"
            return self._page(self.stripe.call("POST", "/v1/checkout/sessions", {
                "mode": "subscription", "customer": customer, "line_items": [{"price": price, "quantity": 1}], "locale": get_lang(),
                "client_reference_id": organization_id, "subscription_data": {"metadata": {"organization_id": organization_id}},
                # what an invoice between businesses needs: name, address, VAT number; and the amount shown here, not one in another currency
                "billing_address_collection": "required", "tax_id_collection": {"enabled": "true"}, "customer_update": {"name": "auto", "address": "auto"},
                "adaptive_pricing": {"enabled": "false"},
                "success_url": f"{back}?paid=1", "cancel_url": back}))

    def portal(self, organization_id: str) -> str:
        row = self.row(organization_id)
        if not row or not row["provider_customer"]:
            raise HTTPException(409, tr("Cette organisation n'a pas d'abonnement à gérer."))
        return self._page(self.stripe.call("POST", "/v1/billing_portal/sessions", {
            "customer": row["provider_customer"], "locale": get_lang(), "return_url": f"{self.s.settings.public_url}/#/settings/billing?back=1"}))

    def _page(self, answer: dict[str, Any]) -> str:
        url = str(answer.get("url") or "")
        if not url.startswith("https://") and self.s.settings.stripe_api == STRIPE:
            raise StripeError(None, "no page")
        return url

    def end(self, organization_id: str) -> None:
        """Before an organisation is deleted: nobody pays for what no longer exists. Raises if it could not be done."""
        row = self.row(organization_id)
        customer = row and row["provider_customer"]
        if not customer or self._gone(customer):
            return
        self._close_sessions(customer)
        for x in self.stripe.call("GET", "/v1/subscriptions", {"customer": customer, "status": "all", "limit": 100})["data"]:
            if x["status"] in _RANK:
                self.stripe.call("DELETE", f"/v1/subscriptions/{quote(x['id'], safe='')}")

    # -------------------------------------------------------------- told by Stripe

    def receive(self, body: bytes, header: str) -> None:
        if not signed(body, header, self.s.settings.stripe_webhook_secret):
            raise HTTPException(400, "signature")
        try:
            e = json.loads(body)
            name, kind, about = str(e["id"]), str(e["type"]), e["data"]["object"]
            customer = about.get("id" if kind == "customer.deleted" else "customer")
            customer = str(customer["id"] if isinstance(customer, dict) else customer)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HTTPException(400, "unexpected event") from None
        if e.get("livemode") is not self.live:
            raise HTTPException(400, "this event belongs to the other mode of Stripe")
        if kind not in EVENTS:
            return
        with self.s.db.tx() as c:
            if c.execute("SELECT 1 FROM cloud.billing_events WHERE id = %s", (name,)).fetchone():
                return
            r = c.execute("SELECT organization_id FROM cloud.subscriptions WHERE provider = %s AND provider_customer = %s",
                          (self.provider, customer)).fetchone()
        if not r:
            return                              # another product of the same Stripe account, or an organisation since deleted
        self.sync(r["organization_id"])
        with self.s.db.tx() as c:               # only now: after a failure, Stripe sends it again
            c.execute("INSERT INTO cloud.billing_events(id, type, organization_id) SELECT %s, %s, id FROM cloud.organizations WHERE id = %s "
                      "ON CONFLICT DO NOTHING", (name, kind, r["organization_id"]))

    def reconcile(self) -> int:
        """Every hour: an event can be lost, and the service may have been stopped for longer than Stripe insists."""
        with self.s.db.tx() as c:
            c.execute("DELETE FROM cloud.billing_events WHERE received_at < now() - interval '60 days'")
            if self.live:                       # subscriptions of the test mode were never paid
                c.execute("UPDATE cloud.subscriptions SET status = 'canceled', provider = NULL, provider_customer = NULL, provider_subscription = NULL, "
                          "provider_status = NULL, period_end = NULL, ends_at = NULL, revision = revision + 1, updated_at = now() WHERE provider = 'stripe-test'")
            ids = [r["organization_id"] for r in c.execute(
                "SELECT organization_id FROM cloud.subscriptions WHERE provider = %s AND provider_customer IS NOT NULL "
                "AND (checked_at IS NULL OR checked_at < now() - interval '6 hours') ORDER BY checked_at NULLS FIRST LIMIT 500", (self.provider,))]
        for i, org in enumerate(ids):
            try:
                self.sync(org)
            except StripeError as e:
                log.warning("subscription of organisation %s not checked: %s", org, e)
                if e.status is None or e.status in (401, 403, 429):
                    return i                    # the next ones would fail the same way
        return len(ids)


# ------------------------------------------------------------------ routes

class PriceIn(_M):
    price: str = Field(min_length=1, max_length=100)


def _billing(s: Service = Depends(service)) -> Billing:
    if s.billing is None:
        raise HTTPException(404, tr("Les abonnements ne sont pas ouverts sur ce service."))
    return s.billing


def _organization(organization_id: str, u: User = Depends(current_user), s: Service = Depends(service)) -> str:
    """An organisation of someone else does not exist; a member without the right is told so."""
    with s.db.tx(user=u.id) as c:
        r = c.execute("SELECT om.organization_id, om.role, o.name, " + WITHOUT_FACTOR + " AS locked FROM cloud.organization_members om "
                      "JOIN cloud.organizations o ON o.id = om.organization_id WHERE om.organization_id::text = %s AND om.user_id = %s",
                      (organization_id, u.id)).fetchone()
    if not r:
        raise HTTPException(404, tr("Organisation introuvable"))
    if ORG_BILLING not in ORG_ROLES[r["role"]]:
        raise HTTPException(403, tr("Votre rôle dans cette organisation ne permet pas de gérer l'abonnement."))
    if r["locked"]:                              # contracts.py stays open to them: nothing may keep someone in a contract
        raise HTTPException(403, tr("« {0} » demande la double authentification : activez-la d'abord.", r["name"]))
    return r["organization_id"]


@router.get("/organizations/{organization_id}/billing")
def show(org: str = Depends(_organization), b: Billing = Depends(_billing)) -> dict[str, Any]:
    try:
        return b.state(org)
    except StripeError as e:
        raise _unavailable(e) from None


@router.post("/organizations/{organization_id}/billing/refresh")
def refresh(org: str = Depends(_organization), b: Billing = Depends(_billing), s: Service = Depends(service)) -> dict[str, Any]:
    """Back from a page of Stripe, before its event arrived."""
    limit(s, f"billing-refresh:{org}", 60, 3600)
    try:
        b.sync(org)
        return b.state(org)
    except StripeError as e:
        raise _unavailable(e) from None


@router.post("/organizations/{organization_id}/billing/checkout")
def checkout(body: PriceIn, request: Request, org: str = Depends(_organization), u: User = Depends(current_user), b: Billing = Depends(_billing),
             s: Service = Depends(service)) -> dict[str, Any]:
    if s.settings.env == "production" and not u.verified:
        raise HTTPException(403, tr("Confirmez d'abord votre adresse e-mail."))
    limit(s, f"billing:{org}", 20, 3600)
    try:
        url = b.checkout(org, body.price)
    except StripeError as e:
        raise _unavailable(e) from None
    with s.db.tx(user=u.id) as c:
        security_log(c, "billing.checkout", user=u.id, organization=org, ip=client_ip(request), plan=b.prices[body.price])
    return {"url": url}


@router.post("/organizations/{organization_id}/billing/portal")
def portal(request: Request, org: str = Depends(_organization), u: User = Depends(current_user), b: Billing = Depends(_billing),
           s: Service = Depends(service)) -> dict[str, Any]:
    limit(s, f"billing:{org}", 20, 3600)
    try:
        url = b.portal(org)
    except StripeError as e:
        raise _unavailable(e) from None
    with s.db.tx(user=u.id) as c:
        security_log(c, "billing.portal", user=u.id, organization=org, ip=client_ip(request))
    return {"url": url}


@router.post(WEBHOOK.removeprefix("/api"))
async def webhook(request: Request, b: Billing = Depends(_billing)) -> dict[str, Any]:
    body = await request.body()
    try:
        await run_in_threadpool(b.receive, body, request.headers.get("stripe-signature", ""))
    except StripeError as e:
        log.warning("event not dealt with: %s", e)
        raise HTTPException(503, "try again") from None
    return {"ok": True}
