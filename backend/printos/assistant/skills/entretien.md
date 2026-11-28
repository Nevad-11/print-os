---
name: entretien
title: Entretien des machines
description: tâches d'entretien dues, compteurs d'usure (heures, impressions, couches), remplacement de pièces, plan d'entretien
keywords: entretien, entretenir, maintenance, mantenimiento, révision, revision, service, compteur, compteurs, counter, usure, usé, use, wear, worn, remplacer, remplacement, replace, changer le, changer la, pièce d'usure, fep, film, écran lcd, lcd, buse, nozzle, courroie, courroies, belt, belts, graisser, graissage, lubrifier, lubrification, lubricate, grease, nettoyer, nettoyage, clean, cleaning, filtre, filter, ventilateur, fan, ptfe, rails, axe z, z axis, tension, à faire, due, en retard, overdue, échéance, echeance, intervalle, interval, quand changer, when to replace
related: diagnostic, resine, fdm
---
# Compétence : entretien

## Ce que mesure PRINT OS
Chaque tâche suit un compteur mesuré (rien n'est estimé) : heures d'impression, impressions, couches imprimées (résine,
seulement pour les impressions suivies par l'imprimante) ou jours. L'intervalle est choisi par l'utilisateur.
`maintenance_status` (option `printer_id`) : tâches, usage depuis le dernier entretien, état (à faire, bientôt),
historique.

## Répondre
1. `maintenance_status` (toutes machines ou une seule). Classer : en retard → bientôt → ok.
2. Pour chaque tâche due : ce qu'il faut faire concrètement, le matériel, la durée approximative, l'impact si on attend.
3. Relier aux échecs : si des échecs récents concernent la machine (`get_print_history`), un composant en fin
   d'intervalle est une hypothèse prioritaire (FEP usé → délaminage, trous ; buse usée → sous-extrusion, cotes ;
   courroies → décalages, ringing).
4. Une fois l'entretien fait (par l'utilisateur) : proposer `record_maintenance_done` (notes, coût, `consume_part`
   pour décompter la pièce de rechange du stock de consommables : `list_consumables`).
5. Pièce de rechange en stock bas ou absente : le signaler (consommables).

## Procédures de référence (résumé, la notice du fabricant prime)
- Film FEP/PFA/ACF : remplacer s'il est opaque, rayé, perforé ou détendu ; vérifier la tension (son « tambour ») ;
  ne jamais gratter le film avec un objet métallique.
- Bac et résine : filtrer la résine (filtre papier/maille), retirer les débris durcis, test d'exposition écran.
- Écran LCD : la durée de vie se compte en heures d'exposition ; pixels morts ou baisse de puissance → impression test.
- Axe Z / rails : nettoyer et graisser selon la notice (graisse adaptée, pas d'excès).
- Buse : remplacer en cas d'usure (filaments chargés), de diamètre agrandi, de bourrages répétés ; serrer à chaud
  selon la notice.
- Courroies : tension régulière et identique sur les deux axes (CoreXY), contrôle des poulies.
- Extrudeur : nettoyer l'engrenage (poussière de filament), vérifier la tension.
- Tube PTFE : couper l'extrémité abîmée ou remplacer s'il est brûlé ou déformé.
- Ventilateurs : dépoussiérer ; un ventilateur de hotend défaillant provoque du heat creep.

## Proposer un plan d'entretien
Si une machine n'a pas de tâches : proposer les composants pertinents (résine : film, LCD, bac, plateau, axe Z, filtre ;
FDM : buse, courroies, rails, plateau, extrudeur, ventilateurs, PTFE) et demander les intervalles à l'utilisateur
(notice du fabricant). Les tâches se créent dans la page Entretien.
