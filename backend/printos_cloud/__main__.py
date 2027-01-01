"""PRINT OS Cloud, command line.

    python -m printos_cloud setup FOLDER [--domain NAME [--site NAME]]
                                         write FOLDER/.env from its .env.example, passwords and keys drawn at random (setup.py)
    python -m printos_cloud ask FOLDER   ask for what is still blank there: mail provider, backups, who runs the service (ask.py)
    python -m printos_cloud check [--address SITE] [--mail ADDRESS]
                                         look at the server as its visitors do, before it is opened to them (check.py)
    python -m printos_cloud migrate      bring the database up to date (owner role)
    python -m printos_cloud serve        start the service (service role)
    python -m printos_cloud rekey        encrypt the secrets of the workspaces with the first PRINTOS_CLOUD_SECRET_KEY (owner role)
    python -m printos_cloud factor-off ADDRESS
                                         turn off the second factor of someone who lost both the telephone and the recovery codes, once
                                         sure of who asks (owner role); written in the security log
    python -m printos_cloud invite | suspend | restore | plan ADDRESS, or people
                                         who may use the service, and who does (operate.py; owner role)
    python -m printos_cloud verify [--contents]
                                         check that every file known by the database is stored, in the folder or the bucket (owner role)
    python -m printos_cloud push-key     make a PRINTOS_CLOUD_PUSH_KEY, which signs the notifications pushed to telephones
    python -m printos_cloud site FOLDER --operator FILE --address URL [--draft]
                                         write the public web site: plain files, for a web server (site/)
    python -m printos_cloud billing      ask Stripe for the prices of PRINTOS_CLOUD_STRIPE_PRICES, and show them (charges nothing)

Configuration: environment variables, see deploy/cloud/.env.example.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict
from pydantic import ValidationError

from printos.bridge.protocol import MAX_MESSAGE
from printos.core import i18n
from printos.core.i18n import LANGS

from .config import PREFIX, CloudSettings
from .database import migrate
from .storage import contents
from .vault import Vault, read_keys, rekey
from .verify import verify
from .webpush import new_key


def _keep_to_itself() -> None:
    """The programs started on files received from outside (compute.py) run as the same user: without this, one taken over
    by such a file could read the keys of the service in /proc/<pid>/environ or in its memory."""
    if sys.platform == "linux":
        import ctypes
        PR_SET_DUMPABLE = 4
        if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0):
            logging.getLogger("printos.cloud").warning("the memory of the service stays readable by programs of the same user")


def _factor_off(url: str, address: str) -> int:
    import psycopg
    from psycopg.rows import dict_row

    from . import factor
    from .context import security_log
    with psycopg.connect(url, row_factory=dict_row) as c:
        u = c.execute("SELECT id FROM cloud.users WHERE email_key = %s", (address,)).fetchone()
        if not u or not factor.state(c, u["id"])["on"]:
            print("no account with a second factor at this address", file=sys.stderr)
            return 1
        factor.off(c, u["id"])
        c.execute("DELETE FROM cloud.sessions WHERE user_id = %s", (u["id"],))
        security_log(c, "factor.off", user=u["id"], operator=True)
    print("second factor off; the person signs in with their password, then turns it on again")
    return 0


def _billing(s: CloudSettings) -> int:
    from .billing import Billing, StripeError
    from .context import Service
    from .entitlements import Plans
    if not s.stripe_secret_key:
        print("no subscriptions: PRINTOS_CLOUD_STRIPE_SECRET_KEY is empty")
        return 1
    print("LIVE key: people are really charged" if s.stripe_live_key else "test key: nobody is charged")
    try:
        offers = Billing(Service(s, None, Plans(s.plans_file, s.default_plan), None)).offers()  # type: ignore[arg-type]
    except (StripeError, ValueError) as e:
        print(f"Stripe: {e}", file=sys.stderr)
        return 2
    for o in offers:
        print(f"{o['plan']['key']}: {o['amount']} {o['currency']} every {o['every']} {o['interval']}, tax {o['tax']} ({o['price']})")
    missing = set(s.stripe_price_plans) - {o["price"] for o in offers}
    print("\n".join(f"not offered (archived, or not a fixed amount per period): {p}" for p in sorted(missing)), end="\n" if missing else "")
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="printos-cloud")
    ap.add_argument("command", choices=("setup", "ask", "check", "migrate", "serve", "rekey", "billing", "factor-off", "verify", "push-key", "site", "invite", "suspend", "restore", "people", "plan"))
    ap.add_argument("--contents", action="store_true", help="verify: read every file and compare its hash too")
    ap.add_argument("--domain", help="setup: name of the server on the Internet, for HTTPS; without it, this computer only")
    ap.add_argument("--site", help="setup: name of the public web site, with --domain")
    ap.add_argument("--mail", default="", help="check: where to send a message, to see that it arrives")
    ap.add_argument("address", nargs="?", help="factor-off: e-mail address of the account; setup: folder of .env.example; site: folder to write")
    ap.add_argument("--operator", type=Path, default=Path("operator.toml"), help="site: what the operator says of itself, see operator.example.toml")
    ap.add_argument("--address", dest="site_address", help="site, check: address of the public web site, https://…")
    ap.add_argument("--lang", choices=LANGS, default="fr", help="invite: language of the e-mail")
    ap.add_argument("--plan", default="", help="plan: free, pro, business")
    ap.add_argument("--draft", action="store_true", help="site: even with blanks, each page marked as a draft")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)       # one line per file of a bucket otherwise
    if a.command == "setup":
        from .setup import run
        return run(Path(a.address or "."), a.domain, a.site)
    if a.command == "ask":
        from .ask import run as ask
        return ask(Path(a.address or "."))
    if a.command == "push-key":
        print(new_key())
        return 0
    try:
        s = CloudSettings.from_env()
    except ValidationError as e:
        for x in e.errors(include_input=False, include_url=False):
            where = PREFIX + str(x["loc"][0]).upper() if x["loc"] else "configuration"
            print(f"{where}: {x['msg']}", file=sys.stderr)
        return 2
    if a.command == "billing":
        return _billing(s)
    if a.command == "check":
        from .check import Check
        return Check(s, a.site_address or "").run(a.mail)
    if a.command == "site":
        from .site import run as write_site
        if not a.address or not re.fullmatch(r"https?://[\w.:-]+/?", a.site_address or ""):
            print("site FOLDER --operator FILE --address https://…", file=sys.stderr)
            return 2
        return write_site(s, Path(a.address), a.operator, a.site_address, a.draft)
    if a.command != "serve" and not s.owner_database_url:
        print(f"{PREFIX}OWNER_DATABASE_URL is required to {a.command}", file=sys.stderr)
        return 2
    if a.command == "verify":
        good, bad, unknown = verify(s.owner_database_url, contents(s), a.contents, print)
        print(f"files: {good} good, {bad} missing or damaged, {unknown} not in the database")
        return 1 if bad else 0
    if a.command == "factor-off":
        return _factor_off(s.owner_database_url, (a.address or "").strip().lower())
    if a.command in ("invite", "suspend", "restore", "people", "plan"):
        from . import operate
        i18n.brand, i18n._current = s.brand, a.lang
        return operate.run(s, a.command, (a.address or "").strip(), a.plan)
    if a.command == "rekey":
        keys = read_keys(s.secret_key)
        if not keys:
            print(f"{PREFIX}SECRET_KEY is required to rekey", file=sys.stderr)
            return 2
        done, lost = rekey(s.owner_database_url, Vault(keys))
        print(f"encrypted with the first key: {done}" + (f", unreadable with any key given: {lost}" if lost else ""))
        return 1 if lost else 0
    if a.command == "migrate":
        done = migrate(s.owner_database_url, str(conninfo_to_dict(s.database_url)["user"]))
        print("up to date" if not done else "applied: " + ", ".join(done))
        return 0
    # the libraries of the AI providers would read there an account, an address or headers: each workspace has its own
    for name in [k for k in os.environ if k.startswith(("OPENAI_", "ANTHROPIC_"))]:
        del os.environ[name]
    _keep_to_itself()
    import uvicorn

    from .app import create_app
    uvicorn.run(create_app(s), host=s.host, port=s.port, ws_max_size=MAX_MESSAGE, log_config=None, access_log=False, server_header=False,
                proxy_headers=bool(s.trusted_proxies), forwarded_allow_ips=s.trusted_proxies or None, timeout_graceful_shutdown=10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
