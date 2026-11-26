"""Generic material profiles for the mechanical simulation.

Order-of-magnitude values for printed parts, rounded and on the cautious side.
They are not a datasheet: brand, colour, print settings, humidity and (for resin)
post-cure change them a lot. The user should replace them with the
manufacturer's datasheet when it matters.
"""
from __future__ import annotations

from typing import Any

from ..core.i18n import N_, tr

FDM_NOTE = N_("Pièce FDM : plus faible entre les couches (axe Z).")

PRESETS: list[dict[str, Any]] = [
    {"id": "pla", "name": "PLA", "kind": "filament", "youngs_modulus_mpa": 3000, "poisson_ratio": 0.35,
     "strength_mpa": 50, "note": FDM_NOTE},
    {"id": "petg", "name": "PETG", "kind": "filament", "youngs_modulus_mpa": 2000, "poisson_ratio": 0.38,
     "strength_mpa": 45, "note": FDM_NOTE},
    {"id": "abs", "name": "ABS", "kind": "filament", "youngs_modulus_mpa": 2000, "poisson_ratio": 0.35,
     "strength_mpa": 35, "note": FDM_NOTE},
    {"id": "asa", "name": "ASA", "kind": "filament", "youngs_modulus_mpa": 2000, "poisson_ratio": 0.35,
     "strength_mpa": 40, "note": FDM_NOTE},
    {"id": "pc", "name": "PC", "kind": "filament", "youngs_modulus_mpa": 2200, "poisson_ratio": 0.37,
     "strength_mpa": 55, "note": FDM_NOTE},
    {"id": "pa", "name": N_("Nylon (PA), sec"), "kind": "filament", "youngs_modulus_mpa": 1500,
     "poisson_ratio": 0.39, "strength_mpa": 45,
     "note": N_("Pièce FDM : plus faible entre les couches (axe Z). Le nylon humide est nettement plus souple.")},
    {"id": "tpu", "name": "TPU 95A", "kind": "filament", "youngs_modulus_mpa": 30, "poisson_ratio": 0.45,
     "strength_mpa": 25,
     "note": N_("Matériau souple : le calcul linéaire n'est fiable que pour de très petites déformations.")},
    {"id": "resin_standard", "name": N_("Résine standard"), "kind": "resin", "youngs_modulus_mpa": 2000,
     "poisson_ratio": 0.35, "strength_mpa": 40,
     "note": N_("Résine : fragile, propriétés très dépendantes de la post-polymérisation.")},
    {"id": "resin_tough", "name": N_("Résine tough / ABS-like"), "kind": "resin", "youngs_modulus_mpa": 1500,
     "poisson_ratio": 0.38, "strength_mpa": 35,
     "note": N_("Résine : propriétés très dépendantes de la post-polymérisation.")},
]

WARNING = N_("Valeurs génériques indicatives, pas une fiche technique. Remplacez-les par celles du fabricant si le résultat compte.")


def list_presets() -> list[dict[str, Any]]:
    """Profiles with their texts in the current language."""
    return [{**p, "name": tr(p["name"]), "note": tr(p["note"]), "warning": tr(WARNING)} for p in PRESETS]
