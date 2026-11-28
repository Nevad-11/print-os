---
name: conception
title: Conception pour l'impression 3D
description: concevoir ou adapter une pièce pour l'impression — jeux, tolérances, assemblages, filetages, clips, nervures, règles par technologie
keywords: concevoir, conception, design, diseño, dessiner, modéliser, modeliser, modelling, modeling, cao, cad, fusion 360, fusion, freecad, onshape, solidworks, blender, tinkercad, openscad, tolérance, tolerance, tolérances, jeu, jeux, clearance, ajustement, fit, press fit, emmanchement, assemblage, assembly, emboîter, emboiter, clip, clips, snap fit, encliquetable, charnière, charniere, hinge, print-in-place, filetage, filetages, thread, threads, insert, inserts, écrou, ecrou, nut, vis, screw, boulon, bolt, trou, perçage, nervure, nervures, rib, ribs, congé, conge, fillet, chanfrein, chamfer, découper, decouper, split, diviser, coller, collage, glue, étanche à l'eau, waterproof, texte en relief, embossing, gravure, engraving, lithophane, mécanisme, mecanisme, engrenage, gear
related: geometrie, simulation, materiaux
---
# Compétence : conception pour l'impression

## Démarche
1. Usage et contraintes : efforts (simulation possible), températures, assemblage, aspect, technologie et machine
   disponibles (`list_printers` : volume, buse, résolution), matériau (`list_materials`).
2. Si un modèle existe : `analyze_mesh` (dimensions, parois) avant de conseiller.
3. Conseils concrets, chiffrés en ordres de grandeur à valider par une pièce test (l'ajustement dépend de la machine,
   du matériau et du réglage : proposer une éprouvette de jeux).

## Jeux et ajustements (points de départ)
| Ajustement | FDM (buse 0,4) | Résine |
|---|---|---|
| Serré (emmanchement) | 0,05–0,15 mm | 0–0,05 mm |
| Glissant | 0,2–0,3 mm | 0,1–0,15 mm |
| Libre / print-in-place | 0,3–0,5 mm | 0,2–0,3 mm |
Jeu par côté (rayon). Trous FDM souvent plus petits que prévu : compensation dans le trancheur ou perçage final.

## Règles par technologie
- FDM : surplombs ≤ 45–50° sans support ; ponts courts (≤ 20–30 mm selon le matériau) ; trous horizontaux en goutte ;
  chanfreins plutôt que congés sur la face du plateau ; épaisseur multiple de la largeur d'extrusion ; efforts dans
  le plan XY ; texte en relief ≥ 0,4–0,6 mm de trait.
- Résine : parois ≥ 0,5–1 mm, détails ≥ 0,2–0,3 mm ; évider + trous de drainage/aération ; éviter les grandes faces
  plates parallèles au film ; prévoir des zones pour les supports hors des faces visibles.

## Assemblages
- Filetages : M6 et plus imprimables en FDM (pas grossier, profil légèrement agrandi) ; en dessous, taraudage
  ou inserts filetés à chaud (logement selon la notice de l'insert) ; écrous prisonniers (logement hexagonal + jeu).
- Clips (snap fit) : déformation admissible faible pour PLA et résines standard ; PETG, PA, TPU et résines tough
  conviennent mieux ; orienter le bras flexible dans le plan XY ; congé à la racine.
- Charnières print-in-place : jeu libre, axe dans le plan XY si possible.
- Grandes pièces : découper avec tenons/goupilles d'alignement ; collage (cyanoacrylate, époxy, solvant ABS).

## Rigidité et résistance
Rigidité en flexion ∝ épaisseur³ : une nervure vaut mieux qu'une paroi pleine plus épaisse. Congés aux angles
rentrants (concentration de contraintes). Parois/périmètres plus efficaces que le remplissage. Valider une pièce
porteuse avec la compétence `simulation`.

## Limite
PRINT OS ne modifie pas la géométrie (hors réparation du maillage) : les modifications se font dans le logiciel de
CAO de l'utilisateur ; donner des instructions précises (cote, emplacement, valeur).
