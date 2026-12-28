"""What every request handler needs: the service's parts, and who is asking."""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import psycopg
from fastapi import HTTPException, Request
from psycopg.types.json import Jsonb
from starlette.requests import HTTPConnection

from printos.core.config import Settings
from printos.core.i18n import N_, tr
from printos.core.tenancy import Tenant

from . import security
from .access import Access
from .config import CloudSettings
from .database import Database
from .entitlements import Plans
from .held import Opened
from .mailer import Mailer
from .metrics import Metrics
from .vault import Vault

if TYPE_CHECKING:
    from .assistant import WorkspaceRules
    from .automations import Automations
    from .billing import Billing
    from .bridges import Hub
    from .cameras import Cameras
    from .compute import Compute
    from .computing import Computers
    from .push import Push
    from .storage import WorkspaceFiles
    from .workshop_plans import WorkshopPlans


@dataclass
class Service:
    settings: CloudSettings
    db: Database
    plans: Plans
    mailer: Mailer
    hub: "Hub" = None  # type: ignore[assignment]
    files: "WorkspaceFiles" = None  # type: ignore[assignment]
    workshop_plans: "WorkshopPlans" = None  # type: ignore[assignment]
    automations: "Automations" = None  # type: ignore[assignment]
    cameras: "Cameras" = None  # type: ignore[assignment]
    assistant: "WorkspaceRules" = None  # type: ignore[assignment]
    compute: "Compute" = None  # type: ignore[assignment]
    computers: "Computers" = None  # type: ignore[assignment]
    vault: Vault | None = None
    billing: "Billing | None" = None
    push: "Push | None" = None
    metrics: Metrics = field(default_factory=Metrics)
    opened: Opened = field(default_factory=Opened)

    def offers(self, module: str) -> bool:
        """Without a key to encrypt those of the providers, the service has no assistant."""
        return module != "assistant" or self.vault is not None

    def tenant(self, workspace_id: str, lang: str, timezone: str = "UTC", user_id: str | None = None) -> Tenant:
        """The engine working for one workspace, with a folder of its own."""
        folder = self.settings.data_dir / "workspaces" / workspace_id
        return Tenant(workspace_id, Settings(data_dir=folder, token="", start_background=False), lang, user_id, timezone)

    def background_tenant(self, workspace_id: str) -> Tenant | None:
        """For work nobody asked for (Bridge events, timers): the workspace's own language."""
        with self.db.tx() as c:
            r = c.execute("SELECT lang, timezone FROM cloud.workspaces WHERE id = %s", (workspace_id,)).fetchone()
        return self.tenant(workspace_id, r["lang"], r["timezone"]) if r else None


@dataclass(frozen=True)
class User:
    id: str
    email: str
    name: str
    lang: str
    verified: bool
    session_id: str


def service(request: Request) -> Service:
    return request.app.state.service


def current_user(request: Request) -> User:
    u = getattr(request.state, "user", None)
    if u is None:
        raise HTTPException(401, tr("Connectez-vous pour continuer."))
    return u


def current_access(request: Request) -> Access:
    """Set by the workspace middleware (app.py) after checking membership; absent = not a workspace route."""
    a = getattr(request.state, "access", None)
    if a is None:
        raise HTTPException(404, tr("Espace de travail introuvable"))
    return a


NOT_ALLOWED = N_("Votre rôle dans cet espace ne permet pas cette action.")


def require(permission: str) -> Any:
    def check(request: Request) -> Access:
        a = current_access(request)
        if permission not in a.permissions:
            raise HTTPException(403, tr(NOT_ALLOWED))
        return a
    return check


def limit(s: Service, key: str, times: int, seconds: int) -> None:
    with s.db.tx() as c:              # its own transaction: a refused attempt still counts
        try:
            security.hit(c, key, times, seconds)
            too_many = None
        except security.TooMany as e:
            too_many = e
    if too_many:
        raise too_many


def client_ip(request: HTTPConnection) -> str:
    return request.client.host if request.client else "?"


def visitor(request: HTTPConnection) -> str:
    """Whom the attempts are counted for. By IPv6 a subscriber holds a whole network (/64) and may use another address of it at each attempt."""
    ip = client_ip(request)
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 4:
        return ip
    return str(a.ipv4_mapped or ipaddress.ip_network((int(a) >> 64 << 64, 64)))


def security_log(c: psycopg.Connection[Any], action: str, *, user: str | None = None, organization: str | None = None,
                 workspace: str | None = None, device: str | None = None, ip: str | None = None, **details: Any) -> None:
    c.execute("INSERT INTO cloud.security_log(user_id, organization_id, workspace_id, device_id, action, ip, details) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s)", (user, organization, workspace, device, action, ip, Jsonb(details)))
