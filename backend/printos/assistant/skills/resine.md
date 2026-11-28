---
name: resine
title: Impression résine (MSLA/LCD)
description: défauts d'impression résine, exposition, adhérence au plateau, supports, FEP, levée, calibration et sécurité
keywords: résine, resine, resin, msla, lcd, sla, dlp, exposition, exposure, exposición, temps d'exposition, fep, nfep, acf, pfa, film, cuve, vat, bac, plateau, build plate, adhérence, adherence, adhesion, décoll*, decoll*, supports, support, lift, levée, levee, retract, saturn, mars, jupiter, elegoo, anycubic, photon, phrozen, sonic, uniformation, chitubox, lychee, voxeldance, ctb, goo, pwmx, cure, curing, polymérisation, polymerisation, ventouse, suction, cupping, couche de base, couches de base, bottom layer, bottom layers, transition, anti-aliasing, aliasing, blooming, lumière parasite, délaminage, delaminage, delamination, fissure, fissures, crack, cracks, layer lines, lignes de couches, tilt, inclinaison, chauffage de cuve, vat heater, cones of calibration, rerf, amerilab, matrice, empâté, empate, gonflé
related: postprocess, geometrie, diagnostic
---
# Compétence : impression résine

## Méthode
1. Faits : machine (`get_printer` : modèle, état, événements), résine (`list_materials` : marque, type, ouverture,
   profil associé), paramètres réellement utilisés (`get_print`), historique avec cette résine sur cette machine,
   photos (`view_print_photos`), usure du film (`maintenance_status` : couches depuis le dernier remplacement).
   Paramètre absent → le signaler ou le demander, ne jamais le supposer.
2. Localiser : rien sur le plateau ? pièce restée dans la cuve ? séparation à une hauteur ? défaut de surface ?
3. Causes physiques (tableau), un test qui départage, un seul changement à la fois.

## Symptôme → causes → test
| Symptôme | Causes probables (ordre) | Test / remède |
|---|---|---|
| Rien sur le plateau, film couvert de résine durcie | couches de base sous-exposées ; plateau mal nivelé ; résine froide (< 20 °C) ; plateau trop lisse | test de nivellement (feuille), chauffer la pièce/la cuve (20–30 °C selon fabricant), +20–30 % d'exposition de base, poncer légèrement le plateau |
| Pièce décollée en cours, supports restés au plateau | exposition normale trop faible ; supports trop fins ; force de levée (grande section) | matrice d'exposition, supports plus denses/épais, incliner la pièce, levée plus lente |
| Délaminage, couches séparées | sous-exposition ; levée trop rapide ; FEP détendu ou usé ; résine non homogène | agiter la résine, vérifier tension/usure du film, réduire la vitesse de levée, ajouter un temps d'attente avant exposition |
| Détails empâtés, trous bouchés, cotes gonflées | surexposition ; lumière parasite ; résine non agitée ; anti-aliasing excessif | matrice d'exposition, couvercle fermé/pièce sombre, -10 % d'exposition |
| Cuvettes, trous ou fissures dans les volumes creux (effet ventouse) | volume fermé sans trou de drainage/aération | trous de drainage et d'aération (compétence geometrie) |
| Lignes horizontales régulières | levée/descente, axe Z (jeu, graissage), variation de température | vérifier vis et rail Z, temps de repos, température stable |
| Fissures après post-traitement | sur-polymérisation UV ; IPA résiduel dans la pièce ; paroi fine sur grande surface ; pièce pleine (contraintes) | sécher complètement avant cuisson, réduire la cuisson, évider |
| Surface côté plateau rugueuse / surdimensionnée | surexposition des couches de base (normal), transition trop courte | compenser en conception ou à la découpe, couches de transition |
| Trous ou taches dans toutes les impressions au même endroit | film FEP opaque ou rayé ; écran LCD endommagé ; débris dans la cuve | test d'exposition écran (vue de la grille), filtrer la résine, changer le film |

## Calibration de l'exposition
Recommander un test calibré (matrice d'exposition, test intégré à la machine, « cones of calibration ») plutôt qu'une
valeur universelle. Les valeurs de départ viennent du fabricant de la résine pour cette machine. Une valeur validée :
proposer `create_profile` (machine + résine) et `remember`.

## Spécificités
- Machines à cuve inclinable (tilt) ou à capteur de force : forces de décollement réduites ; une levée « lente » reste
  utile pour les grandes sections.
- Résine lavable à l'eau : plus cassante, ne pas jeter l'eau de lavage chargée à l'évier (polymériser au soleil/UV, filtrer).
- Fiche catalogue Saturn 4 Ultra 12K : volume 218,88 × 122,88 × 220 mm, XY 19 × 24 µm, cuve inclinable.

## Sécurité (à rappeler si pertinent)
Gants nitrile, lunettes, ventilation, pas de résine liquide dans les canalisations, essuyer avec du papier puis
polymériser les déchets aux UV avant élimination, IPA inflammable.

## Après l'impression
Lavage et polymérisation : compétence `postprocess` (minuteurs, préréglages).
