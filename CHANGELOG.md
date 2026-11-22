# Journal des versions

Les installeurs Windows de chaque version sont attachés à la page [Releases](../../releases).
Numérotation : `majeure.mineure.correctif` — une nouvelle fonction augmente la mineure, une correction seule le correctif.

## 1.3.0 — 2026-11-22

### Nouveau
- **Plan de l'atelier** : quand lancer chaque impression de la file et sur quelle machine, pour lancer et retirer les pièces pendant vos heures de présence (longues impressions le soir, pas de pièce résine laissée la nuit quand on peut l'éviter). Absences, préparation, attente acceptée, échéances, urgences, heures creuses en option. Calendrier, liste des interventions, comparaison avec l'ordre de la file, rappels, application à la file. Ne lance jamais rien tout seul.
- Durée lue automatiquement dans un fichier G-code joint à la file (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D) ; durées corrigées par machine d'après les vraies impressions.
- Outil de l'assistant IA « plan de l'atelier ».

### Divers
- Documentation rangée dans `docs/`, journal des versions, publication automatique des installeurs.
- Test d'envoi d'impression rendu fiable (il échouait parfois en lisant le stock trop tôt).

## 1.2.0 — 2026-11-22

### Nouveau
- **Surveillance des échecs par caméra** : contrôle de l'image toutes les N couches (image noire, flux figé, pièce qui ne change plus) et avis de l'IA en option. Alerte, photo jointe à l'impression, boutons Pause et « Fausse alerte ». Jamais de pause automatique ; non validée sur de vrais échecs.

### Corrections
- Moonraker (Neptune 4…) : une impression terminée n'est plus enregistrée comme annulée quand la machine repasse directement au repos ; l'issue est lue dans l'historique de Moonraker.
- Simulation : temps écoulé affiché, bouton Annuler (CalculiX arrêté), limite de temps ; sous Windows une DLL manquante de CalculiX ne bloque plus le calcul en silence.
- Simulation : les pièces arrondies ne font plus échouer CalculiX ; message clair vers « Réparer » pour une surface ouverte ou qui se croise.

## 1.1.0 — 2026-11-21

### Nouveau
- **Réparation du maillage** : soudure, faces dégénérées et doublons, arêtes non-manifold, trous, débris, orientation (cavités conservées), fusion des coques qui se chevauchent. Le modèle réparé est un nouveau modèle, l'original est conservé.

## 1.0.0 — 2026-11-21

Première version publiée (pré-version).
- Imprimantes SDCP (Elegoo Saturn 4 Ultra 12K), OctoPrint, Moonraker : suivi en direct, commandes, envoi de fichiers.
- Caméra en direct et timelapses ; caméra de la Saturn 4 Ultra confirmée sur machine réelle.
- File d'attente, suivi de l'entretien, minuteurs de post-traitement.
- 3D Studio (analyse, mesures), simulation mécanique (gmsh + CalculiX), matériaux et stocks, historique, coûts, automatisations, sauvegardes, assistant IA.
