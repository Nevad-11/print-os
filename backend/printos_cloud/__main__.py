"""PRINT OS Cloud, command line.

    python -m printos_cloud migrate      bring the database up to date (owner role)
    python -m printos_cloud serve        start the service (service role)

Configuration: environment variables, see deploy/cloud/.env.example.
"""
from __future__ import annotations

import argparse
import logging
import sys

from psycopg.conninfo import conninfo_to_dict
from pydantic import ValidationError

from printos.bridge.protocol import MAX_MESSAGE

from .config import PREFIX, CloudSettings
from .database import migrate


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="printos-cloud")
    ap.add_argument("command", choices=("migrate", "serve"))
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        s = CloudSettings.from_env()
    except ValidationError as e:
        for x in e.errors(include_input=False, include_url=False):
            where = PREFIX + str(x["loc"][0]).upper() if x["loc"] else "configuration"
            print(f"{where}: {x['msg']}", file=sys.stderr)
        return 2
    if a.command == "migrate":
        if not s.owner_database_url:
            print(f"{PREFIX}OWNER_DATABASE_URL is required to migrate", file=sys.stderr)
            return 2
        done = migrate(s.owner_database_url, str(conninfo_to_dict(s.database_url)["user"]))
        print("up to date" if not done else "applied: " + ", ".join(done))
        return 0
    import uvicorn

    from .app import create_app
    uvicorn.run(create_app(s), host=s.host, port=s.port, ws_max_size=MAX_MESSAGE, log_config=None, access_log=False, server_header=False,
                proxy_headers=bool(s.trusted_proxies), forwarded_allow_ips=s.trusted_proxies or None, timeout_graceful_shutdown=10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
