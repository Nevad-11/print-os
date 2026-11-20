"""Printer catalogue.

Only specifications that come from a cited source are filled in. Anything we
could not verify (e.g. power draw) is left as None so the user enters a
measured value instead of the app inventing one.
"""
from __future__ import annotations

from typing import Any

CATALOG: list[dict[str, Any]] = [
    {
        "id": "elegoo-saturn-4-ultra-12k",
        "kind": "resin",
        "manufacturer": "Elegoo",
        "model": "Saturn 4 Ultra 12K",
        "build_x": 218.88, "build_y": 122.88, "build_z": 220.0,
        "power_w": None,
        "specs": {
            "technology": "MSLA (LCD monochrome)",
            "screen": "LCD mono 10\" 12K",
            "screen_resolution_px": "11520 x 5120",
            "xy_resolution_um": "19 x 24",
            "layer_thickness_mm": "0,01 – 0,20",
            "max_speed_mm_h": 150,
            "light_source": "COB + lentille de Fresnel",
            "release": "Inclinaison de la cuve (tilt release)",
            "connectivity": ["USB", "Wi-Fi"],
            "camera": "Caméra intégrée (surveillance) — flux exposé via SDCP Cmd 386 si le firmware le permet",
        },
        "connection_types": ["sdcp", "none"],
        "integration_notes": (
            "Surveillance via le protocole SDCP v3 (WebSocket ws://<IP>:3030/websocket, découverte UDP "
            "« M99999 » sur le port 3000) publié par CBD-Tech. La Saturn 4 Ultra figure parmi les modèles "
            "testés par l'intégration communautaire elegoo-homeassistant ; PRINT OS n'a pas été validé sur "
            "une machine réelle. Le pilotage (pause/arrêt) n'est proposé que si l'imprimante annonce la "
            "capacité PRINT_CONTROL. Le flux caméra est une URL RTSP : non lisible directement dans "
            "l'application (ouvrir dans VLC). La consommation électrique n'est pas publiée : mesurez-la."
        ),
        "sources": [
            "https://www.elegoo.com/pages/elegoo-saturn-4-ultra",
            "https://www.tomshardware.com/3d-printing/elegoo-saturn-4-ultra-review",
            "https://github.com/cbd-tech/SDCP-Smart-Device-Control-Protocol-V3.0.0",
            "https://github.com/danielcherubini/elegoo-homeassistant",
        ],
    },
    {
        "id": "generic-resin",
        "kind": "resin", "manufacturer": None, "model": "Imprimante résine (générique)",
        "build_x": None, "build_y": None, "build_z": None, "power_w": None, "specs": {},
        "connection_types": ["sdcp", "none"],
        "integration_notes": "Renseignez les caractéristiques depuis la fiche du fabricant. "
                             "SDCP uniquement si l'imprimante implémente ce protocole.",
        "sources": [],
    },
    {
        "id": "generic-fdm-octoprint",
        "kind": "fdm", "manufacturer": None, "model": "Imprimante FDM via OctoPrint",
        "build_x": None, "build_y": None, "build_z": None, "power_w": None, "specs": {},
        "connection_types": ["octoprint", "none"],
        "integration_notes": "API REST OctoPrint (clé API requise, Paramètres OctoPrint › API). "
                             "Caméra : URL du flux MJPEG (par défaut /webcam/?action=stream).",
        "sources": ["https://docs.octoprint.org/en/master/api/"],
    },
    {
        "id": "generic-fdm-klipper",
        "kind": "fdm", "manufacturer": None, "model": "Imprimante FDM Klipper (Moonraker)",
        "build_x": None, "build_y": None, "build_z": None, "power_w": None, "specs": {},
        "connection_types": ["moonraker", "none"],
        "integration_notes": "API Moonraker (port 7125 par défaut). Clé API seulement si "
                             "l'authentification Moonraker est activée. Webcams lues via /server/webcams/list.",
        "sources": ["https://moonraker.readthedocs.io/en/latest/web_api/"],
    },
    {
        "id": "generic-fdm",
        "kind": "fdm", "manufacturer": None, "model": "Imprimante FDM (sans connexion)",
        "build_x": None, "build_y": None, "build_z": None, "power_w": None, "specs": {},
        "connection_types": ["none"],
        "integration_notes": "Suivi manuel : les impressions sont saisies dans l'historique.",
        "sources": [],
    },
]


def get(catalog_id: str) -> dict[str, Any] | None:
    return next((c for c in CATALOG if c["id"] == catalog_id), None)
