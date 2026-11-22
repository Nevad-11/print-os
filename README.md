# PRINT OS

Centre de commande de bureau pour atelier d'impression 3D (résine et FDM) : imprimantes, analyse et visualisation 3D, simulation mécanique, matériaux et stocks, historique, coûts, automatisations et assistant IA connecté aux données de l'atelier.

Toutes les données restent locales (SQLite + fichiers). Aucune donnée de démonstration n'est créée : l'application démarre vide.

---

## Fonctionnalités


| Module | Ce qui fonctionne |
|---|---|
| **Tableau de bord** | État en direct des imprimantes connectées, impressions en cours (progression, couche, temps restant), alertes (dont l'entretien dû), stocks bas, file d'attente avec lancement, minuteurs de post-traitement en cours et impressions à post-traiter, statistiques 30 jours (réussite, heures, consommation), tâches en arrière-plan. |
| **Imprimantes** | Fiches résine/FDM, catalogue (dont **Elegoo Saturn 4 Ultra 12K**, caractéristiques sourcées), profils, journal (maintenance, incidents, changements de pièces), heures d'utilisation. Surveillance via **SDCP v3** (Elegoo/Chitu, découverte réseau UDP), **OctoPrint**, **Moonraker/Klipper**. Création et clôture automatiques des fiches d'impression à partir de l'état machine. Commandes pause/reprise/arrêt et caméra **uniquement si l'imprimante les annonce**, avec confirmation et audit. |
| **Envoi d'impressions** | Depuis le tableau de bord ou la fiche imprimante : envoi d'un fichier tranché (`.goo`/`.ctb` pour SDCP, G-code pour OctoPrint/Moonraker) avec barre de progression, lancement optionnel après une liste de contrôle « machine prête », rattachement du modèle, du matériau et de la consommation estimée (déduite du stock en fin d'impression). Onglet **Fichiers** : contenu de la mémoire interne / clé USB de l'imprimante, lancement et suppression avec confirmation. |
| **Caméra & timelapses** | Vue en direct dans l'application (plein écran, photo, capture ajoutée à l'impression en cours) depuis la caméra de l'imprimante (SDCP, OctoPrint, Moonraker), une **caméra réseau** (RTSP, flux MJPEG ou image HTTP) ou une **webcam USB** branchée sur le PC. Une seule connexion à la caméra, partagée entre tous les affichages et l'enregistrement, fermée automatiquement quand plus personne ne regarde. **Timelapses** par intervalle de temps ou par couche (SDCP/Moonraker), démarrage/arrêt manuel ou automatique avec chaque impression, encodage MP4 H.264 en arrière-plan, galerie, lecteur intégré, téléchargement, reprise après plantage. **Surveillance des échecs** : contrôle de l'image toutes les N couches (ou à intervalle) pendant l'impression — contrôle local gratuit (image noire, flux figé, pièce qui ne change plus alors que l'impression avance) et, en option, avis de l'IA configurée sur la photo. En cas de doute : notification, photo jointe à la fiche d'impression, bouton Pause et « Fausse alerte ». **Alerte seulement** : PRINT OS ne met jamais en pause tout seul. FFmpeg est embarqué. |
| **File d'attente** | Pièces à imprimer, avec N exemplaires, sur une imprimante précise ou « la première imprimante résine / FDM libre ». Fichier tranché stocké par PRINT OS (optionnel), estimations du trancheur (durée, matériau), échéance, urgence, ordre modifiable, charge estimée par machine. **Lancement toujours manuel** après la liste de contrôle « machine prête » : envoi du fichier puis lancement, relance du fichier déjà présent sur l'imprimante (copies suivantes sans nouveau transfert), ou lancement depuis l'écran de la machine (le travail est rattaché automatiquement à la pièce dès qu'il démarre). Une réussite compte un exemplaire, un échec remet la pièce en file avec sa cause. Quand une imprimante se libère, la pièce suivante est proposée par notification. Imprimantes non connectées : fin d'impression indiquée à la main. |
| **Plan de l'atelier** | Répartit la file entre les imprimantes pour que vous lanciez **et** récupériez les pièces pendant vos heures de présence : une longue impression est lancée le soir pour finir à votre retour, les courtes remplissent la journée, rien ne reste la nuit sur une machine résine quand on peut l'éviter. Tient compte des absences, du temps de préparation, de l'attente acceptée par technologie, des échéances et urgences, des impressions en cours et, en option, des heures creuses. Durées : estimation du trancheur, lue automatiquement dans un fichier G-code (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D) ou reprise des impressions précédentes du même modèle ; corrigées par machine d'après les vraies durées (dès 3 impressions). Calendrier sur 24 h / 48 h / 7 jours, liste « vos interventions », comparaison chiffrée avec l'ordre simple de la file, rappel au moment de lancer, ordre appliqué à la file en un clic. **Ne lance jamais rien tout seul.** |
| **Entretien** | Tâches d'entretien par machine (film du bac, écran LCD, bac, axe Z, buse, courroies, rails…) suivies sur un compteur mesuré par PRINT OS : heures d'impression, nombre d'impressions, **couches imprimées** (relevées automatiquement sur les imprimantes SDCP/Moonraker) ou jours. **Intervalles saisis par l'utilisateur** : PRINT OS suggère quoi suivre, jamais de durée de vie. Alerte « bientôt » (seuil réglable) puis « à faire », une seule notification par niveau, événement pour les automatisations. « Effectué » remet le compteur à zéro, enregistre l'usage, le coût et les notes, écrit dans le journal de la machine et peut décompter la pièce de rechange du stock. |
| **Post-traitement** | Minuteurs de lavage, séchage et polymérisation enchaînés (la première étape démarre tout de suite, les suivantes quand la pièce a été déplacée), pause, reprise, ±1 min, fin anticipée. Notification et signal sonore à la fin de chaque étape, conservés après un redémarrage (un minuteur terminé pendant la fermeture est signalé comme tel). Liste des impressions résine réussies sans post-traitement. **Préréglages** créés par l'utilisateur, liés ou non à une résine (proposés en premier pour cette résine) : aucune durée par défaut. |
| **3D Studio** | Visualiseur STL / OBJ / 3MF (Three.js) : rotation, zoom, plusieurs modèles, mesures point à point, dimensions, filaire, volume d'impression de la machine avec test d'encombrement. **Analyse géométrique** (moteur Python, en tâche de fond) : arêtes ouvertes, non-manifold, normales incohérentes ou inversées, faces dégénérées, auto-intersections, parois fines, coques, volume, surface. Anomalies superposées en couleur dans la vue, rapport HTML. **Réparation du maillage** : soudure, faces dégénérées et doublons, arêtes non-manifold, trous (y compris plusieurs trous qui se touchent), débris isolés, orientation (cavités d'évidement conservées), fusion booléenne des coques qui se chevauchent. Le modèle réparé est enregistré comme nouveau modèle (l'original est conservé), réanalysé, et comparé avant / après (défauts, volume) ; téléchargement STL. |
| **Simulation** | Statique linéaire par éléments finis : maillage volumique **gmsh**, solveur **CalculiX** (C3D10), face encastrée / face chargée, traction uniforme, carte de contraintes de von Mises et de déplacements, facteur de sécurité, rapport. Validée contre la théorie des poutres (écart < 5 %). L'assistant interprète les résultats. |
| **Matériaux & stock** | Résines et filaments (marque, couleur, prix, contenance, densité, propriétés mécaniques/thermiques), mouvements de stock tracés, seuils d'alerte, consommables (IPA, gants, FEP, buses…), profils d'impression machine × matériau. |
| **Impressions** | Historique complet (machine, modèle, matériau, profil, paramètres, durée, consommation, résultat, cause d'échec, photos). Déduction du stock une seule fois en fin d'impression. Coût calculé et enregistré par impression. |
| **Bibliothèque** | Import multiple, stockage dédoublonné (SHA-256), miniatures générées automatiquement, catégories, tags, source, licence, description, pagination et recherche. |
| **Coûts** | Matériau (volume ou quantité, supports), électricité (puissance mesurée × durée + post-traitement), amortissement machine, consommables, main-d'œuvre, provision pour échecs, marge. Les données manquantes sont signalées et exclues — jamais remplacées par une valeur inventée. |
| **Automatisations** | Scénarios déclenchés par événement (fin/échec d'impression, stock bas, imprimante hors ligne/en erreur, sauvegarde, analyse) ou par planification (intervalle, quotidienne, jours choisis), avec conditions. Actions : notification, sauvegarde, rapport (stock, activité), vérification de stock, webhook. Historique d'exécution, test manuel. |
| **Assistant IA** | Multimodal (texte, photos, PDF*, fichiers texte/G-code, fichiers 3D analysés par outil). 33 outils reliés aux modules (recherche, état machines, inventaire, historique, file d'attente, entretien, post-traitement, analyse 3D, coûts, simulation, photos d'impression…). **Toute action qui modifie l'atelier ou pilote une machine attend une confirmation explicite** (carte de validation, journal d'audit). Mémoire technique persistante et modifiable. 7 compétences spécialisées sélectionnées automatiquement (résine, FDM, matériaux, géométrie, vision, diagnostic, finances), extensibles par fichiers Markdown. Fournisseurs : **Anthropic Claude** (par défaut `claude-opus-5-5`), **OpenAI**, **serveurs compatibles OpenAI locaux** (Ollama, LM Studio, vLLM…). |
| **Recherche globale** | Plein texte (SQLite FTS5, accents ignorés, préfixes) sur imprimantes, matériaux, consommables, profils, impressions, file d'attente, modèles, conversations et mémoire. `Ctrl+K`. |
| **Notifications** | Centre de notifications persistant, toasts en direct (SSE), notifications système Windows. |
| **Paramètres** | Général, IA (fournisseurs, modèles, clés, test de connexion), coûts, sauvegardes (création, vérification d'intégrité, import, restauration, rotation), simulation (chemin de CalculiX), sécurité (stockage des secrets, journal d'audit). |

\* PDF : fournisseur Anthropic uniquement.

---

## Télécharger

Les installeurs Windows (`.msi` et `.exe`) sont publiés dans les [versions (Releases)](../../releases). Le détail de chaque version est dans [CHANGELOG.md](CHANGELOG.md).

## Documentation

| Document | Contenu |
|---|---|
| [Configuration](docs/configuration.md) | Saturn 4 Ultra, assistant IA, caméra, plan de l'atelier, file d'attente, simulation |
| [Développement et installeur](docs/developpement.md) | Lancer en développement, tests, construire l'installeur Windows |
| [Architecture](docs/architecture.md) | Moteur Python, interface, base de données, structure des dossiers |
| [Sécurité](docs/securite.md) | Jeton, clés API, réseau, journal d'audit |
| [Ce qui a été vérifié](docs/verification.md) | Tests automatisés et parcours réellement effectués |
| [Limitations](docs/limitations.md) | Ce qui n'est pas pris en charge ou pas vérifié sur machine réelle |
| [Publier une version](docs/publier-une-version.md) | Numéro de version, journal, installeurs attachés automatiquement |

## Licence

PRINT OS est un logiciel libre sous licence **GNU GPL v3 ou ultérieure** (voir [LICENSE](LICENSE)) : vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de redistribuer aussi le code source sous la même licence. Fourni **sans aucune garantie**.

L'installeur contient des composants tiers sous leurs propres licences, dont Gmsh et FFmpeg (GPL) : voir [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
