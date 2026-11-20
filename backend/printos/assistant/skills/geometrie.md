---
name: geometrie
title: Géométrie et analyse 3D
keywords: stl, obj, 3mf, maillage, mesh, manifold, non-manifold, étanche, watertight, trou, normales, normals, intersection, paroi, wall, épaisseur, thickness, volume, dimensions, réparer, repair, analyse, modèle 3d, model, orientation, surplomb, overhang, évider, hollow, drainage
---
# Compétence : géométrie

- Lancer l'outil analyze_mesh sur le modèle (bibliothèque ou pièce jointe) avant de conclure ; ne jamais deviner un volume ou une dimension.
- Interpréter :
  - Arêtes ouvertes / non-manifold → le trancheur peut produire des couches manquantes ; réparer (Meshmixer, PrusaSlicer « réparer », Blender 3D-Print Toolbox, Netfabb).
  - Normales incohérentes ou inversées → zones creuses/pleines inversées ; recalculer les normales.
  - Auto-intersections → généralement tolérées par les trancheurs récents mais faussent le volume ; fusionner les coques (union booléenne) si nécessaire.
  - Parois fines (< seuil) → risque de rupture ou d'absence en impression ; à comparer au minimum recommandé (FDM ≈ 2 × diamètre de buse ; résine : dépend de la résine et de la hauteur).
  - Volume non fiable si le maillage n'est pas fermé.
- Unités : les fichiers STL n'ont pas d'unité ; PRINT OS suppose des millimètres. Si les dimensions semblent ×25,4 ou ÷25,4, signaler un probable fichier en pouces.
- Pour la résine : évider les pièces volumineuses avec trous de drainage, orienter pour réduire les sections par couche.
