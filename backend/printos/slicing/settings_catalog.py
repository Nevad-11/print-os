"""The OrcaSlicer settings shown as real fields in the Slicing page, by category.

Only setting names and the values OrcaSlicer accepts for them are listed here: they are the
interface of the separate OrcaSlicer program (what a preset file contains), not its code. Labels,
grouping and the "essential" choice are PRINT OS's own. Which preset each setting belongs to is not
written here: it comes from orca_keys.json (the option lists of OrcaSlicer 2.5.2), and a setting the
installed OrcaSlicer does not know is left out. Any other setting stays reachable by name in
"Other OrcaSlicer settings".
"""
from __future__ import annotations

from typing import Any

from ..core.i18n import N_, tr

# kind: num | pct (value with %) | num_or_pct (mm or % of the line width) | bool | enum
# essential: shown in the "Essentials" view; every setting is shown in "All settings"
INFILL = ["grid", "gyroid", "cubic", "adaptivecubic", "supportcubic", "honeycomb", "3dhoneycomb", "triangles",
          "tri-hexagon", "rectilinear", "alignedrectilinear", "line", "zigzag", "crosshatch", "lightning", "concentric"]
SURFACE = ["monotonic", "monotonicline", "concentric", "zig-zag", "alignedrectilinear", "hilbertcurve",
           "archimedeanchords", "octagramspiral"]

E = True
CATEGORIES: list[dict[str, Any]] = [
    {"id": "quality", "label": N_("Qualité"), "settings": [
        {"key": "layer_height", "label": N_("Hauteur de couche"), "unit": "mm", "kind": "num", "step": 0.01, "essential": E},
        {"key": "initial_layer_print_height", "label": N_("Hauteur de la première couche"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "line_width", "label": N_("Largeur de ligne"), "unit": N_("mm ou %"), "kind": "num_or_pct"},
        {"key": "seam_position", "label": N_("Position de la couture"), "kind": "enum", "essential": E, "options": [
            ["aligned", N_("Alignée")], ["nearest", N_("La plus proche")], ["back", N_("À l'arrière")], ["random", N_("Aléatoire")]]},
        {"key": "wall_generator", "label": N_("Générateur de parois"), "kind": "enum", "options": [
            ["classic", N_("Classique")], ["arachne", N_("Arachne (largeur variable)")]]},
        {"key": "detect_thin_wall", "label": N_("Détecter les parois fines"), "kind": "bool"},
        {"key": "ironing_type", "label": N_("Lissage (ironing)"), "kind": "enum", "options": [
            ["no ironing", N_("Aucun")], ["top", N_("Surfaces du dessus")], ["topmost", N_("Surface la plus haute")], ["solid", N_("Toutes les surfaces pleines")]]},
        {"key": "ironing_speed", "label": N_("Vitesse de lissage"), "unit": "mm/s", "kind": "num"},
        {"key": "elefant_foot_compensation", "label": N_("Compensation de la patte d'éléphant"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "xy_hole_compensation", "label": N_("Compensation XY des trous"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "xy_contour_compensation", "label": N_("Compensation XY des contours"), "unit": "mm", "kind": "num", "step": 0.01},
    ]},
    {"id": "walls", "label": N_("Parois et coques"), "settings": [
        {"key": "wall_loops", "label": N_("Nombre de parois"), "kind": "num", "step": 1, "essential": E},
        {"key": "top_shell_layers", "label": N_("Couches pleines dessus"), "kind": "num", "step": 1, "essential": E},
        {"key": "bottom_shell_layers", "label": N_("Couches pleines dessous"), "kind": "num", "step": 1, "essential": E},
        {"key": "top_shell_thickness", "label": N_("Épaisseur minimale dessus"), "unit": "mm", "kind": "num", "step": 0.1},
        {"key": "bottom_shell_thickness", "label": N_("Épaisseur minimale dessous"), "unit": "mm", "kind": "num", "step": 0.1},
        {"key": "only_one_wall_top", "label": N_("Une seule paroi sur le dessus"), "kind": "bool"},
        {"key": "precise_outer_wall", "label": N_("Paroi extérieure précise"), "kind": "bool"},
        {"key": "extra_perimeters_on_overhangs", "label": N_("Parois en plus sous les surplombs"), "kind": "bool"},
    ]},
    {"id": "infill", "label": N_("Remplissage"), "settings": [
        {"key": "sparse_infill_density", "label": N_("Densité de remplissage"), "unit": "%", "kind": "pct", "step": 1, "essential": E},
        {"key": "sparse_infill_pattern", "label": N_("Motif de remplissage"), "kind": "enum", "essential": E, "options": [[v, v] for v in INFILL]},
        {"key": "top_surface_pattern", "label": N_("Motif de la surface du dessus"), "kind": "enum", "options": [[v, v] for v in SURFACE]},
        {"key": "bottom_surface_pattern", "label": N_("Motif de la surface du dessous"), "kind": "enum", "options": [[v, v] for v in SURFACE]},
        {"key": "infill_wall_overlap", "label": N_("Chevauchement remplissage / parois"), "unit": "%", "kind": "pct"},
        {"key": "infill_direction", "label": N_("Angle du remplissage"), "unit": "°", "kind": "num", "step": 1},
        {"key": "infill_combination", "label": N_("Combiner le remplissage (couches)"), "kind": "bool"},
    ]},
    {"id": "speed", "label": N_("Vitesses"), "settings": [
        {"key": "outer_wall_speed", "label": N_("Paroi extérieure"), "unit": "mm/s", "kind": "num", "essential": E},
        {"key": "inner_wall_speed", "label": N_("Parois intérieures"), "unit": "mm/s", "kind": "num"},
        {"key": "sparse_infill_speed", "label": N_("Remplissage"), "unit": "mm/s", "kind": "num", "essential": E},
        {"key": "internal_solid_infill_speed", "label": N_("Remplissage plein"), "unit": "mm/s", "kind": "num"},
        {"key": "top_surface_speed", "label": N_("Surface du dessus"), "unit": "mm/s", "kind": "num"},
        {"key": "gap_infill_speed", "label": N_("Remplissage des interstices"), "unit": "mm/s", "kind": "num"},
        {"key": "bridge_speed", "label": N_("Ponts"), "unit": "mm/s", "kind": "num"},
        {"key": "support_speed", "label": N_("Supports"), "unit": "mm/s", "kind": "num"},
        {"key": "initial_layer_speed", "label": N_("Première couche"), "unit": "mm/s", "kind": "num"},
        {"key": "initial_layer_infill_speed", "label": N_("Remplissage de la première couche"), "unit": "mm/s", "kind": "num"},
        {"key": "travel_speed", "label": N_("Déplacements à vide"), "unit": "mm/s", "kind": "num"},
    ]},
    {"id": "acceleration", "label": N_("Accélérations"), "settings": [
        {"key": "default_acceleration", "label": N_("Par défaut"), "unit": "mm/s²", "kind": "num"},
        {"key": "outer_wall_acceleration", "label": N_("Paroi extérieure"), "unit": "mm/s²", "kind": "num"},
        {"key": "inner_wall_acceleration", "label": N_("Parois intérieures"), "unit": "mm/s²", "kind": "num"},
        {"key": "top_surface_acceleration", "label": N_("Surface du dessus"), "unit": "mm/s²", "kind": "num"},
        {"key": "initial_layer_acceleration", "label": N_("Première couche"), "unit": "mm/s²", "kind": "num"},
        {"key": "travel_acceleration", "label": N_("Déplacements à vide"), "unit": "mm/s²", "kind": "num"},
    ]},
    {"id": "support", "label": N_("Supports"), "settings": [
        {"key": "enable_support", "label": N_("Supports"), "kind": "bool", "essential": E},
        {"key": "support_type", "label": N_("Type de supports"), "kind": "enum", "essential": E, "options": [
            ["normal(auto)", N_("Normaux (auto)")], ["tree(auto)", N_("Arborescents (auto)")],
            ["normal(manual)", N_("Normaux (manuel)")], ["tree(manual)", N_("Arborescents (manuel)")]]},
        {"key": "support_style", "label": N_("Style"), "kind": "enum", "options": [
            ["default", N_("Par défaut")], ["grid", N_("Grille")], ["snug", N_("Ajusté")], ["tree_slim", N_("Arbre fin")],
            ["tree_strong", N_("Arbre robuste")], ["tree_hybrid", N_("Arbre hybride")], ["tree_organic", N_("Arbre organique")]]},
        {"key": "support_threshold_angle", "label": N_("Angle de déclenchement"), "unit": "°", "kind": "num", "step": 1},
        {"key": "support_on_build_plate_only", "label": N_("Seulement depuis le plateau"), "kind": "bool"},
        {"key": "support_top_z_distance", "label": N_("Écart Z au-dessus"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "support_bottom_z_distance", "label": N_("Écart Z en dessous"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "support_object_xy_distance", "label": N_("Écart XY avec la pièce"), "unit": "mm", "kind": "num", "step": 0.05},
        {"key": "support_interface_top_layers", "label": N_("Couches d'interface du dessus"), "kind": "num", "step": 1},
        {"key": "support_base_pattern_spacing", "label": N_("Espacement du motif de base"), "unit": "mm", "kind": "num", "step": 0.1},
    ]},
    {"id": "adhesion", "label": N_("Adhérence"), "settings": [
        {"key": "brim_type", "label": N_("Bordure (brim)"), "kind": "enum", "essential": E, "options": [
            ["auto_brim", N_("Automatique")], ["no_brim", N_("Aucune")], ["outer_only", N_("Extérieure")],
            ["inner_only", N_("Intérieure")], ["outer_and_inner", N_("Extérieure et intérieure")], ["brim_ears", N_("Oreilles")]]},
        {"key": "brim_width", "label": N_("Largeur de la bordure"), "unit": "mm", "kind": "num", "step": 0.5},
        {"key": "brim_object_gap", "label": N_("Écart bordure / pièce"), "unit": "mm", "kind": "num", "step": 0.01},
        {"key": "skirt_loops", "label": N_("Tours de jupe"), "kind": "num", "step": 1},
        {"key": "skirt_distance", "label": N_("Distance de la jupe"), "unit": "mm", "kind": "num"},
        {"key": "raft_layers", "label": N_("Couches de radeau"), "kind": "num", "step": 1},
    ]},
    {"id": "temperature", "label": N_("Températures"), "settings": [
        {"key": "nozzle_temperature", "label": N_("Buse"), "unit": "°C", "kind": "num", "step": 1, "essential": E},
        {"key": "nozzle_temperature_initial_layer", "label": N_("Buse, première couche"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "hot_plate_temp", "label": N_("Plateau (lisse haute température)"), "unit": "°C", "kind": "num", "step": 1, "essential": E},
        {"key": "hot_plate_temp_initial_layer", "label": N_("Plateau lisse, première couche"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "textured_plate_temp", "label": N_("Plateau PEI texturé"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "textured_plate_temp_initial_layer", "label": N_("Plateau texturé, première couche"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "cool_plate_temp", "label": N_("Plateau froid (cool plate)"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "eng_plate_temp", "label": N_("Plateau ingénierie"), "unit": "°C", "kind": "num", "step": 1},
        {"key": "chamber_temperature", "label": N_("Caisson"), "unit": "°C", "kind": "num", "step": 1},
    ]},
    {"id": "cooling", "label": N_("Refroidissement"), "settings": [
        {"key": "fan_min_speed", "label": N_("Ventilateur, vitesse minimale"), "unit": "%", "kind": "num", "step": 5},
        {"key": "fan_max_speed", "label": N_("Ventilateur, vitesse maximale"), "unit": "%", "kind": "num", "step": 5},
        {"key": "close_fan_the_first_x_layers", "label": N_("Ventilateur coupé sur les premières couches"), "kind": "num", "step": 1},
        {"key": "full_fan_speed_layer", "label": N_("Pleine vitesse à partir de la couche"), "kind": "num", "step": 1},
        {"key": "enable_overhang_bridge_fan", "label": N_("Ventilateur forcé pour surplombs et ponts"), "kind": "bool"},
        {"key": "overhang_fan_speed", "label": N_("Vitesse pour surplombs et ponts"), "unit": "%", "kind": "num", "step": 5},
        {"key": "slow_down_layer_time", "label": N_("Ralentir si la couche dure moins de"), "unit": "s", "kind": "num", "step": 1},
        {"key": "slow_down_min_speed", "label": N_("Vitesse minimale en ralentissement"), "unit": "mm/s", "kind": "num"},
    ]},
    {"id": "filament", "label": N_("Débit et filament"), "settings": [
        {"key": "filament_flow_ratio", "label": N_("Coefficient de débit"), "kind": "num", "step": 0.01},
        {"key": "filament_max_volumetric_speed", "label": N_("Débit volumique maximal"), "unit": "mm³/s", "kind": "num", "step": 0.5},
        {"key": "enable_pressure_advance", "label": N_("Avance de pression"), "kind": "bool"},
        {"key": "pressure_advance", "label": N_("Valeur d'avance de pression"), "kind": "num", "step": 0.001},
        {"key": "filament_retraction_length", "label": N_("Rétraction propre au filament"), "unit": "mm", "kind": "num", "step": 0.1},
    ]},
    {"id": "retraction", "label": N_("Rétraction (machine)"), "settings": [
        {"key": "retraction_length", "label": N_("Longueur de rétraction"), "unit": "mm", "kind": "num", "step": 0.1},
        {"key": "retraction_speed", "label": N_("Vitesse de rétraction"), "unit": "mm/s", "kind": "num"},
        {"key": "deretraction_speed", "label": N_("Vitesse de réinsertion"), "unit": "mm/s", "kind": "num"},
        {"key": "z_hop", "label": N_("Saut en Z (z-hop)"), "unit": "mm", "kind": "num", "step": 0.05},
        {"key": "retraction_minimum_travel", "label": N_("Déplacement minimal pour rétracter"), "unit": "mm", "kind": "num"},
        {"key": "retract_when_changing_layer", "label": N_("Rétracter au changement de couche"), "kind": "bool"},
        {"key": "wipe", "label": N_("Essuyage à la rétraction"), "kind": "bool"},
    ]},
    {"id": "special", "label": N_("Modes spéciaux"), "settings": [
        {"key": "spiral_mode", "label": N_("Mode vase (spirale)"), "kind": "bool"},
        {"key": "print_sequence", "label": N_("Ordre d'impression"), "kind": "enum", "options": [
            ["by layer", N_("Couche par couche")], ["by object", N_("Pièce par pièce")]]},
        {"key": "fuzzy_skin", "label": N_("Surface texturée (fuzzy skin)"), "kind": "enum", "options": [
            ["none", N_("Aucune")], ["external", N_("Parois extérieures")], ["all", N_("Toutes les parois")], ["allwalls", N_("Toutes les parois (y compris intérieures)")]]},
        {"key": "fuzzy_skin_thickness", "label": N_("Épaisseur de la texture"), "unit": "mm", "kind": "num", "step": 0.05},
        {"key": "enable_arc_fitting", "label": N_("Arcs G2/G3"), "kind": "bool"},
        {"key": "enable_prime_tower", "label": N_("Tour de purge"), "kind": "bool"},
    ]},
]


def catalog(engine: Any) -> dict[str, Any]:
    """Categories with each setting's preset type, translated, without the settings the engine
    does not know (so a field is never shown for a setting OrcaSlicer would ignore)."""
    out = []
    for cat in CATEGORIES:
        items = []
        for s in cat["settings"]:
            ptype = engine.setting_type(s["key"])
            if not ptype:
                continue
            item = {**s, "type": ptype, "label": tr(s["label"]), "essential": bool(s.get("essential"))}
            if s.get("unit"):
                item["unit"] = tr(s["unit"]) if s["unit"] == N_("mm ou %") else s["unit"]
            if s.get("options"):
                item["options"] = [[v, tr(lbl) if lbl != v else v] for v, lbl in s["options"]]
            items.append(item)
        if items:
            out.append({"id": cat["id"], "label": tr(cat["label"]), "settings": items})
    return {"categories": out, "keys": [s["key"] for c in out for s in c["settings"]]}
