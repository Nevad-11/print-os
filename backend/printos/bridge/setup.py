"""The Bridge installed by answering questions, for a workshop computer without the application: what a double click on
the packaged program opens. Nothing is allowed, added or started with the computer without an answer; run again later,
it starts from what is already set. Each step is a command of its own as well (__main__.py)."""
from __future__ import annotations

import getpass
import os
import socket
import sys
from pathlib import Path
from typing import Any

import httpx

from ..core import db
from ..core.config import APP_VERSION
from ..core.i18n import N_, tr
from . import autostart, pairing
from .protocol import DEFAULT_POLICY
from .store import BridgeStore

PERMISSIONS = {
    "discovery": N_("rechercher des imprimantes sur ce réseau et les ajouter"),
    "machine_control": N_("mettre en pause, reprendre et arrêter une impression"),
    "manual_control": N_("déplacer, chauffer et calibrer une machine, lancer ses macros"),
    "remote_prints": N_("envoyer un fichier tranché à une imprimante et lancer l'impression"),
    "printer_files": N_("voir et supprimer les fichiers gardés dans les imprimantes"),
    "cameras": N_("voir en direct les caméras des imprimantes"),
    "timelapses": N_("lancer des timelapses, les régler et garder les films terminés"),
    "failure_watch": N_("régler la surveillance des échecs et recevoir ses alertes avec leur photo"),
    "computing": N_("faire trancher et simuler des modèles par cet ordinateur (OrcaSlicer, CalculiX)"),
    "library": N_("copier dans l'espace les modèles 3D, les photos et les notes de l'assistant"),
    "assistant": N_("poser leurs questions aux modèles d'IA de cet ordinateur (Ollama, LM Studio…)"),
}
_MOVES = N_("Une machine peut alors chauffer et bouger sans personne devant elle : convenez de qui vérifie qu'elle est libre et surveillée.")
_FILMS = N_("Prévenez les personnes qui passent devant ces caméras.")
RISKS = {"machine_control": _MOVES, "manual_control": _MOVES, "remote_prints": _MOVES, "cameras": _FILMS, "timelapses": _FILMS, "failure_watch": _FILMS}


def someone() -> bool:
    """Someone is at the keyboard. Windows says of its empty input (NUL) that it is a terminal, which it is not."""
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt
    mode = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno())), ctypes.byref(mode)))


def yes(question: str) -> bool:
    return input(f"{question} [{tr('o/N')}] ").strip().lower() in ("o", "oui", "y", "yes", "s", "si", "sí")


def _numbers(question: str, among: int) -> list[int]:
    """The lines chosen among 1…n; asked again when one is not in the list. Nothing typed: none."""
    while True:
        words = input(f"{question} ").replace(",", " ").split()
        if all(w.isdigit() and 1 <= int(w) <= among for w in words):
            return [int(w) - 1 for w in dict.fromkeys(words)]
        print(tr("Des numéros de la liste, séparés par des espaces."))


def accept(store: BridgeStore, origin: str, code: str, name: str | None, sure: bool = False) -> bool:
    """The code is used once the person has read whose workspace it is. False: they said no."""
    who = pairing.check_code(origin, code)
    print(tr("Ce code associe le Bridge à l'espace « {0} » de « {1} » ({2}).", who["workspace"], who["organization"], origin))
    print(tr("Ses membres verront l'état des imprimantes suivies par ce Bridge. Les codes d'accès restent ici."))
    if not sure and not yes(tr("Continuer ?")):
        print(tr("Annulé."))
        return False
    print(tr("Empreinte de ce Bridge : {0}", pairing.pair(store, origin, code, name or socket.gethostname()[:80])["fingerprint"]))
    return True


def _associate(store: BridgeStore) -> bool:
    print(tr("Dans PRINT OS Cloud, ouvrez Bridges › Associer un Bridge : la page affiche une adresse et un code."))
    usual = os.environ.get("PRINTOS_BRIDGE_CLOUD", "")
    while True:
        cloud = input(f"{tr('Adresse')}{f' [{usual}]' if usual else ''} : ").strip() or usual
        code = input(f"{tr('Code')} : ").strip()
        if not cloud or not code:
            print(tr("Annulé."))
            return False
        try:
            if not accept(store, pairing.cloud_origin(cloud), code, None):
                return False
        except pairing.PairingError as e:
            print(e)
            usual = cloud
            continue
        print(tr("Comparez-la avec celle de PRINT OS Cloud › Bridges, puis approuvez ce Bridge là-bas."))
        return True


def add_printer(store: BridgeStore, name: str, kind: str, connection: dict[str, Any]) -> dict[str, Any]:
    """Added here, its access code asked for at the keyboard and kept on this computer."""
    from ..api.schemas import PrinterIn
    from ..core.secrets import secrets_store
    from ..modules import registry
    from ..printers import drivers
    from ..printers.adapters import secret_name
    p = registry.printers.create(PrinterIn(name=name, kind=kind, connection=connection).model_dump())
    d = drivers.get(connection["type"])
    secret = next((f for f in d.fields if f.secret), None) if d else None
    if secret and not someone():
        if secret.required:
            print(tr("Code d'accès à saisir ensuite : {0}", f"printers code {p['id']}"))
    elif secret and (v := getpass.getpass(f"{tr(secret.label)}{'' if secret.required else ' (' + tr('facultatif') + ')'} : ")):
        secrets_store.set(secret_name(p["id"]), v)
    store.printer_changed(p["id"])
    db.audit("user", "printer.create", {"id": p["id"]})
    print(tr("Imprimante {0} ajoutée : {1}", p["id"], p["name"]))
    return p


def _printers(store: BridgeStore) -> None:
    from ..modules import registry
    from ..printers import drivers
    from ..printers.discovery import discover_all
    have = registry.printers.list(limit=500)
    if have:
        print(tr("Imprimantes suivies : {0}", ", ".join(p["name"] for p in have)))
    if not yes(tr("Chercher les imprimantes de ce réseau ?")):
        return
    found = [f for f in discover_all(3.0, True)["found"] if not f["known"]]
    if not found:
        print(tr("Aucune nouvelle imprimante trouvée. Vérifiez qu'elles sont allumées et sur le même réseau."))
        return
    for i, f in enumerate(found, 1):
        c, d = f["connection"], drivers.get(f["connection"]["type"])
        print(f"  {i}. {f.get('name') or ''}  ({tr(d.name) if d else c['type']}, {c.get('base_url') or c.get('host') or c.get('port_name') or ''})")
    for i in _numbers(tr("Numéros à ajouter, séparés par des espaces (Entrée : aucune) :"), len(found)):
        c = found[i]["connection"]
        usual, d = str(found[i].get("name") or c["type"])[:120], drivers.get(c["type"])
        name = input(f"{i + 1}. {tr('Nom')} [{usual}] : ").strip() or usual
        kinds = d.kinds if d else ("fdm", "resin")
        kind = kinds[0] if len(kinds) == 1 else "resin" if input(tr("Filament (f) ou résine (r) ?") + " [f] ").strip().lower().startswith("r") else "fdm"
        try:
            add_printer(store, name, kind, c)
        except ValueError as e:
            print(e)


def _permissions(store: BridgeStore) -> None:
    keys = [k for k in PERMISSIONS if k in DEFAULT_POLICY]
    while True:
        print("\n" + tr("Depuis le cloud, les membres de l'espace peuvent :"))
        for i, k in enumerate(keys, 1):
            print(f" {i:>2}. [{'x' if store.policy[k] else ' '}] {tr(PERMISSIONS[k])}")
        chosen = _numbers(tr("Numéros à changer, séparés par des espaces (Entrée : garder ainsi) :"), len(keys))
        if not chosen:
            return
        for k in (keys[i] for i in chosen):
            on = not store.policy[k]
            if on and k in RISKS:
                print(f"{tr(PERMISSIONS[k])} — {tr(RISKS[k])}")
                if not yes(tr("Autoriser ?")):
                    continue
            allow(store, k, on)
            if on and k == "assistant":
                _models()


OLLAMA = "http://localhost:11434/v1"


def _models() -> None:
    from .ai import servers
    if servers():
        return
    address = input(f"{tr('Adresse du serveur de modèles (Ollama, LM Studio…)')} [{OLLAMA}] : ").strip() or OLLAMA
    try:
        use_models(address)
    except ValueError as e:
        print(e)


def use_models(address: str | None, key: str | None = None) -> None:
    """The server whose models are lent, and what it says it has. None: no server any more."""
    from ..assistant.providers import secret_name
    from ..core.secrets import secrets_store
    from .ai import Models
    url = httpx.URL(address) if address else None
    if url is not None and (url.scheme not in ("http", "https") or not url.host):
        raise ValueError(tr("Adresse attendue : {0}", OLLAMA))
    secrets_store.delete(secret_name("local"))                # given for one server, not for the next one
    db.set_setting("ai", {"default_provider": "local", "providers": [{
        "id": "local", "type": "openai_compatible", "name": url.netloc.decode() if url else "", "model": "", "base_url": address, "enabled": url is not None}]})
    db.audit("user", "settings.ai", {"providers": ["local"] if url else []})
    if url is None:
        print(tr("Aucun serveur de modèles."))
        return
    if key:
        secrets_store.set(secret_name("local"), key)
    seen = Models(BridgeStore()).describe(True)
    print(tr("Modèles trouvés : {0}", ", ".join(seen.models)) if seen.models else tr("« {0} » ne répond pas : est-il démarré ?", seen.silent[0]) if seen.silent
          else tr("Ce serveur répond, mais n'a aucun modèle."))


def allow(store: BridgeStore, what: str, on: bool) -> None:
    store.allow(what, on)
    db.audit("user", f"bridge.{'allow' if on else 'deny'}", {"what": what})


def start_with_computer(folder: Path) -> None:
    autostart.turn_on(folder)
    db.audit("user", "bridge.autostart", {"on": True})
    print(tr("Le Bridge tourne, et démarrera avec cet ordinateur. Son journal : {0}", folder / "logs" / "bridge.log"))
    if autostart.needs_a_session():
        print(tr("Il démarre à l'ouverture de votre session. Pour qu'il n'attende pas qu'elle soit ouverte : {0}", "loginctl enable-linger"))


def guide(folder: Path) -> bool:
    """True: the person wants it to run here, in this window."""
    store = BridgeStore()
    print(f"PRINT OS Bridge {APP_VERSION}\n")
    if store.link:
        print(tr("Associé à « {0} » de « {1} » ({2})", store.link["workspace"], store.link["organization"], store.link["cloud"]))
    elif not _associate(store):
        return False
    print()
    _printers(store)
    _permissions(store)
    print()
    if autostart.registered():
        print(tr("Il démarre déjà avec cet ordinateur."))
        return False
    if yes(tr("Le démarrer avec cet ordinateur ?")):
        try:
            start_with_computer(folder)
            return False
        except ValueError as e:
            print(e)
    return yes(tr("Le lancer maintenant, dans cette fenêtre ?"))
