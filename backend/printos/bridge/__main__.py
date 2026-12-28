"""Command line of the Bridge.

The packaged program is called printos-bridge. Without a command, it asks the questions of `setup`.

    python -m printos.bridge setup                                  all of what follows, by questions
    python -m printos.bridge pair K7QXP-2M9TR --cloud https://…     associate with a workspace
    python -m printos.bridge run                                    follow the printers and stay linked
    python -m printos.bridge stop | status | unpair
    python -m printos.bridge autostart on | off | status            start it with this computer, in the background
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
    python -m printos.bridge allow assistant                        let its assistant ask the AI models of this computer…
    python -m printos.bridge ai http://localhost:11434/v1 [--key]   …those of this server (Ollama, LM Studio, vLLM); `ai off`: none
"""
from __future__ import annotations

import argparse
import getpass
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
from pathlib import Path

from ..core import db
from ..core.config import APP_VERSION, Settings, default_data_dir, extend_tool_path, set_settings
from ..core.i18n import tr
from .autostart import packaged, program
from .protocol import DEFAULT_POLICY

log = logging.getLogger("printos.bridge")


def default_dir() -> Path:
    if os.environ.get("PRINTOS_BRIDGE_DATA_DIR"):
        return Path(os.environ["PRINTOS_BRIDGE_DATA_DIR"])
    d = default_data_dir()
    return d.with_name(d.name + "-bridge")          # never the desktop application's folder


def cmd_setup(a: argparse.Namespace) -> int:
    from .setup import guide
    try:
        code = cmd_run(a) if guide(a.data_dir) else 0
    except (EOFError, KeyboardInterrupt):
        print()
        code = 1
    if sys.platform == "win32" and packaged():              # opened with a double click: its window closes with it
        try:
            input(tr("Entrée pour fermer cette fenêtre."))
        except (EOFError, KeyboardInterrupt):
            pass
    return code


def cmd_pair(a: argparse.Namespace) -> int:
    from . import pairing
    from .setup import accept
    from .store import BridgeStore
    if not accept(BridgeStore(), pairing.cloud_origin(a.cloud), a.code, a.name, a.yes):
        return 1
    print(tr("Vérifiez qu'elle est identique dans PRINT OS Cloud › Bridges, approuvez-le, puis lancez : {0}", f"{program()} run"))
    return 0


def cmd_unpair(a: argparse.Namespace) -> int:
    from .pairing import unpair
    from .store import BridgeStore
    unpair(BridgeStore())
    print(tr("Bridge dissocié. Révoquez-le aussi dans PRINT OS Cloud › Bridges."))
    return 0


def _running(folder: Path, wait: float = 0.0) -> bool:
    from .. import main as engine
    if not engine.lock_data_dir(folder, wait):
        return True
    engine._data_lock.close()                             # taken only to know
    return False


def cmd_stop(a: argparse.Namespace) -> int:
    from .store import BridgeStore
    BridgeStore().set("stop", True)                       # read by the one that runs; the next one starts afresh
    if _running(a.data_dir, 20):
        print(tr("Le Bridge ne s'est pas arrêté."), file=sys.stderr)
        return 1
    print(tr("Le Bridge est arrêté."))
    return 0


def cmd_autostart(a: argparse.Namespace) -> int:
    from . import autostart
    from .setup import start_with_computer
    if a.what == "on":
        start_with_computer(a.data_dir)
    elif a.what == "off":
        autostart.turn_off()
        db.audit("user", "bridge.autostart", {"on": False})
        print(tr("Le Bridge ne démarrera plus avec cet ordinateur."))
        return cmd_stop(a)
    else:
        line = autostart.registered()
        print(tr("Démarre avec cet ordinateur : {0}", line) if line else tr("Ne démarre pas avec cet ordinateur."))
        return 0 if line else 1
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    from .autostart import registered
    from .pairing import own_fingerprint
    from .store import BridgeStore
    store = BridgeStore()
    print(tr("Démarre avec cet ordinateur : {0}", tr("oui") if registered() else tr("non")))
    print(tr("Tourne en ce moment : {0}", tr("oui") if _running(a.data_dir) else tr("non")))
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
    from .setup import allow
    from .store import BridgeStore
    allow(BridgeStore(), a.what, a.command == "allow")
    print(f"{a.what}: {tr('autorisé') if a.command == 'allow' else tr('refusé')}")
    return 0


def cmd_ai(a: argparse.Namespace) -> int:
    from .setup import use_models
    if a.address == "off":
        use_models(None)
        return 0
    use_models(a.address, getpass.getpass(tr("Clé de ce serveur : ")) if a.key else None)
    return 0


def cmd_printers(a: argparse.Namespace) -> int:
    from ..core.secrets import secrets_store
    from ..modules import registry
    from ..printers import drivers
    from ..printers.adapters import secret_name
    from ..printers.discovery import discover_all
    from .setup import add_printer
    from .store import BridgeStore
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
        add_printer(BridgeStore(), a.name, a.kind, {"type": d.id} | dict(x.split("=", 1) for x in a.set))
    elif a.id is None:
        print(tr("Numéro de l'imprimante manquant"), file=sys.stderr)
        return 2
    elif a.action == "code":
        p = registry.printers.get(a.id)
        secrets_store.set(secret_name(a.id), getpass.getpass(tr("Code d'accès de {0} : ", p["name"])))
        BridgeStore().printer_changed(a.id)
        print(tr("Enregistré"))
    elif a.action == "remove":
        p = registry.printers.delete(a.id)
        secrets_store.delete(secret_name(a.id))
        BridgeStore().printer_changed(a.id)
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
    logging.getLogger().setLevel(logging.INFO)            # after `setup`, whose questions come without it
    extend_tool_path()
    store = BridgeStore()
    store.set("stop", False)
    store.changed_printers()                              # all of them are read below
    if store.link and a.command == "run" and a.background:
        _await_keyring()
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
    while not stop.wait(0.5) and not store.get("stop"):
        for pid in store.changed_printers():              # added, removed or given a code by another command
            monitor.sync(pid)
    link.stop()
    timelapses.shutdown()
    watch.shutdown()
    hub.stop_all()                       # before the monitor: a printer is told that its camera is free again
    monitor.stop_all()
    bus.drain(2)
    bus.stop()
    return 0


def _await_keyring() -> None:
    """Started with the computer, it may come before the session's keyring, which holds its key and the printers' codes."""
    from .pairing import private_key
    for _ in range(30):
        try:
            private_key()
            return
        except Exception:  # noqa: BLE001 - not open yet, or still locked: whatever the system says of it
            time.sleep(2)


def _to_the_background(folder: Path) -> None:
    """No window, and what it says in a file: nobody is there to read it."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.FreeConsole()
        sys.stdin, sys.stdout, sys.stderr = open(os.devnull), open(os.devnull, "w", encoding="utf-8"), open(os.devnull, "w", encoding="utf-8")
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    f = logging.handlers.RotatingFileHandler(folder / "logs" / "bridge.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    f.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(f)
    log.info("PRINT OS Bridge %s", APP_VERSION)


def main(argv: list[str] | None = None) -> int:
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")               # an old Windows code page does not have all of our signs
    ap = argparse.ArgumentParser(prog="printos-bridge", description="PRINT OS Bridge")
    ap.add_argument("--data-dir", type=Path, default=default_dir())
    ap.add_argument("--verbose", action="store_true")
    sub = ap.add_subparsers(dest="command")
    s = sub.add_parser("pair")
    s.add_argument("code")
    s.add_argument("--cloud", default=os.environ.get("PRINTOS_BRIDGE_CLOUD"), required="PRINTOS_BRIDGE_CLOUD" not in os.environ)
    s.add_argument("--name")
    s.add_argument("--yes", action="store_true", help="no question (the workspace is still printed)")
    sub.add_parser("run").add_argument("--background", action="store_true", help="no window; its log is in the data folder (logs/bridge.log)")
    for name in ("setup", "stop", "status", "unpair"):
        sub.add_parser(name)
    sub.add_parser("autostart").add_argument("what", choices=("on", "off", "status"))
    for name in ("allow", "deny"):
        sub.add_parser(name).add_argument("what", choices=tuple(DEFAULT_POLICY))
    s = sub.add_parser("ai")
    s.add_argument("address", help="of a server with the protocol of OpenAI, or `off`")
    s.add_argument("--key", action="store_true", help="asks for the key that this server wants")
    s = sub.add_parser("printers")
    s.add_argument("action", choices=("list", "scan", "add", "remove", "code"))
    s.add_argument("id", type=int, nargs="?")
    s.add_argument("--name")
    s.add_argument("--kind", choices=("fdm", "resin"))
    s.add_argument("--type")
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="connection field, e.g. base_url=http://192.168.1.20:7125")
    a = ap.parse_args(argv)
    if a.command is None:                                 # opened as it is: questions, if someone is there to answer
        from .setup import someone
        if not someone():
            ap.error("a command is needed")
        a.command = "setup"
    a.data_dir = a.data_dir.resolve()
    logging.basicConfig(level=logging.INFO if a.verbose or a.command == "run" else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)       # one line per printer and per poll otherwise
    # its own keyring entries: printer 1 here and printer 1 of the application on this computer are not the same
    set_settings(Settings(data_dir=a.data_dir, keyring="PrintOS Bridge"))
    if a.command == "run" and a.background:
        _to_the_background(a.data_dir)
    db.init_db()
    from .pairing import PairingError
    handler = {"setup": cmd_setup, "stop": cmd_stop, "autostart": cmd_autostart, "pair": cmd_pair, "unpair": cmd_unpair, "status": cmd_status, "allow": cmd_allow, "deny": cmd_allow,
               "printers": cmd_printers, "ai": cmd_ai, "run": cmd_run}[a.command]
    try:
        return handler(a)
    except (PairingError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception:
        log.exception("stopped")                          # in the background, the only place where it can be read
        raise


if __name__ == "__main__":
    sys.exit(main())
