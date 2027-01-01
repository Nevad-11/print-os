"""What whoever runs the service does by hand, on the server, with the owner role. Everything is written in the security log.
What they print is in French, for the operator, like ask.py and check.py.

    invite ADDRESS      a link to create an account, for someone of no workspace yet: sent by e-mail, and shown
    people              the accounts and the organisations, with what they use
    plan ADDRESS --plan KEY
                        gives a plan to the organisations this person owns, except those that pay for one
    suspend ADDRESS     closes an account at once: no session, no sign-in. Nothing is deleted
    restore ADDRESS     opens it again
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row

from printos.core.i18n import tr

from . import security
from .accounts import clean_email
from .config import CloudSettings
from .context import security_log
from .entitlements import Plans
from .mailer import Mailer

WELCOME_DAYS = 14


def invite(s: CloudSettings, c: psycopg.Connection[Any], address: str) -> int:
    try:
        address = clean_email(address)
    except ValueError:
        print("cette adresse e-mail n'en est pas une", file=sys.stderr)
        return 2
    key = address.lower()
    if c.execute("SELECT 1 FROM cloud.users WHERE email_key = %s", (key,)).fetchone():
        print("un compte existe déjà avec cette adresse", file=sys.stderr)
        return 1
    if s.signup == "closed":
        print("les inscriptions sont fermées (PRINTOS_CLOUD_SIGNUP) : le lien serait refusé", file=sys.stderr)
        return 1
    token = security.new_token()
    c.execute("INSERT INTO cloud.welcomes(email_key, email, token_hash, expires_at) VALUES (%s, %s, %s, %s) ON CONFLICT (email_key) DO UPDATE "
              "SET email = excluded.email, token_hash = excluded.token_hash, expires_at = excluded.expires_at, created_at = now()",
              (key, address, security.digest(token), datetime.now(timezone.utc) + timedelta(days=WELCOME_DAYS)))
    security_log(c, "account.invite", operator=True)
    c.commit()
    link = f"{s.public_url}/#/signup?token={token}"
    print(f"lien valable {WELCOME_DAYS} jours, pour {address} seulement :\n{link}")
    try:
        Mailer(s).send(address, tr("Votre accès à PRINT OS Cloud"),
                       tr("Votre accès à PRINT OS Cloud est ouvert.\n\nPour créer votre compte, ouvrez ce lien (valable {0} jours) :\n\n{1}\n\n"
                          "Si vous n'avez rien demandé, ignorez ce message.", WELCOME_DAYS, link))
    except (OSError, ValueError) as e:                 # smtplib's errors are OSErrors
        print(f"l'e-mail n'est pas parti ({type(e).__name__} : {e}) ; donnez le lien vous-même", file=sys.stderr)
        return 1
    print("envoyé par e-mail" if s.mailer == "smtp" else "aucun e-mail envoyé (PRINTOS_CLOUD_MAILER=log)")
    return 0


def people(c: psycopg.Connection[Any]) -> int:
    def table(rows: list[dict[str, Any]], names: tuple[str, ...]) -> None:
        cells = [list(names)] + [["" if r[n] is None else "oui" if r[n] is True else "non" if r[n] is False else
                                  f"{r[n]:%Y-%m-%d}" if isinstance(r[n], datetime) else str(r[n]) for n in names] for r in rows]
        wide = [max(len(x[i]) for x in cells) for i in range(len(names))]
        for x in cells:
            print("  ".join(v.ljust(w) for v, w in zip(x, wide)).rstrip())
    table(c.execute("SELECT u.email AS adresse, u.name AS nom, u.created_at AS depuis, max(x.last_seen_at) AS vu, u.email_verified_at IS NOT NULL AS confirmée, "
                    "EXISTS (SELECT 1 FROM cloud.user_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL) AS double, u.disabled_at IS NOT NULL AS suspendu "
                    "FROM cloud.users u LEFT JOIN cloud.sessions x ON x.user_id = u.id GROUP BY u.id ORDER BY u.created_at").fetchall(),
          ("adresse", "nom", "depuis", "vu", "confirmée", "double", "suspendu"))
    print()
    table(c.execute("SELECT o.name AS organisation, s.plan AS formule, s.status AS état, "
                    "(SELECT count(*) FROM cloud.organization_members m WHERE m.organization_id = o.id) AS membres, "
                    "(SELECT count(*) FROM cloud.workspaces w WHERE w.organization_id = o.id) AS ateliers, "
                    "(SELECT count(*) FROM cloud.devices d JOIN cloud.workspaces w ON w.id = d.workspace_id WHERE w.organization_id = o.id AND d.status = 'active') AS bridges, "
                    "(SELECT count(*) FROM workshop.printers p JOIN cloud.workspaces w ON w.id = p.workspace_id WHERE w.organization_id = o.id) AS imprimantes, "
                    "(SELECT coalesce(sum(f.size), 0) / 1048576 FROM workshop.files f JOIN cloud.workspaces w ON w.id = f.workspace_id WHERE w.organization_id = o.id)::int AS mo "
                    "FROM cloud.organizations o LEFT JOIN cloud.subscriptions s ON s.organization_id = o.id "
                    "WHERE EXISTS (SELECT 1 FROM cloud.workspaces w WHERE w.organization_id = o.id) ORDER BY o.created_at").fetchall(),
          ("organisation", "formule", "état", "membres", "ateliers", "bridges", "imprimantes", "mo"))
    waiting = c.execute("SELECT email FROM cloud.welcomes WHERE expires_at > now() ORDER BY created_at").fetchall()
    if waiting:
        print("\ninvitées, sans compte encore : " + ", ".join(r["email"] for r in waiting))
    return 0


def suspend(c: psycopg.Connection[Any], address: str, on: bool) -> int:
    u = c.execute("UPDATE cloud.users SET disabled_at = CASE WHEN %s THEN now() END WHERE email_key = %s AND (disabled_at IS NULL) = %s RETURNING id",
                  (on, address.lower(), on)).fetchone()
    if not u:
        print("compte inconnu, ou déjà dans cet état", file=sys.stderr)
        return 1
    c.execute("DELETE FROM cloud.sessions WHERE user_id = %s", (u["id"],))
    security_log(c, "account.suspend" if on else "account.restore", user=u["id"], operator=True)
    print("suspendu : déconnecté partout, connexion refusée. Dites-lui pourquoi." if on else "de nouveau ouvert")
    return 0


def plan(s: CloudSettings, c: psycopg.Connection[Any], address: str, key: str) -> int:
    plans = Plans(s.plans_file, s.default_plan)
    if key not in plans.all:
        print("formules : " + ", ".join(plans.all), file=sys.stderr)
        return 2
    done = c.execute("UPDATE cloud.subscriptions b SET plan = %s, status = 'active' FROM cloud.organization_members m, cloud.users u, cloud.organizations o "
                     "WHERE m.organization_id = b.organization_id AND m.role = 'owner' AND u.id = m.user_id AND u.email_key = %s AND o.id = b.organization_id "
                     "AND b.provider_subscription IS NULL RETURNING b.organization_id, o.name", (key, address.lower())).fetchall()
    for r in done:
        security_log(c, "plan.give", organization=r["organization_id"], plan=key, operator=True)
    print("\n".join(f"{r['name']}: {plans.all[key].name}" for r in done) or "aucune organisation de cette personne sans abonnement payé")
    return 0 if done else 1


def run(s: CloudSettings, command: str, address: str, key: str = "") -> int:
    assert s.owner_database_url
    with psycopg.connect(s.owner_database_url, row_factory=dict_row) as c:
        if command == "people":
            return people(c)
        if command == "plan":
            return plan(s, c, address, key)
        return invite(s, c, address) if command == "invite" else suspend(c, address, command == "suspend")
