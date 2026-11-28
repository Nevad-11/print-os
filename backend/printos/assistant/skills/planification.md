---
name: planification
title: Planification et file d'attente
description: organiser la production — file d'attente, plan de l'atelier (quand lancer quoi, sur quelle machine), délais, séries
keywords: file d'attente, file, queue, cola, planifier, planification, planning, plan, plan de nuit, schedule, ordonnancement, ordonnancer, programmer, programmation, prochaine impression, next print, quoi lancer, what to print, lancer ce soir, cette nuit, tonight, overnight, demain, tomorrow, délai, delai, deadline, échéance, due date, urgent, urgente, priorité, priorite, priority, production, série, serie, batch, lot, exemplaires, copies, combien de temps, how long, quand sera, when will, disponible, machine libre, libre, idle, occupée, heures creuses, off-peak, lancement automatique, autostart, auto-start, répartir, repartir, distribuer, charge de travail, workload
related: tranchage, finances
---
# Compétence : planification

## Outils
- `list_queue` : éléments (ordre, exemplaires faits/demandés, machine ou technologie, fichier joint, durée, matière,
  échéance, urgence, état). `include_finished` pour l'historique.
- `workshop_plan` : quand lancer chaque élément et sur quelle machine, pour lancer et récupérer les pièces pendant
  les heures de présence de l'utilisateur, avec comparaison à l'ordre simple de la file (gain chiffré).
- `add_to_queue` (sans fichier : l'utilisateur joint le fichier tranché) ; `add_slice_to_queue` pour un tranchage
  terminé (durée lue dans le G-code). Ces actions demandent confirmation.
- `list_printers` / `get_printer` : machines libres, en cours, en erreur.

## Répondre à « que lancer maintenant / ce soir ? »
1. `workshop_plan` + état des machines. 2. Annoncer pour chaque machine : élément, heure de lancement, fin prévue,
quand la pièce sera récupérée. 3. Signaler les blocages : élément sans fichier, sans durée, matière en stock
insuffisant (`list_materials`), machine en entretien dû (`maintenance_status`), échéance intenable.

## Limites à connaître
- Le plan est une suggestion : rien ne démarre une imprimante, sauf le lancement automatique réglé machine par machine
  dans l'interface (« plateau confirmé » ou « entièrement automatique »), avec ses vérifications. L'assistant ne
  l'active pas.
- Sa qualité dépend des durées (estimation du trancheur ou historique, corrigée par machine après 3 impressions
  lancées depuis la file) et des heures de présence saisies dans Plan. Si elles manquent, le dire.
- Résine : la durée dépend de la hauteur, pas du nombre de pièces → regrouper les pièces sur un même plateau.
- FDM : la durée croît avec le nombre de pièces ; une pièce ratée sur un plateau plein peut tout gâcher.

## Séries et délais
Pour « N pièces pour vendredi » : durée unitaire (tranchage ou historique), pièces par plateau, machines compatibles,
taux de réussite (`get_statistics`) → nombre de lancements, marge de sécurité, faisabilité. Proposer `add_to_queue`
avec `quantity`, `urgent` si besoin. Le coût de la série : compétence `finances`.

## Format
Tableau par machine (lancement, élément, fin, récupération) → points d'attention → actions proposées.
