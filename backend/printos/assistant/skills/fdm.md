---
name: fdm
title: Impression FDM
keywords: fdm, filament, buse, nozzle, extrudeur, extruder, plateau chauffant, bed, warping, gauchissement, stringing, fils, sous-extrusion, under extrusion, rétraction, retraction, première couche, first layer, klipper, octoprint, moonraker, marlin, pla, petg, abs, asa, tpu, nylon, pa, pressure advance, input shaping, ironing, z-offset, bourrage, clog, slicer, trancheur, orca, prusaslicer, cura, bambu
---
# Compétence : impression FDM

Démarche de diagnostic :
1. Première couche (90 % des problèmes d'adhérence) : Z-offset, planéité/maillage du plateau, propreté (dégraissage IPA), température du plateau adaptée au matériau.
2. Extrusion : sous-extrusion (buse partiellement bouchée, filament humide, température trop basse, débit volumétrique dépassé), sur-extrusion (flow/débit, diamètre filament réel).
3. Thermique : warping (ABS/ASA/PA → enceinte fermée, pas de courant d'air, bordure/brim), stringing (rétraction, température, humidité du filament).
4. Mécanique : ghosting/ringing (accélérations, input shaping), décalages de couches (courroies, collisions, surchauffe des drivers).
5. Hygroscopie : PETG, TPU, PA, PC absorbent l'humidité ; recommander un séchage selon la fiche fabricant.

Règles :
- Raisonner à partir des données de l'atelier (machine, matériau, profil, historique d'échecs) et citer les éléments utilisés.
- Donner des plages issues des fiches techniques des fabricants et dire quand une valeur doit être vérifiée.
- Pour Klipper : distinguer réglages du firmware (printer.cfg) et du trancheur.
