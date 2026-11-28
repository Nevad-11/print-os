---
name: postprocess
title: Post-traitement (résine et FDM)
description: lavage, séchage et polymérisation des pièces résine avec les minuteurs ; finitions (supports, ponçage, peinture, lissage)
keywords: post-traitement, post traitement, postprocess, post-process, post-processing, posttraitement, lavage, laver, wash, washing, lavado, rinçage, rincage, ipa, isopropanol, alcool, alcohol, séchage, sechage, sécher, dry, drying, polymérisation, polymerisation, polymériser, post-cuisson, cure, curing, curado, uv, station, wash and cure, mercury, minuteur, minuteurs, timer, timers, chrono, finition, finitions, finish, finishing, poncer, ponçage, poncage, sanding, apprêt, appret, primer, peinture, painting, vernis, lissage, smoothing, acétone, acetone, retirer les supports, enlever les supports, support removal, collant, sticky, poisseux, tacky
related: resine, materiaux
---
# Compétence : post-traitement

## Résine : lavage → séchage → polymérisation
- `postprocess_status` : minuteurs en cours, impressions résine à post-traiter, préréglages de l'utilisateur (liés ou
  non à une résine).
- `start_postprocess_timer` : étapes ordonnées (`wash`, `dry`, `cure`, `other`) avec `duration_s`, lien `print_id`.
  La première étape démarre tout de suite ; les suivantes attendent l'utilisateur (la pièce se déplace à la main).
- Durées : uniquement les préréglages de l'utilisateur ou les durées qu'il donne (fiche de la résine, station
  utilisée). PRINT OS ne fournit pas de durées par défaut : ne pas en proposer de « standard ». S'il n'y en a pas,
  demander la fiche de la résine ou proposer de créer un préréglage dans la page Post-traitement.

## Bonnes pratiques résine (qualitatives)
- Lavage en deux bains (sale puis propre) ; IPA saturé → pièces collantes et blanchâtres : changer de bain.
- Résine lavable à l'eau : eau propre, ne pas jeter l'eau chargée à l'évier.
- Sécher complètement avant polymérisation (IPA ou eau piégés → fissures, blanchiment).
- Polymérisation : tourner la pièce pour une exposition homogène ; trop polymériser rend cassant et jaunit ; les
  pièces transparentes jaunissent plus vite. Retirer les supports avant (plus facile, moins de marques) ou après
  (pièces fines, déformation) selon la pièce.
- Pièce collante après polymérisation : lavage incomplet ou bain saturé, polymérisation insuffisante.
- Sécurité : gants nitrile jusqu'à polymérisation complète, IPA inflammable, ventilation.

## FDM : finitions
retrait des supports (pince coupante, cutter, chauffage léger) → ponçage progressif (grains 120 → 400 → 800+, à l'eau
pour réduire la chaleur) → apprêt garnissant → peinture. ABS : lissage aux vapeurs d'acétone (ventilation, pas de
flamme). PLA : ne se lisse pas à l'acétone. Inserts filetés à chaud, recuit (annealing) pour la tenue thermique en
acceptant un retrait : à tester sur pièce témoin.

## Clôturer
Proposer `update_print_record` (statut, notes, temps passé) ; consommables utilisés (IPA, gants) dans `list_consumables`.
