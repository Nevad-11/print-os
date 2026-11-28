---
name: tranchage
title: Tranchage avec OrcaSlicer
description: choisir les profils, vérifier une configuration, trancher, lire et optimiser un résultat, codes d'erreur d'OrcaSlicer
keywords: trancher, tranche, tranchage, slicer, slicing, slice, sliced, laminar, laminador, orcaslicer, orca slicer, orca, g-code, gcode, profil d'impression, profil, profils, preset, presets, process, hauteur de couche, layer height, altura de capa, remplissage, infill, relleno, densité de remplissage, gyroid, gyroïde, lightning, parois, walls, perimeters, périmètres, perimetres, couches pleines, top layers, bottom layers, supports, tree support, supports arborescents, bordure, brim, skirt, jupe, raft, radeau, temps d'impression, durée d'impression, print time, optimiser, optimisation, optimize, plus rapide, faster, plus solide, stronger, réglages du trancheur, slicer settings, vitesse, speed, accélération, acceleration, plateau multiple, plate, plaque, arrange, disposer, pivoter, rotation, volumetric, débit volumique, seam, couture, ironing, lissage, variable layer, vase mode, mode vase, spiral
related: fdm, geometrie, planification
---
# Compétence : tranchage (OrcaSlicer)

PRINT OS tranche avec OrcaSlicer en arrière-plan ; les outils agissent comme le Studio 3D (onglet Tranchage).

## Procédure
1. `slicing_status` : OrcaSlicer prêt (version, problèmes) ? profils PRINT OS ? profils liés aux imprimantes et
   matériaux ? derniers tranchages ? S'il n'est pas prêt : l'expliquer et renvoyer vers Réglages › Trancheur.
2. Modèles : `list_models` pour les identifiants ; si le maillage est douteux, `analyze_mesh` d'abord (un fichier
   illisible donne l'erreur -6).
3. Profils : ceux liés à l'imprimante et au matériau en priorité ; sinon `slicing_find_presets` (type machine /
   process / filament, recherche texte, suggestions pour `printer_id` / `material_id`). Références :
   `system:<nom exact>` ou `printos:<id>` — jamais un nom deviné, toujours tiré des résultats.
4. `slicing_check` (aucun effet) : réglages effectifs, avertissements (volume d'impression), valeurs issues de la fiche
   matériau. Demander les clés utiles dans `keys` pour vérifier une modification. Les réglages vont dans le bon profil :
   - `process` : hauteur de couche, parois, couches pleines, remplissage, supports, vitesses, accélérations, bordure, couture ;
   - `filament` : températures, ventilation, débit volumique max, rétraction spécifique au filament ;
   - `machine` : buse, volume, rétraction de la machine, G-code de début/fin.
   Un réglage mal placé ou hors limites est refusé : corriger et revérifier.
5. Proposer : réglages, raison, effet attendu. Puis `slice_models` (confirmation ; attend jusqu'à 2 min) avec
   `options` : `orient`, `allow_rotations` (pièce trop grande), `export_3mf`.
6. Lire `slicing_job` (aussi pour un tranchage plus long encore en cours). Comparer avec un tranchage précédent quand
   il s'agit d'une optimisation : chiffrer le gain plutôt que l'affirmer.
7. Conserver : `save_slicer_preset` (profil système `inherits` + réglages modifiés d'UN type de profil).
   Produire : `add_slice_to_queue` (le lancement et l'envoi à l'imprimante restent dans l'interface).

## Lire un résultat
- Durée et filament : estimation d'OrcaSlicer, pas une mesure. Coût : prix au kg du profil filament (repris de la fiche
  matériau quand elle a prix et poids de bobine).
- Temps par type de trajet : remplissage dominant → densité/motif ; parois dominantes → nombre/vitesse de parois ;
  supports importants → orientation, seuil d'angle, supports arborescents ; déplacements nombreux → ordre/arrangement.
- Avertissements (ex. « floating regions », pièce hors du plateau) : supports manquants ou pièce mal posée.

## Codes d'erreur d'OrcaSlicer
-50 pièce hors du volume (pivoter avec `allow_rotations`, réduire, découper) · -52 pièce qui dépasse · -17 profil
d'impression incompatible avec la machine · -5 profil introuvable ou invalide · -51 réglage refusé (valeur hors
limites) · -6 modèle illisible (réparer : `repair_model`) · -62 températures trop différentes entre filaments ·
-61 filament inadapté au plateau.

## Optimiser (proposer, jamais appliquer sans accord)
| Objectif | Leviers par efficacité | Attention |
|---|---|---|
| Plus rapide | couche plus épaisse (≤ 75 % de la buse) ; remplissage 10–15 % (pièce d'aspect) ; motif rapide ; moins de couches pleines ; supports arborescents ; plusieurs pièces par plateau | limite de débit volumique du filament : ne pas la relever sans donnée du fabricant |
| Plus solide | +1–2 parois (souvent plus efficace que le remplissage) ; remplissage gyroid/cubique 25–40 % ; orientation des efforts dans XY ; température haute de la plage | couches plus fines n'augmentent pas la solidité entre couches |
| Plus beau | couche fine ou adaptative ; vitesse/accélérations de paroi externe réduites ; couture alignée ou cachée ; ironing sur le dessus | temps qui augmente : le chiffrer |
| Moins de matière | remplissage et parois réduits, supports arborescents, orientation | solidité : le dire |
| Précision dimensionnelle | compensation de trou (`xy_hole_compensation`), elephant foot, débit calibré | valider par pièce test |
Ne jamais dépasser les températures ou la vitesse volumique du profil filament sans fiche du fabricant.
