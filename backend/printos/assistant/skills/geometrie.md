---
name: geometrie
title: Géométrie, maillage et préparation 3D
description: dimensions, volume, défauts de maillage (non-manifold, trous, normales), réparation, orientation, évidage
keywords: stl, obj, 3mf, ply, step, maillage, mesh, malla, manifold, non-manifold, étanche, etanche, watertight, trou, trous, hole, holes, normales, normals, intersection, auto-intersection, paroi, parois, wall, épaisseur, epaisseur, thickness, volume, dimension*, taille, size, réparer, reparer, réparation, repair, analyse, analyser, analyze, modèle 3d, modele 3d, 3d model, orientation, orienter, surplomb, overhang, évider, evider, hollow, hollowing, drainage, coque, shell, triangles, faces, polygones, pouces, inches, échelle, echelle, scale, redimensionner, resize, mise à l'échelle, bounding box, boîte englobante, tient sur le plateau, fit
related: tranchage, resine, conception
---
# Compétence : géométrie

## Règle
Toute dimension, volume, surface ou défaut vient de `analyze_mesh` (modèle de la bibliothèque `model_id` ou pièce
jointe). Ne jamais deviner. Pour trouver un modèle : `list_models` (texte, catégorie).

## Lire le rapport d'analyse
| Indicateur | Conséquence | Action |
|---|---|---|
| Arêtes ouvertes / trous | couches manquantes, volume faux | `repair_model` (fill_holes) |
| Arêtes non-manifold | trancheur imprévisible | `repair_model` (fix_non_manifold) |
| Normales incohérentes | intérieur/extérieur inversés par zones | `repair_model` (réoriente) |
| Plusieurs coques qui se chevauchent | volume compté deux fois, parois internes | `repair_model` (merge_shells) |
| Débris (petites coques isolées) | points imprimés en l'air | `repair_model` (remove_debris) |
| Auto-intersections internes à une coque | souvent tolérées par OrcaSlicer, volume faussé | non réparé par PRINT OS : outil CAO / Blender 3D-Print Toolbox |
| Parois fines | rupture ou absence à l'impression | épaissir en CAO (voir seuils) |
`repair_model` crée un NOUVEAU modèle « (réparé) » et renvoie la comparaison mesurée avant/après : présenter cette
comparaison, puis relancer `analyze_mesh` si un doute subsiste. Le volume n'est fiable que sur un maillage fermé.

## Seuils de paroi (ordres de grandeur, à confirmer)
- FDM : ≥ 2 × diamètre de buse (0,8 mm pour une buse de 0,4) ; ≥ 1,2 mm pour une paroi porteuse.
- Résine : ≥ 0,5–1 mm selon la résine ; détails en relief ≥ 0,2–0,3 mm ; tiges fines ≥ 1 mm de diamètre.

## Unités et échelle
Les STL n'ont pas d'unité ; PRINT OS suppose le millimètre. Dimensions ~25,4 fois trop petites → fichier en pouces ;
~10 fois → centimètres. Le signaler avant de trancher. Comparer la boîte englobante au volume d'impression de la machine
(`get_printer`) ; OrcaSlicer peut aussi faire pivoter (`allow_rotations`) — sinon réduire ou découper.

## Orientation
- FDM : plus grande face plane sur le plateau ; efforts dans le plan XY (l'axe Z est le plus faible) ; surplombs < 45–50° ;
  faces visibles hors du plateau et hors des supports ; trous horizontaux → forme de goutte pour éviter les supports.
- Résine : incliner 15–45° pour réduire la section par couche et l'effet ventouse ; détails côté opposé aux supports ;
  éviter les grandes surfaces parallèles au FEP.

## Évidage résine
Évider les pièces pleines volumineuses (paroi 1,5–3 mm), au moins deux trous de drainage (≥ 2–3 mm) près du plateau
et à l'opposé pour l'aération ; signaler le risque de résine piégée. PRINT OS n'évide pas : à faire dans le
trancheur résine.

## Format
Mesures (tableau) → défauts → impact sur l'impression → actions proposées (réparation, orientation, échelle).
