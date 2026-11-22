# Configuration

## Elegoo Saturn 4 Ultra 12K
1. Imprimantes › Ajouter › catalogue « Elegoo Saturn 4 Ultra 12K ».
2. Protocole **SDCP v3**, bouton **Détecter** (UDP 3000) ou saisie de l'IP. Réservez l'IP dans votre box.
3. Autorisez PRINT OS dans le pare-feu Windows (UDP 3000 sortant, WebSocket TCP 3030).
4. Renseignez la **puissance mesurée** (wattmètre) pour le coût électrique : Elegoo ne la publie pas.

## Assistant IA
Paramètres › Intelligence artificielle : saisissez la clé API (stockée dans le Gestionnaire d'identification Windows), choisissez le modèle, puis **Tester la connexion**. Pour un modèle local : démarrez Ollama ou LM Studio, activez le fournisseur « compatible OpenAI », cliquez **Lister** et choisissez un modèle **qui prend en charge l'appel d'outils**.

## Caméra et timelapses
Fiche imprimante › **Caméra & timelapses** : choisissez la source (caméra de l'imprimante, caméra réseau RTSP/HTTP, ou webcam USB), la rotation et la résolution, puis les réglages du timelapse (intervalle ou par couche, enregistrement automatique de chaque impression). Le direct se lance depuis la vue d'ensemble.

Même onglet › **Surveillance des échecs** : activez-la, choisissez le contrôle local et/ou l'avis de l'IA, la fréquence (toutes les N couches à partir de la couche X, délai après la couche pour que le plateau soit remonté) et l'écart minimal entre deux avis IA (chaque avis = une requête payante au fournisseur configuré). L'état, les derniers contrôles et le bouton « Tester » sont sur la vue d'ensemble de l'imprimante.

## Plan de l'atelier
Atelier › **Plan de l'atelier** : indiquez vos plages de présence par jour (plusieurs plages possibles, une plage peut passer minuit), vos absences, le temps de préparation et l'attente acceptée pour une pièce finie (résine / FDM). Optionnel : heures creuses et prix du kWh (puissance de chaque imprimante dans sa fiche). Les pièces de la file sans durée ne sont pas planifiées : indiquez l'estimation du trancheur (elle est lue toute seule dans un fichier G-code joint).

## File d'attente, entretien, post-traitement
- **File d'attente** : joignez le fichier tranché à la pièce pour pouvoir l'envoyer depuis PRINT OS ; sans fichier, choisissez « Je lance depuis l'écran de la machine ». Les fichiers joints sont inclus dans les sauvegardes et supprimés quand le dernier exemplaire est imprimé.
- **Entretien** : Entretien › Nouvelle tâche, choisissez une suggestion, puis saisissez l'intervalle de la notice du fabricant. Si l'entretien n'a pas été fait aujourd'hui, indiquez l'usage déjà accumulé. Le compteur « heures » est le temps total d'impression enregistré, pas le temps d'allumage de l'écran.
- **Post-traitement** : créez d'abord vos préréglages (durées de la fiche technique de la résine et de votre station), éventuellement liés à une résine.

## Simulation
Installez CalculiX (par ex. via PrePoMax) et indiquez le chemin de `ccx.exe` dans Paramètres › Simulation. gmsh est embarqué.

[← Retour au README](../README.md)
