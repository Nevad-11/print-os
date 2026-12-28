"""Command line of the Bridge.

    python -m printos.bridge pair K7QXP-2M9TR --cloud https://…     associate with a workspace
    python -m printos.bridge run                                    follow the printers and stay linked
    python -m printos.bridge status | unpair
    python -m printos.bridge printers list | scan | add | remove N | code N
    python -m printos.bridge allow machine_control                  let the cloud pause, resume and stop prints
    python -m printos.bridge allow remote_prints                    let it send files to the printers and start them
    python -m printos.bridge allow manual_control                   let it move, heat and calibrate the machines, and run their macros
    python -m printos.bridge allow printer_files                    let it list and delete the files kept on the printers
    python -m printos.bridge allow cameras                          let it show the printers' cameras while someone watches
    python -m printos.bridge allow timelapses                       let it start timelapses, and keep the films finished from then on
    python -m printos.bridge allow failure_watch                    let it set the failure watch, and send it its alerts with their picture
    python -m printos.bridge allow computing                        let it slice its models with the OrcaSlicer of this computer
    python -m printos.bridge allow library                          let it copy the models, the photos and the assistant's notes of this computer
"""
from __future__ import annotations

import argparse
import getpass
import logging
import os
import signal
import socket
import sys
import threading
from pathlib import Path

from ..core import db
from ..core.config import APP_VERSION, Settings, default_data_dir, extend_tool_path, set_settings
from ..core.i18n import tr
from .protocol import DEFAULT_POLICY


def default_dir() -> Path:
    if os.environ.get("PRINTOS_BRIDGE_DATA_DIR"):
        return Path(os.environ["PRINTOS_BRIDGE_DATA_DIR"])
    d = default_data_dir()
    return d.with_name(d.name + "-bridge")          # never the desktop application's folder


def _yes(question: str) -> bool:
    return input(f"{question} [{tr('o/N')}] ").strip().lower() in ("o", "oui", "y", "yes", "s", "si", "sí")


def cmd_pair(a: argparse.Namespace) -> int:
    from . import pairing
    from .store import BridgeStore
    store = BridgeStore()
    origin = pairing.cloud_origin(a.cloud)
    who = pairing.check_code(origin, a.code)
    print(tr("Ce code associe le Bridge à l'espace « {0} » de « {1} » ({2}).", who["workspace"], who["organization"], origin))
    print(tr("Ses membres verront l'état des imprimantes suivies par ce Bridge. Les codes d'accès restent ici."))
    if not a.yes and not _yes(tr("Continuer ?")):
        print(tr("Annulé."))
        return 1
    r = pairing.pair(store, origin, a.code, a.name or socket.gethostname()[:80])
    print(tr("Empreinte de ce Bridge : {0}", r["fingerprint"]))
    print(tr("Vérifiez qu'elle est identique dans PRINT OS Cloud › Bridges, approuvez-le, puis lancez : {0}",
             "python -m printos.bridge run"))
    return 0


def cmd_unpair(a: argparse.Namespace) -> int:
    from .pairing import unpair
    from .store import BridgeStore
    unpair(BridgeStore())
    print(tr("Bridge dissocié. Révoquez-le aussi dans PRINT OS Cloud › Bridges."))
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    from .pairing import own_fingerprint
    from .store import BridgeStore
    store = BridgeStore()
    link = store.link
    if not link:
        print(tr("Non associé"))
        return 1
    print(tr("Associé à « {0} » de « {1} » ({2})", link["workspace"], link["organization"], link["cloud"]))
    print(tr("Empreinte de ce Bridge : {0}", own_fingerprint()))
    print(tr("Événements en attente d'envoi : {0}", store.count()))
    for k, v in store.policy.items():
        print(f"  {k}: {tr('autorisé') if v else tr('refusé')}")
    return 0


def cmd_allow(a: argparse.Namespace) -> int:
    from .store import BridgeStore
    BridgeStore().allow(a.what, a.command == "allow")
    db.audit("user", f"bridge.{a.command}", {"what": a.what})
    print(f"{a.what}: {tr('autorisé') if a.command == 'allow' else tr('refusé')}")
    return 0


def cmd_printers(a: argparse.Namespace) -> int:
    from ..api.schemas import PrinterIn
    from ..core.secrets import secrets_store
    from ..modules import registry
    from ..printers import drivers
    from ..printers.adapters import secret_name
    from ..printers.discovery import discover_all
    if a.action == "list":
        for p in registry.printers.list(limit=500):
            print(f"{p['id']:>4}  {p['name']}  ({p['kind']}, {p['connection'].get('type')})")
    elif a.action == "scan":
        for f in discover_all(3.0, True)["found"]:
            c = f["connection"]
            print(f"  {c['type']:<10} {c.get('base_url') or c.get('host') or c.get('port_name') or ''}  {f.get('name') or ''}"
                  + (f"  ({tr('déjà ajoutée')})" if f["known"] else ""))
    elif a.action == "add":
        d = drivers.get(a.type or "")
        if not d or not a.name or not a.kind:
            print(tr("À préciser : --name, --kind (fdm ou resin), --type et les champs --set clé=valeur. Types : {0}",
                     ", ".join(x.id for x in drivers.all_drivers())), file=sys.stderr)
            return 2
        conn = {"type": d.id} | dict(x.split("=", 1) for x in a.set)
        p = registry.printers.create(PrinterIn(name=a.name, kind=a.kind, connection=conn).model_dump())
        secret = next((f for f in d.fields if f.secret), None)
        if secret and not sys.stdin.isatty():
            if secret.required:
                print(tr("Code d'accès à saisir ensuite : {0}", f"printers code {p['id']}"))
        elif secret and (v := getpass.getpass(f"{tr(secret.label)}{'' if secret.required else ' (' + tr('facultatif') + ')'} : ")):
            secrets_store.set(secret_name(p["id"]), v)
        db.audit("user", "printer.create", {"id": p["id"]})
        print(tr("Imprimante {0} ajoutée : {1}", p["id"], p["name"]))
    elif a.id is None:
        print(tr("Numéro de l'imprimante manquant"), file=sys.stderr)
        return 2
    elif a.action == "code":
        p = registry.printers.get(a.id)
        secrets_store.set(secret_name(a.id), getpass.getpass(tr("Code d'accès de {0} : ", p["name"])))
        print(tr("Enregistré. Relancez le Bridge pour l'utiliser."))
    elif a.action == "remove":
        p = registry.printers.delete(a.id)
        secrets_store.delete(secret_name(a.id))
        db.audit("user", "printer.delete", {"id": a.id, "name": p["name"]})
        print(tr("Imprimante retirée : {0}", p["name"]))
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    from ..camera.hub import hub
    from ..camera.timelapse import timelapses
    from ..camera.watch import watch
    from ..core.config import get_settings
    from ..core.events import bus
    from ..main import lock_data_dir
    from ..printers.monitor import monitor
    from .link import BridgeLink
    from .store import BridgeStore
    if not lock_data_dir(get_settings().data_dir, wait=2.0):
        print(tr("Un Bridge utilise déjà ce dossier."), file=sys.stderr)
        return 3
    extend_tool_path()
    store = BridgeStore()
    if not store.link:
        print(tr("Ce Bridge n'est associé à aucun espace : les imprimantes sont suivies localement seulement."), file=sys.stderr)
    stop = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())
    link = BridgeLink(store)
    bus.start()
    timelapses.start_listening()
    watch.start_listening()
    link.start()
    monitor.start_all()
    print(f"PRINT OS Bridge {APP_VERSION}", flush=True)
    while not stop.wait(0.5):
        pass
    link.stop()
    timelapses.shutdown()
    watch.shutdown()
    hub.stop_all()                       # before the monitor: a printer is told that its camera is free again
    monitor.stop_all()
    bus.drain(2)
    bus.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="printos-bridge", description="PRINT OS Bridge")
    ap.add_argument("--data-dir", type=Path, default=default_dir())
    ap.add_argument("--verbose", action="store_true")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("pair")
    s.add_argument("code")
    s.add_argument("--cloud", default=os.environ.get("PRINTOS_BRIDGE_CLOUD"), required="PRINTOS_BRIDGE_CLOUD" not in os.environ)
    s.add_argument("--name")
    s.add_argument("--yes", action="store_true", help="no question (the workspace is still printed)")
    for name in ("run", "status", "unpair"):
        sub.add_parser(name)
    for name in ("allow", "deny"):
        sub.add_parser(name).add_argument("what", choices=tuple(DEFAULT_POLICY))
    s = sub.add_parser("printers")
    s.add_argument("action", choices=("list", "scan", "add", "remove", "code"))
    s.add_argument("id", type=int, nargs="?")
    s.add_argument("--name")
    s.add_argument("--kind", choices=("fdm", "resin"))
    s.add_argument("--type")
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="connection field, e.g. base_url=http://192.168.1.20:7125")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose or a.command == "run" else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)       # one line per printer and per poll otherwise
    # its own keyring entries: printer 1 here and printer 1 of the application on this computer are not the same
    set_settings(Settings(data_dir=a.data_dir, keyring="PrintOS Bridge"))
    db.init_db()
    from .pairing import PairingError
    handler = {"pair": cmd_pair, "unpair": cmd_unpair, "status": cmd_status, "allow": cmd_allow, "deny": cmd_allow,
               "printers": cmd_printers, "run": cmd_run}[a.command]
    try:
        return handler(a)
    except (PairingError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
