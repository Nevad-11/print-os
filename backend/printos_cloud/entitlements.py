"""What a subscription allows. The only place that knows about plans: every check happens here, on the server,
in the transaction that creates the thing being counted."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from printos.core.i18n import N_, tr

LIMITS = {"workspaces": N_("espaces de travail"), "members": N_("membres"), "bridges": N_("Bridges par espace"),
          "printers": N_("imprimantes par espace"), "storage_mb": N_("Mo de fichiers par espace"),
          "assistant_messages": N_("messages à l'assistant par mois et par espace")}
MB = 1 << 20
# states of a paid subscription (billing.py) that still exists at the provider: to be managed there, never doubled
RUNNING = ("active", "trialing", "past_due", "unpaid", "paused")


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    limits: dict[str, int | None]
    modules: frozenset[str] | None          # None: all

    def public(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "limits": self.limits}

    def includes(self, module: str) -> bool:
        return self.modules is None or module in self.modules


FREE_ORGANIZATIONS = 2          # that one person may own on the default plan: their own, and another


class LimitReached(Exception):
    for_user = True


class Plans:
    def __init__(self, file: Path | None, default: str) -> None:
        raw = json.loads((file or Path(__file__).with_name("plans.json")).read_text(encoding="utf-8"))
        self.all: dict[str, Plan] = {}
        for key, p in raw.items():
            if key.startswith("_"):
                continue
            unknown = set(p["limits"]) ^ set(LIMITS)
            if unknown:
                raise ValueError(f"plan {key}: limits missing or unknown: {', '.join(sorted(unknown))}")
            self.all[key] = Plan(key, p["name"], p["limits"], None if p["modules"] == "*" else frozenset(p["modules"]))
        if default not in self.all:
            raise ValueError(f"unknown default plan: {default}")
        self.default = self.all[default]

    def of(self, plan: str | None, status: str | None) -> Plan:
        """An ended subscription falls back to the default plan: data stays, only additions are limited."""
        return self.all.get(plan or "", self.default) if status in ("active", "trialing", "past_due") else self.default


_COUNT = {
    "workspaces": "SELECT count(*) AS n FROM cloud.workspaces WHERE organization_id = %(org)s",
    # people of the organisation, plus invitations still open (one person counts once)
    "members": "SELECT count(DISTINCT k) AS n FROM ("
               "SELECT u.email_key AS k FROM cloud.organization_members m JOIN cloud.users u ON u.id = m.user_id "
               "WHERE m.organization_id = %(org)s UNION "
               "SELECT i.email_key FROM cloud.invitations i JOIN cloud.workspaces w ON w.id = i.workspace_id "
               "WHERE w.organization_id = %(org)s AND i.accepted_at IS NULL AND i.expires_at > now()) x",
    "bridges": "SELECT count(*) AS n FROM cloud.devices WHERE workspace_id = cloud.current_workspace() AND status <> 'revoked'",
    "printers": "SELECT count(*) AS n FROM workshop.printers WHERE workspace_id = cloud.current_workspace()",
    # files, and what the conversations with the assistant keep of those sent to it
    "storage_mb": "SELECT (coalesce(sum(size), 0)::float8 + workshop.conversations_size()) / 1048576 AS n FROM workshop.files "
                  "WHERE workspace_id = cloud.current_workspace()",
    "assistant_messages": "SELECT coalesce(sum(messages), 0)::bigint AS n FROM cloud.assistant_usage WHERE workspace_id = cloud.current_workspace() "
                          "AND month = date_trunc('month', now() AT TIME ZONE 'UTC')::date",
}


def used(c: psycopg.Connection[Any], key: str, organization_id: str) -> float:
    return c.execute(_COUNT[key], {"org": organization_id}).fetchone()["n"]  # type: ignore[index]


def hold_local_rows(c: psycopg.Connection[Any]) -> None:
    """Until the end of the transaction, no other one gives a row to a record of this workshop's own database:
    a Bridge and an import would each create theirs."""
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('local_rows ' || cloud.current_workspace()::text, 0))")


def require_new_organization(c: psycopg.Connection[Any], plans: "Plans", user_id: str) -> None:
    """The limits are those of an organisation: without this, whoever makes ten of them has ten times the free plan."""
    free = plans.default
    if free.limits["workspaces"] is None:
        return
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (f"{user_id}:organizations",))
    owned = c.execute("SELECT x.plan, x.status FROM cloud.organization_members m LEFT JOIN cloud.subscriptions x ON x.organization_id = m.organization_id "
                      "WHERE m.user_id = %s AND m.role = 'owner'", (user_id,)).fetchall()
    if sum(plans.of(o["plan"], o["status"]).key == free.key for o in owned) >= FREE_ORGANIZATIONS:
        raise LimitReached(tr("Vous avez déjà {0} organisations avec la formule « {1} ». Choisissez une formule supérieure pour l'une d'elles avant d'en créer une autre.", FREE_ORGANIZATIONS, free.name))


def require_room(c: psycopg.Connection[Any], plan: Plan, key: str, organization_id: str, adding: float = 1) -> None:
    """Call it in the transaction that adds something (0: already added); two simultaneous additions wait for each other."""
    limit = plan.limits[key]
    if limit is None:
        return
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (f"{organization_id}:{key}",))
    if used(c, key, organization_id) + adding > limit:
        raise LimitReached(tr("Limite de la formule « {0} » atteinte : {1} {2}.", plan.name, limit, tr(LIMITS[key])))
