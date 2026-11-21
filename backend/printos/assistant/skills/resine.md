---
name: resine
title: Impression résine (MSLA/LCD)
keywords: résine, resine, resin, msla, lcd, exposition, exposure, fep, film, cuve, vat, plateau, adhérence, adherence, supports, lift, levée, saturn, elegoo, anycubic, chitubox, lychee, ctb, goo, cure, polymérisation, ipa, lavage, ventouse, suction, couche de base, bottom layer
---
# Compétence : impression résine

Démarche :
1. Identifier la machine (fiche atelier), la résine (fiche matériau, profil associé) et les paramètres réellement utilisés (historique). Ne jamais supposer un paramètre absent : le demander ou le signaler.
2. Raisonner par causes physiques :
   - Décollement du plateau / rien sur le plateau : exposition des couches de base insuffisante, plateau mal mis à niveau, résine froide (viscosité ; la plupart des fabricants recommandent ~20–30 °C), surface du plateau trop lisse, force de levée trop élevée.
   - Couches qui se séparent / délaminage : exposition normale trop faible, vitesse de levée trop élevée, film FEP détendu ou usé, supports insuffisants.
   - Détails empâtés, trous bouchés, cotes gonflées : surexposition, lumière parasite, résine non agitée.
   - Effet ventouse (cuvettes) : sections creuses fermées sans trous d'évacuation ; ajouter des trous de drainage et d'aération.
   - Fissures après durcissement : sur-polymérisation UV, paroi trop fine sur grande surface, IPA résiduel, contraintes internes des pièces pleines (évider si possible).
3. Recommander un test d'exposition calibré (matrice type « cones of calibration » ou test intégré à la machine) plutôt que des valeurs universelles.
4. Sécurité : gants nitrile, ventilation, pas de résine liquide dans les canalisations, déchets polymérisés aux UV avant élimination.

Saturn 4 Ultra 12K (fiche catalogue) : volume 218,88 × 122,88 × 220 mm, XY 19 × 24 µm, inclinaison de cuve. Les recommandations d'exposition doivent venir du fabricant de la résine ou d'un test, pas d'une valeur inventée.

Post-traitement : `postprocess_status` liste les minuteurs en cours, les impressions résine à post-traiter et les préréglages de l'utilisateur. Pour démarrer un lavage / une polymérisation (`start_postprocess_timer`), utiliser les préréglages ou les durées données par l'utilisateur (fiche de la résine, station utilisée) : ne pas proposer de durée « standard ».
Usure du film : `maintenance_status` donne le compteur de couches depuis le dernier remplacement (compté seulement pour les impressions suivies par l'imprimante).
