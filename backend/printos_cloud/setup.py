"""First settings of a server: a `.env` made from `.env.example`, with its passwords and keys drawn at random.

    docker compose -f deploy/cloud/setup.yaml run --rm setup                              on this computer only
    docker compose -f deploy/cloud/setup.yaml run --rm setup --domain app.example.org     on a server, behind HTTPS
    (the same) --site example.org                                                         with the public web site at that address

`ask` (ask.py) then fills in what only the operator knows; install.sh does both.

An existing `.env` is never touched: its passwords are those of a database.
"""
from __future__ import annotations

import base64
import os
import re
import secrets
from pathlib import Path

from .webpush import new_key

DOMAIN = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
DOWNLOAD = "https://github.com/Nevad-11/print-os/releases/latest"
TO_FILL = ("PRINTOS_CLOUD_SMTP_HOST", "PRINTOS_CLOUD_SMTP_USER", "PRINTOS_CLOUD_SMTP_PASSWORD", "PRINTOS_CLOUD_MAIL_FROM")


def settings(domain: str | None, site: str | None = None) -> dict[str, str]:
    out = {name: secrets.token_hex(24) for name in ("POSTGRES_PASSWORD", "OWNER_PASSWORD", "SERVICE_PASSWORD", "RESTIC_PASSWORD")}
    out |= {"PRINTOS_CLOUD_SECRET_KEY": base64.b64encode(secrets.token_bytes(32)).decode(), "PRINTOS_CLOUD_PUSH_KEY": new_key()}
    if domain:
        out |= {"PRINTOS_CLOUD_ENV": "production", "PRINTOS_CLOUD_PUBLIC_URL": f"https://{domain}", "PRINTOS_CLOUD_SIGNUP": "invite", "PRINTOS_CLOUD_MAILER": "smtp",
                "DOMAIN": domain, "COMPOSE_FILE": "compose.yaml:production.yaml", "COMPOSE_PATH_SEPARATOR": ":"} | dict.fromkeys(TO_FILL, "")
    if domain and site:
        out |= {"COMPOSE_FILE": "compose.yaml:production.yaml:site.yaml", "SITE_DOMAIN": site, "PRINTOS_CLOUD_DOWNLOAD_URL": DOWNLOAD,
                "PRINTOS_CLOUD_TERMS_URL": f"https://{site}/conditions", "PRINTOS_CLOUD_PRIVACY_URL": f"https://{site}/confidentialite",
                "PRINTOS_CLOUD_CONTACT_URL": f"https://{site}/contact"}
    return out


def fill(template: str, values: dict[str, str]) -> str:
    """The template with these values, each on its own line, commented out or not; those it does not know at the end."""
    left = dict(values)

    def line(text: str) -> str:
        m = re.fullmatch(r"#?([A-Z][A-Z0-9_]*)=.*", text)
        return f"{m[1]}={left.pop(m[1])}" if m and m[1] in left else text
    lines = [line(x) for x in template.splitlines()]
    return "\n".join(lines + ([""] if left else []) + [f"{k}={v}" for k, v in left.items()]) + "\n"


def write(folder: Path, domain: str | None = None, site: str | None = None) -> Path:
    if domain is not None and not DOMAIN.fullmatch(domain):
        raise ValueError(f"not a domain name: {domain}")
    if site is not None and (not DOMAIN.fullmatch(site) or not domain or domain == site):
        raise ValueError(f"the site takes a name of its own, and --domain: {site}")
    target = folder / ".env"
    text = fill((folder / ".env.example").read_text(encoding="utf-8"), settings(domain, site))
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)            # refused when it exists
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    made = [target]
    if site and not (folder / "operator.toml").exists():                          # its answers are kept when it is there
        (folder / "operator.toml").write_bytes((folder / "operator.example.toml").read_bytes())
        made.append(folder / "operator.toml")
    if hasattr(os, "chown") and os.geteuid() == 0:                                # made by a container, for whoever owns the folder
        owner = folder.stat()
        for path in made:
            os.chown(path, owner.st_uid, owner.st_gid)
    return target


def run(folder: Path, domain: str | None, site: str | None = None) -> int:
    try:
        write(folder, domain and domain.strip().lower(), site and site.strip().lower())
    except FileExistsError:
        print("deploy/cloud/.env is already there: nothing was changed. Its passwords are those of the database.")
        return 1
    except (OSError, ValueError) as e:
        print(e)
        return 2
    print("deploy/cloud/.env is ready: passwords and keys drawn at random, readable by you only.")
    if domain:
        print("Still to fill in there: " + ", ".join(TO_FILL) + ".\nKeep a copy of PRINTOS_CLOUD_SECRET_KEY and RESTIC_PASSWORD away from this server.")
    return 0
