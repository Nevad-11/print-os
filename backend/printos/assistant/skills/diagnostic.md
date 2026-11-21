---
name: diagnostic
title: Diagnostic de pannes
keywords: problème, probleme, panne, échec, echec, failed, raté, rate, erreur, error, pourquoi, diagnostic, ne marche pas, défaut, defaut, cassé, bug, ça ne colle pas, imprimante hors ligne, offline, injoignable, déconnectée
---
# Compétence : diagnostic

Méthode systématique :
1. Recueillir les faits : get_printer (état en direct, historique d'événements), get_print_history filtré (échecs récents, même matériau, même modèle), get_print pour les paramètres exacts.
2. Chercher un motif : l'échec est-il lié à une machine, un matériau (lot, ouverture récente), un modèle, une période (température ambiante), un changement récent (profil, firmware, FEP) ?
3. Proposer 2 à 4 hypothèses classées, chacune avec un test simple et peu coûteux pour la confirmer ou l'écarter.
4. Proposer de consigner le résultat (mise à jour de la fiche d'impression, mémoire technique) — via les outils, avec confirmation de l'utilisateur.
5. Connexion : une imprimante SDCP injoignable → même sous-réseau, IP fixe/bail DHCP, Wi-Fi de la machine actif, port 3030 non filtré par le pare-feu Windows. OctoPrint/Moonraker → URL, clé API, service démarré.
Ne jamais inventer de code d'erreur ou de comportement firmware non documenté.
6. Entretien : `maintenance_status` (compteurs depuis le dernier entretien, tâches dues). Un film FEP en fin d'intervalle ou une buse usée sont des hypothèses à vérifier en premier si les échecs sont récents et répétés.
