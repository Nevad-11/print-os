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

## Architecture

```
┌──────────────────────────── PRINT OS (Tauri 2, Windows) ────────────────────────────┐
│  Fenêtre WebView2 : React 18 + TypeScript + Three.js        (frontend/)             │
│        │  HTTP + SSE, jeton aléatoire par session, 127.0.0.1 uniquement             │
│        ▼                                                                            │
│  Moteur Python (sidecar PyInstaller, lancé et arrêté par Tauri)   (backend/printos) │
│   ├─ api/          FastAPI : routes REST, flux d'événements                          │
│   ├─ core/         config, SQLite (WAL, migrations), FTS5, bus d'événements,         │
│   │                tâches de fond, secrets (trousseau Windows), notifications        │
│   ├─ modules/      dépôts, services métier, coûts, automatisations, sauvegardes,     │
│   │                rapports                                                          │
│   ├─ printers/     catalogue, adaptateurs SDCP / OctoPrint / Moonraker, moniteur     │
│   ├─ mesh/         chargement STL/OBJ/3MF, analyse géométrique (numpy)               │
│   ├─ simulation/   gmsh + CalculiX                                                   │
│   └─ assistant/    fournisseurs IA, outils, compétences, boucle avec confirmation   │
└─────────────────────────────────────────────────────────────────────────────────────┘
Données : %APPDATA%\PrintOS  (printos.db, files/, thumbnails/, photos/, attachments/,
          reports/, backups/, analysis/, simulation/, skills/)
```

Choix structurants :
- **Modules indépendants** : chaque domaine a son dépôt, son service et ses routes ; l'assistant et les automatisations appellent les mêmes services que l'interface (une seule logique métier).
- **Migrations versionnées** (`PRAGMA user_version`) : les sauvegardes anciennes sont migrées à la restauration.
- **Traitements lourds en arrière-plan** (analyse, simulation, sauvegarde) avec progression poussée à l'interface.
- **Historique IA natif en ajout seul** (exigence des blocs de réflexion de Claude), reconstruit en texte si l'on change de fournisseur.

---

## Démarrage (développement)

Prérequis : Python 3.12+, Node.js 20+, (Rust stable pour l'application de bureau).

```bash
python -m venv .venv
```
```bash
.venv/bin/pip install -r backend/requirements-dev.txt
```
```bash
npm install && npm --prefix frontend install
```

Mode navigateur (moteur sur :8765 + Vite sur :5173) :
```bash
bash scripts/dev.sh
```
puis ouvrir `http://localhost:5173`.

Application de bureau en développement (moteur lancé à la main) :
```bash
PRINTOS_DEV_BACKEND=1 PRINTOS_TOKEN=dev npm run tauri dev
```

Tests du moteur :
```bash
npm test
```

## Installeur Windows

Sous Windows (PowerShell) :
```powershell
./scripts/build-windows.ps1
```
Produit `src-tauri/target/release/bundle/msi/*.msi` et `nsis/*.exe`. Le workflow `.github/workflows/windows.yml` fait la même chose en CI (tests, moteur PyInstaller, typecheck, bundle).

---

## Configuration

### Elegoo Saturn 4 Ultra 12K
1. Imprimantes › Ajouter › catalogue « Elegoo Saturn 4 Ultra 12K ».
2. Protocole **SDCP v3**, bouton **Détecter** (UDP 3000) ou saisie de l'IP. Réservez l'IP dans votre box.
3. Autorisez PRINT OS dans le pare-feu Windows (UDP 3000 sortant, WebSocket TCP 3030).
4. Renseignez la **puissance mesurée** (wattmètre) pour le coût électrique : Elegoo ne la publie pas.

### Assistant IA
Paramètres › Intelligence artificielle : saisissez la clé API (stockée dans le Gestionnaire d'identification Windows), choisissez le modèle, puis **Tester la connexion**. Pour un modèle local : démarrez Ollama ou LM Studio, activez le fournisseur « compatible OpenAI », cliquez **Lister** et choisissez un modèle **qui prend en charge l'appel d'outils**.

### Caméra et timelapses
Fiche imprimante › **Caméra & timelapses** : choisissez la source (caméra de l'imprimante, caméra réseau RTSP/HTTP, ou webcam USB), la rotation et la résolution, puis les réglages du timelapse (intervalle ou par couche, enregistrement automatique de chaque impression). Le direct se lance depuis la vue d'ensemble.

Même onglet › **Surveillance des échecs** : activez-la, choisissez le contrôle local et/ou l'avis de l'IA, la fréquence (toutes les N couches à partir de la couche X, délai après la couche pour que le plateau soit remonté) et l'écart minimal entre deux avis IA (chaque avis = une requête payante au fournisseur configuré). L'état, les derniers contrôles et le bouton « Tester » sont sur la vue d'ensemble de l'imprimante.

### Plan de l'atelier
Atelier › **Plan de l'atelier** : indiquez vos plages de présence par jour (plusieurs plages possibles, une plage peut passer minuit), vos absences, le temps de préparation et l'attente acceptée pour une pièce finie (résine / FDM). Optionnel : heures creuses et prix du kWh (puissance de chaque imprimante dans sa fiche). Les pièces de la file sans durée ne sont pas planifiées : indiquez l'estimation du trancheur (elle est lue toute seule dans un fichier G-code joint).

### File d'attente, entretien, post-traitement
- **File d'attente** : joignez le fichier tranché à la pièce pour pouvoir l'envoyer depuis PRINT OS ; sans fichier, choisissez « Je lance depuis l'écran de la machine ». Les fichiers joints sont inclus dans les sauvegardes et supprimés quand le dernier exemplaire est imprimé.
- **Entretien** : Entretien › Nouvelle tâche, choisissez une suggestion, puis saisissez l'intervalle de la notice du fabricant. Si l'entretien n'a pas été fait aujourd'hui, indiquez l'usage déjà accumulé. Le compteur « heures » est le temps total d'impression enregistré, pas le temps d'allumage de l'écran.
- **Post-traitement** : créez d'abord vos préréglages (durées de la fiche technique de la résine et de votre station), éventuellement liés à une résine.

### Simulation
Installez CalculiX (par ex. via PrePoMax) et indiquez le chemin de `ccx.exe` dans Paramètres › Simulation. gmsh est embarqué.

---

## Sécurité

- API liée à `127.0.0.1` uniquement, refus de toute autre interface ; jeton aléatoire de 256 bits généré à chaque lancement et transmis par l'environnement (pas en ligne de commande).
- Clés API et identifiants d'imprimantes dans le **trousseau du système** ; jamais en base, jamais dans les sauvegardes, jamais renvoyés en clair à l'interface. Sans trousseau (Linux sans Secret Service), repli chiffré local signalé comme moins sûr.
- CSP stricte dans la WebView ; aucune permission shell côté interface.
- Chemins de fichiers vérifiés (pas de traversée de répertoire), archives de sauvegarde vérifiées (manifeste, SHA-256, `PRAGMA integrity_check`) avant restauration, sauvegarde de sécurité automatique.
- Actions de l'assistant soumises à confirmation et journalisées ; commandes machine limitées aux capacités annoncées par l'imprimante.

---

## Ce qui a été vérifié

- 35 tests automatisés du moteur au total ; parmi eux, 16 tests de base : API et authentification, stock et alertes, cycle de vie d'une impression (déduction unique du stock, heures machine), coûts, import/analyse/rapport/recherche, sauvegarde → restauration, automatisations, mémoire, boucle de l'assistant avec confirmation/refus, **format exact des requêtes Anthropic** (contre un serveur simulé), **surveillance SDCP de bout en bout contre une carte mère simulée** conforme à la spécification, détection de chaque défaut de maillage, **simulation comparée aux solutions analytiques** (compression et flexion, écart < 5 %).
- Parcours complet de l'interface dans Chromium (Playwright) : ajout d'imprimante depuis le catalogue avec suivi en direct, matériaux, import bibliothèque, analyse et superposition des défauts, mesures, simulation et carte de contraintes, coûts, automatisations, paramètres, recherche, thème sombre, affichage mobile.
- Envoi d'impressions : 4 tests, dont un parcours complet contre une carte mère simulée qui applique la spécification SDCP (décalages en octets, UUID constant, contrôle MD5, liste, suppression, lancement, codes de refus), adoption de la fiche « planifiée » par le moniteur et déduction du stock en fin d'impression ; formes des requêtes OctoPrint et Moonraker. Parcours dans l'interface : envoi de 3 Mo, lancement, fiche et onglet Fichiers.
- Caméra : 7 tests contre de vraies sources (flux MJPEG HTTP, image HTTP, **flux RTSP H.264 servi par GStreamer**), deux spectateurs simultanés sur une seule connexion, libération du flux à la déconnexion, timelapse par intervalle encodé en MP4 lisible avec reprise de lecture (requêtes Range), timelapse par couche démarré et arrêté automatiquement par une impression SDCP simulée, reconstitution d'un timelapse interrompu par un plantage. Parcours dans l'interface : direct 1280×720, enregistrement, encodage, lecture.
- File d'attente, entretien, post-traitement : 8 tests, dont deux copies d'une pièce envoyées puis relancées sur une carte mère SDCP simulée (la seconde sans nouveau transfert), le rattachement d'un travail lancé depuis l'écran de la machine, les échecs remis en file, les compteurs (heures, impressions, couches, jours), une seule notification par niveau, le décompte de la pièce de rechange, les minuteurs enchaînés (pause, prolongation, fin anticipée, fin pendant la fermeture), la migration d'une base existante et les outils de l'assistant. Parcours dans l'interface : ajout avec fichier, réordonnancement, envoi et lancement vers la carte simulée, lancement manuel et fin sur une imprimante non connectée, entretien effectué, minuteur de lavage puis polymérisation, tableau de bord, affichage mobile.
- Réparation du maillage : 12 tests avec volumes exacts (trous, orientation locale et globale, doublons, « nageoire » non-manifold, coques superposées, cavités et pièce dans une cavité, débris, surface dense percée de 100 à 5 000 trous avec 300 faces retournées : étanche, volume à 0,01 % près, en ~5 s pour 65 000 faces), API et outil de l'assistant. Parcours dans l'interface : analyse, réparation (score 25 → 100), ouverture du modèle réparé.
- Surveillance des échecs : 5 tests (mesures d'image, alerte unique quand l'image ne change plus, image noire et flux figé, verdicts de l'IA avec un fournisseur simulé, planification par couche et contrôle manuel par l'API). Interface : vérification des types et compilation.
- Fin d'impression Moonraker : 7 tests contre un Moonraker simulé (travail terminé alors que l'état est repassé directement à « standby », annulation, arrêt de Klipper, sans historique).
- Simulation : pièce ronde (tore) résolue, surface qui se croise refusée avec un message qui renvoie vers « Réparer », annulation pendant le calcul (CalculiX arrêté, aucun processus restant), limite de temps, tâche annulée pendant l'attente.
- Plan de l'atelier : 10 tests (plages qui passent minuit et absences, lecture de la durée dans 4 formats de G-code, réglages invalides refusés, plan comparé à l'ordre de la file sur le même simulateur, lancements toujours dans les plages de présence, deux machines résine, pièce urgente avec échéance, pièce sans durée, durée reprise de l'historique, facteur de correction appris, impression en cours sur une machine non connectée, ordre appliqué à la file, rappel envoyé une seule fois, lancement décalé en heures creuses, résine lancée plus tard pour ne pas attendre toute la nuit, outil de l'assistant). Parcours dans l'interface : réglages, calendrier, interventions, lancement depuis le plan avec la bonne machine présélectionnée, application à la file, tableau de bord, affichage mobile.
- Moteur empaqueté (PyInstaller) : démarrage, analyse et simulation fonctionnent depuis le binaire autonome.
- Application de bureau Tauri construite (paquet Linux .deb) et lancée sous écran virtuel : le moteur démarre automatiquement sur un port aléatoire, le jeton n'apparaît pas dans la ligne de commande, l'API refuse les accès non authentifiés, et le moteur s'arrête de lui-même si l'application est tuée brutalement.

## Limitations et intégrations nécessitant une configuration externe

- **Saturn 4 Ultra / SDCP** : implémenté d'après la spécification publiée par CBD-Tech et testé contre un simulateur, **pas contre une machine réelle**. Le comportement peut varier selon le firmware.
- **Envoi vers la Saturn** : la spécification laisse des points ouverts (unité du champ `Offset`, taille exacte d'un paquet, forme du nom passé au lancement). Choix retenus : décalage en octets, paquets de 1 Mio, nom simple puis chemin `/local/…` en repli. Aucun projet communautaire consulté n'utilise cette méthode d'envoi (Cassini, sur Saturn 3 Ultra, passe par une autre commande, la 256) : le premier essai réel est à faire avec un petit fichier. La consommation de résine n'est pas transmise par le protocole : elle se saisit (ou se reprend du trancheur) dans la fiche d'impression.
- **Caméra de la Saturn 4 Ultra** : vue en direct **confirmée sur une machine réelle** (Saturn 4 Ultra 12K). Flux RTSP obtenu par la commande SDCP 386. La caméra n'accepte que 2 flux simultanés et ne libère une connexion fermée brutalement qu'au redémarrage de l'imprimante : PRINT OS ferme donc FFmpeg proprement (TEARDOWN), espace et limite les reconnexions, et n'ouvre le flux qu'à partir de la couche 3. Si l'erreur « Invalid data found when processing input » apparaît, éteignez puis rallumez l'imprimante. Les timelapses sur la machine réelle restent à confirmer. Le timelapse interne de l'imprimante (commande 387) n'est pas utilisé : sa récupération n'est pas documentée.
- **Webcams USB** : la détection et la capture passent par DirectShow sous Windows ; ce chemin n'a pas pu être testé ici (Linux, sans webcam).
- **OctoPrint / Moonraker** : implémentés selon leurs API documentées, non testés contre une instance réelle.
- **IA** : aucun appel réel n'a été effectué pendant le développement (pas de clé). Le format Anthropic est vérifié par test ; OpenAI et serveurs locaux suivent l'API Chat Completions standard. Les modèles locaux doivent gérer l'appel d'outils. Le repli serveur en cas de refus (`fallbacks: "default"`) est activé pour les modèles Claude qui le prennent en charge.
- **Compteur de couches** : relevé seulement pour les impressions suivies par une imprimante connectée qui annonce les couches ; les impressions saisies à la main ou sur machine non connectée ne sont pas comptées (la page Entretien le signale). Aucun protocole pris en charge ne donne le temps d'exposition réel de l'écran LCD.
- **File d'attente** : PRINT OS ne lance jamais une impression tout seul (impossible de vérifier à distance que le plateau est vide). Les estimations de durée et de matériau sont celles que vous saisissez.
- **Plan de l'atelier** : c'est une aide, pas une garantie. Le plan n'est juste que si les durées et les horaires le sont ; les durées des fichiers résine (.goo, .ctb…) ne sont pas lues (format binaire), saisissez-les. La recherche du meilleur ordre est approchée (recherche locale bornée), pas un optimum prouvé. Une machine hors ligne est planifiée comme disponible (signalé). La consommation électrique est estimée à puissance constante. Les pièces « urgentes » restent en tête de la file d'attente même après « Appliquer à la file ».
- **Surveillance des échecs** : **non validée sur de vrais échecs d'impression**. C'est un indicateur, pas un détecteur fiable : fausses alertes et échecs manqués sont possibles. Le contrôle local ne « voit » pas un décollement, seulement une image qui ne change plus, noire ou figée ; sur une imprimante résine, la pièce est souvent cachée ou à l'envers et l'image change peu. L'appel réel à l'IA avec image n'a pas été testé contre l'API (format suivi d'après la documentation, testé avec un fournisseur simulé). Aucune pause automatique.
- **Réparation du maillage** : un trou est bouché par une surface plane (ou un éventail s'il n'est pas plan), la forme d'origine d'un grand trou n'est pas reconstruite. Les auto-intersections à l'intérieur d'une même coque et les parois trop fines ne sont pas corrigées (signalées par la réanalyse). Au-delà de 200 coques, l'imbrication (cavités) n'est pas vérifiée. MeshFix n'est pas utilisé : sa licence GPL imposerait la GPL à PRINT OS.
- **Simulation** : élasticité linéaire isotrope, petites déformations, sans anisotropie d'impression ni effet de post-polymérisation ; conditions aux limites simplifiées (faces de la boîte englobante). CalculiX doit être installé séparément sous Windows.
- **Analyse 3D** : détection et rapport, pas de réparation automatique. Épaisseur de paroi mesurée sur un échantillon de 4 000 faces ; auto-intersections bornées en temps (résultat marqué « partiel » si nécessaire). Unités STL supposées en millimètres.
- **Installeur Windows** : script et workflow CI fournis ; la génération MSI/NSIS et l'exécution sous Windows n'ont pas pu être faites dans l'environnement de développement (Linux). Les parties propres à Windows (trousseau Windows, surveillance du processus parent via l'API Win32, notifications système) ne sont donc pas encore vérifiées sur une vraie machine Windows.
