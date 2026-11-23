---
name: tranchage
title: Tranchage avec OrcaSlicer
keywords: trancher, tranchage, slicer, slicing, slice, orcaslicer, orca slicer, g-code, gcode, profil d'impression, process, hauteur de couche, layer height, remplissage, infill, parois, walls, supports, bordure, brim, temps d'impression, durée d'impression, optimiser, optimisation, plus rapide, plus solide, réglages du trancheur
---
# Compétence : tranchage (OrcaSlicer)

PRINT OS tranche avec OrcaSlicer en arrière-plan. Les outils sont les mêmes que l'interface (page Tranchage).

Méthode :
1. `slicing_status` : OrcaSlicer est-il prêt (version, problèmes) ? Quels profils PRINT OS et quels profils liés aux imprimantes / matériaux existent ? Si OrcaSlicer n'est pas prêt, l'expliquer et renvoyer vers Réglages › Trancheur ; ne rien inventer.
2. Choisir les profils : profils liés à l'imprimante / au matériau d'abord, sinon `slicing_find_presets` (suggestions pour l'imprimante et le matériau, recherche). Références : `system:<nom exact>` ou `printos:<id>`. Ne jamais deviner un nom de profil : le prendre dans les résultats.
3. `slicing_check` avant tout tranchage : il renvoie les réglages effectifs et les avertissements (volume d'impression différent de la fiche). Les réglages modifiés vont dans le bon profil : `process` (couches, parois, remplissage, supports, vitesses), `filament` (températures, ventilation, débit max), `machine` (buse, volume, rétraction). Un réglage mal placé est refusé.
4. Proposer les changements à l'utilisateur, avec la raison et l'effet attendu, puis `slice_models` (confirmation obligatoire). Après : `slicing_job` pour lire le résultat.
5. Pour garder des réglages : `save_slicer_preset` ; pour produire : `add_slice_to_queue` (le lancement reste manuel, l'envoi à une imprimante se fait dans l'interface).

Lire un résultat :
- Durée et filament viennent des statistiques d'OrcaSlicer (estimation du trancheur, pas une mesure). Le coût dépend du prix au kg du profil filament (pris dans la fiche matériau quand elle a un prix et un poids de bobine).
- Temps par type de trajet : si le remplissage (Sparse infill) domine, la densité ou le motif sont les leviers ; si les parois dominent, nombre de parois et vitesses de paroi ; beaucoup de « Support » → orientation ou seuil d'angle.
- Avertissements d'OrcaSlicer (ex. « floating regions ») : souvent un besoin de supports ou une pièce mal posée.

Codes d'erreur d'OrcaSlicer : -50 pièce hors du volume (trop grande, à faire pivoter : option allow_rotations, ou à réduire), -52 pièce qui dépasse, -17 profil d'impression incompatible avec la machine, -5 profil introuvable ou invalide, -51 réglage refusé (valeur hors limites), -6 modèle illisible (réparer le maillage dans le 3D Studio), -62 températures trop différentes, -61 filament inadapté au plateau.

Optimiser (proposer, jamais appliquer sans accord) :
- Plus rapide : couches plus épaisses (≤ 75 % du diamètre de buse), moins de remplissage (10-15 % pour une pièce d'aspect), motif rapide (grid, lightning pour l'intérieur non sollicité), moins de couches pleines ; vérifier l'effet avec un nouveau tranchage plutôt que l'affirmer.
- Plus solide : plus de parois (souvent plus efficace que le remplissage), remplissage gyroid ou cubic 25-40 %, couches plus fines n'augmentent pas la solidité en traction entre couches.
- Ne pas modifier la vitesse volumique maximale ou les températures au-delà des valeurs du profil filament sans donnée du fabricant.
