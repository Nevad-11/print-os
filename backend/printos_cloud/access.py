"""Who may do what. Roles give permissions; every route asks for one; nothing else decides."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg

from .entitlements import Plan, Plans

READ = "workshop.read"
WRITE = "workshop.write"                 # stock, prints, maintenance, post-processing…
COMMAND = "printers.command"             # physical action on a machine
CAMERAS = "cameras.view"                 # see the workshop through its cameras: not everyone who reads the records
PRINTERS = "printers.manage"             # add, rename, remove a printer
DEVICES = "devices.manage"               # associate and revoke Bridges
MEMBERS = "members.manage"
WORKSPACE = "workspace.manage"           # rename, export, delete
ASSISTANT = "assistant.use"              # talk to the assistant: it reads the records and spends the workspace's tokens
AUTOMATIONS = "automations.manage"       # scenarios: they write to the members and to other servers

VIEWER = frozenset({READ})
OPERATOR = VIEWER | {WRITE, COMMAND, CAMERAS, ASSISTANT}
ADMIN = OPERATOR | {PRINTERS, DEVICES, MEMBERS, WORKSPACE, AUTOMATIONS}
ROLES: dict[str, frozenset[str]] = {"viewer": VIEWER, "operator": OPERATOR, "admin": ADMIN}

# organisation
ORG_WORKSPACES = "organization.workspaces"
ORG_BILLING = "organization.billing"
ORG_PEOPLE = "organization.people"      # its name, who owns it, who pays, who leaves
ORG_SECURITY = "organization.security"  # what is asked of everybody who enters
ORG_ROLES: dict[str, frozenset[str]] = {
    "owner": frozenset({ORG_WORKSPACES, ORG_BILLING, ORG_PEOPLE, ORG_SECURITY}), "admin": frozenset({ORG_WORKSPACES}),
    "billing": frozenset({ORG_BILLING}), "member": frozenset(),
}


@dataclass(frozen=True)
class Access:
    workspace_id: str
    workspace: str
    timezone: str
    organization_id: str
    organization: str
    role: str
    plan: Plan
    locked: bool = False                # a member, but without the second factor that the organisation asks for

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset() if self.locked else ROLES[self.role]

    def public(self) -> dict[str, Any]:
        return {"id": self.workspace_id, "name": self.workspace, "timezone": self.timezone, "role": self.role,
                "organization": {"id": self.organization_id, "name": self.organization},
                "locked": self.locked, "permissions": sorted(self.permissions), "plan": self.plan.public()}


# of the organisation `o` and the person `om.user_id`
WITHOUT_FACTOR = "(o.factor_required AND NOT EXISTS (SELECT 1 FROM cloud.user_factors f WHERE f.user_id = om.user_id AND f.confirmed_at IS NOT NULL))"

_SQL = ("SELECT w.id, w.name, w.timezone, w.organization_id, o.name AS organization, s.plan, s.status, "
        "CASE WHEN om.role IN ('owner','admin') THEN 'admin' ELSE wm.role END AS role, " + WITHOUT_FACTOR + " AS locked "
        "FROM cloud.workspaces w JOIN cloud.organizations o ON o.id = w.organization_id "
        "JOIN cloud.organization_members om ON om.organization_id = o.id AND om.user_id = %(user)s "
        "LEFT JOIN cloud.workspace_members wm ON wm.workspace_id = w.id AND wm.user_id = %(user)s "
        "LEFT JOIN cloud.subscriptions s ON s.organization_id = o.id "
        "WHERE (om.role IN ('owner','admin') OR wm.role IS NOT NULL)")


def _access(r: dict[str, Any], plans: Plans) -> Access:
    return Access(r["id"], r["name"], r["timezone"], r["organization_id"], r["organization"], r["role"],
                  plans.of(r["plan"], r["status"]), r["locked"])


def plan_of(c: psycopg.Connection[Any], workspace_id: str, plans: Plans) -> tuple[Plan, str]:
    """(plan, organisation) of a workspace, for a write that no route checked beforehand."""
    r = c.execute("SELECT w.organization_id, s.plan, s.status FROM cloud.workspaces w LEFT JOIN cloud.subscriptions s "
                  "ON s.organization_id = w.organization_id WHERE w.id = %s", (workspace_id,)).fetchone()
    if r is None:
        raise RuntimeError("workspace deleted")
    return plans.of(r["plan"], r["status"]), r["organization_id"]


def workspaces_of(c: psycopg.Connection[Any], user_id: str, plans: Plans) -> list[Access]:
    return [_access(r, plans) for r in c.execute(_SQL + " ORDER BY o.name, w.name", {"user": user_id})]


def access_to(c: psycopg.Connection[Any], user_id: str, workspace_id: str, plans: Plans) -> Access | None:
    """None for a workspace that does not exist and for one of someone else: the answer is the same."""
    r = c.execute(_SQL + " AND w.id = %(ws)s", {"user": user_id, "ws": workspace_id}).fetchone()
    return _access(r, plans) if r else None
