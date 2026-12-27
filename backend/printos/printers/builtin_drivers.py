"""Drivers shipped with PRINT OS. Texts are French keys translated when sent to the interface."""
from __future__ import annotations

from typing import Any

from ..core.i18n import N_, tr
from . import bambu, marlin, prusalink
from .adapters import BaseAdapter, MoonrakerAdapter, OctoPrintAdapter, SdcpAdapter, sdcp_discover
from .drivers import ConnField as F
from .drivers import Driver, register
from .files import MoonrakerFiles, OctoPrintFiles, SdcpFiles


class NoAdapter(BaseAdapter):
    protocol = "none"


def _sdcp_found(timeout: float) -> list[dict[str, Any]]:
    return [{"driver": "sdcp", "host": d["ip"], "name": d.get("name") or d.get("machine_name"), "model": d.get("machine_name"),
             "firmware": d.get("firmware_version"), "protocol_version": d.get("protocol_version"),
             "connection": {"type": "sdcp", "host": d["ip"], "mainboard_id": d.get("mainboard_id")}}
            for d in sdcp_discover(min(timeout, 5))]


def _sdcp_version(d: dict[str, Any]) -> str | None:
    v = str(d.get("protocol_version") or "")
    if v and not v.upper().lstrip("V").startswith("3"):
        return tr("Protocole SDCP {0} : PRINT OS suit la version 3.0 de la spécification.", v)
    return None


URL = F("base_url", N_("Adresse (URL)"), required=True)
CAMERA = F("camera_url", N_("URL du flux caméra (MJPEG)"), hint=N_("Facultatif"))

register(Driver("none", N_("Aucune (suivi manuel)"), NoAdapter, support="verified", transport="none",
                notes=N_("Les impressions se saisissent à la main dans l'historique.")))

register(Driver(
    "sdcp", N_("SDCP v3 — Elegoo / Chitu (Wi-Fi)"), SdcpAdapter, SdcpFiles, layers=True,
    fields=[F("host", N_("Adresse IP"), required=True, placeholder="192.168.1.50", hint=N_("IP fixe ou bail DHCP réservé conseillé")),
            F("port", N_("Port WebSocket"), "number", default=3030)],
    vendors=["Elegoo", "Chitu"], machines=N_("Elegoo Saturn 3 / 4 Ultra, Mars 4 / 5 Ultra, Centauri Carbon et autres cartes ChituSystems récentes"),
    support="verified", discover=_sdcp_found, version_check=_sdcp_version,
    notes=N_("Suivi et caméra vérifiés sur une Saturn 4 Ultra 12K réelle ; envoi de fichiers testé contre un simulateur."),
    docs_url="https://github.com/cbd-tech/SDCP-Smart-Device-Control-Protocol-V3.0.0"))

register(Driver(
    "moonraker", N_("Moonraker (Klipper)"), MoonrakerAdapter, MoonrakerFiles, layers=True,
    fields=[F("base_url", N_("Adresse (URL)"), required=True, placeholder="http://192.168.1.60:7125"),
            F("api_key", N_("Clé API (si l'authentification est active)"), "password", secret=True), CAMERA],
    vendors=["Elegoo", "Creality", "Voron", "Sovol", "Anycubic", "Qidi"], kinds=("fdm",),
    machines=N_("Elegoo Neptune 4, Creality K1 / Ender 3 V3 (firmware ouvert ou rooté), Sovol SV07 / SV08, Qidi, Voron et toute machine Klipper"),
    support="verified", http_probe=True, notes=N_("Suivi utilisé avec une Neptune 4 réelle ; envoi de fichiers testé contre un simulateur."),
    docs_url="https://moonraker.readthedocs.io/en/latest/web_api/"))

register(Driver(
    "octoprint", "OctoPrint", OctoPrintAdapter, OctoPrintFiles,
    fields=[F("base_url", N_("Adresse (URL)"), required=True, placeholder="http://octopi.local"),
            F("api_key", N_("Clé API (obligatoire)"), "password", required=True, secret=True), CAMERA],
    vendors=["Prusa", "Creality", "Anycubic", "Artillery", "Elegoo"], kinds=("fdm",),
    machines=N_("Toute imprimante FDM pilotée par un Raspberry Pi sous OctoPrint"),
    support="spec", http_probe=True, docs_url="https://docs.octoprint.org/en/master/api/"))

register(Driver(
    "prusalink", "PrusaLink", prusalink.PrusaLinkAdapter, prusalink.PrusaLinkFiles,
    fields=[F("base_url", N_("Adresse (URL)"), required=True, placeholder="http://192.168.1.70"),
            F("username", N_("Utilisateur"), default="maker"),
            F("password", N_("Mot de passe (écran de l'imprimante › Paramètres › Réseau)"), "password", required=True, secret=True)],
    vendors=["Prusa"], kinds=("fdm",), machines=N_("Prusa MK4 / MK4S / MK3.9, XL, MINI / MINI+, Core One, MK3 avec PrusaLink"),
    support="spec", http_probe=True, version_check=prusalink.version_check,
    docs_url="https://github.com/prusa3d/Prusa-Link-Web/blob/master/spec/openapi.yaml"))

register(Driver(
    "bambu", N_("Bambu Lab (réseau local)"), bambu.BambuAdapter, None, layers=True,
    fields=[F("host", N_("Adresse IP"), required=True, placeholder="192.168.1.80"),
            F("serial", N_("Numéro de série"), required=True, hint=N_("Écran de l'imprimante › Paramètres › Appareil")),
            F("access_code", N_("Code d'accès LAN"), "password", required=True, secret=True,
              hint=N_("Écran de l'imprimante › Paramètres › Réseau"))],
    vendors=["Bambu Lab"], kinds=("fdm",), machines=N_("Bambu Lab X1 / X1C / X1E, P1P / P1S, A1 / A1 mini"),
    support="community", discover=bambu.discover,
    notes=N_("Protocole non publié par Bambu Lab (documentation communautaire). Suivi, pause, reprise et arrêt ; pas d'envoi de fichiers ni de caméra. Les firmwares récents peuvent exiger le mode « LAN uniquement » et le « mode développeur » pour les commandes."),
    docs_url="https://github.com/Doridian/OpenBambuAPI"))

register(Driver(
    "serial", N_("USB / série (Marlin et compatibles)"), marlin.MarlinAdapter, marlin.MarlinFiles,
    fields=[F("port_name", N_("Port"), "serial_port", required=True, placeholder="COM3"),
            F("baudrate", N_("Vitesse (bauds)"), "number", default=115200, hint=N_("115200 ou 250000 selon la carte"))],
    vendors=["Creality", "Anycubic", "Prusa", "Artillery", "Sovol", "Elegoo"], kinds=("fdm",), transport="usb",
    machines=N_("Creality Ender / CR, Anycubic Kobra / Vyper / i3 Mega, Prusa MK3, Artillery, Sovol, Elegoo Neptune 1–3 (firmware Marlin)"),
    support="spec", discover=marlin.serial_ports, version_check=marlin.version_check,
    notes=N_("Lance les fichiers déjà présents sur la carte SD de l'imprimante ; l'envoi d'un fichier par USB n'est pas proposé. L'imprimante doit rester reliée au PC pendant le suivi."),
    docs_url="https://marlinfw.org/meta/gcode/"))
