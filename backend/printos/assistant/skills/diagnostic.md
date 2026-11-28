---
name: diagnostic
title: Diagnostic de pannes et d'échecs
description: impression ratée, défaut récurrent, machine en erreur ou hors ligne — méthode d'enquête et hypothèses testables
keywords: problème, probleme, problem, panne, échec, echec, échoué, echoue, failed, failure, fail, raté, rate, rater, erreur, error, pourquoi, why, diagnostic, diagnostiquer, ne marche pas, ne fonctionne pas, not working, défaut, defaut, defect, cassé, casse, broken, bug, ça ne colle pas, hors ligne, offline, injoignable, unreachable, déconnecté*, deconnect*, plantage, crash, bloqué, bloque, stuck, fallo, falla, problema, por qué, récurrent, recurrent, encore raté, à nouveau, de nouveau, again
related: resine, fdm, vision, entretien
---
# Compétence : diagnostic

Objectif : trouver la cause la plus probable avec le moins d'essais possible, à partir des données de l'atelier.

## 1. Collecter les faits (en parallèle, avant toute hypothèse)
- `get_printer` : état en direct, derniers événements (erreurs, déconnexions, fin anormale), profils.
- `get_print_history` filtré sur la machine, le matériau ou le modèle : l'échec est-il isolé ou répété ? Depuis quand ?
- `get_print` sur l'impression concernée : paramètres exacts, notes, statut ; `view_print_photos` si des photos existent.
- `maintenance_status` : tâches dues ou en retard (FEP, buse, courroies, graissage), compteurs.
- `list_memory` / `search_workshop` : une cause déjà identifiée par le passé, un réglage validé.
Ne pose pas de question à laquelle un outil peut répondre.

## 2. Chercher le motif
| Motif observé | Piste prioritaire |
|---|---|
| Une seule machine échoue, les autres réussissent avec le même matériau | machine : mécanique, entretien, calibration |
| Toutes les machines échouent avec un même matériau/lot | matériau : humidité, lot, température, péremption, agitation |
| Un seul modèle échoue | géométrie : orientation, supports, parois fines, maillage (→ `analyze_mesh`) |
| Échecs apparus après un changement | le changement : profil, firmware, FEP, buse, plateau, saison |
| Échec à une hauteur constante | événement à cette couche : changement de section, support qui casse, collision |
| Échecs aléatoires, intermittents | alimentation, connexion, température ambiante, fixation |
Compare l'impression ratée avec la dernière réussie équivalente : la différence de paramètres est souvent la réponse.

## 3. Hypothèses
Propose 2 à 4 hypothèses classées par probabilité. Pour chacune : pourquoi (faits cités), le test qui la confirme
ou l'écarte (le moins coûteux d'abord : inspection, nettoyage, test de calibration court plutôt qu'une pièce complète),
et le remède. Change un seul paramètre à la fois.

## 4. Connexion et pilotage
- SDCP (Elegoo) : même sous-réseau, IP fixe ou bail DHCP réservé, Wi-Fi actif sur la machine, port UDP 3000 /
  WebSocket 3030 non bloqués par le pare-feu, une seule application connectée à la fois si la machine l'impose.
- OctoPrint : URL complète, clé API valide, service démarré, imprimante connectée côté OctoPrint.
- Moonraker/Klipper : URL et port (7125 par défaut), `trusted_clients` ou clé API, état Klipper « ready ».
- `printer_command` (pause, resume, stop…) seulement si l'utilisateur le demande ou l'accepte, et si la machine le supporte.
Ne jamais inventer un code d'erreur, un message firmware ou un comportement non documenté : si un code est inconnu,
le dire et proposer de chercher dans la documentation du fabricant.

## 5. Clôturer
- Proposer `update_print_record` pour consigner la cause et le remède sur la fiche, et `remember` quand la cause est
  confirmée (ex. « Saturn #2 : décollements résolus en passant l'exposition de base à 35 s avec la résine X »).
- Si un entretien a été fait, proposer `record_maintenance_done`.

## Format de réponse
**Constat** (faits cités) → **Causes probables** (classées, avec niveau de confiance) → **Tests / actions** (ordonnés,
un changement à la fois) → **À consigner**.
