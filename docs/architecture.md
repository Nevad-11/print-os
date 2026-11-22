# Architecture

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

## Dossiers du dépôt

```
print-os/
├── backend/            Moteur Python (FastAPI)
│   ├── printos/
│   │   ├── api/          Routes HTTP de l'interface
│   │   ├── assistant/    Assistant IA : fournisseurs, outils, mémoire
│   │   ├── camera/       Flux caméra, timelapses, surveillance des échecs
│   │   ├── core/         Base SQLite, configuration, événements, tâches de fond
│   │   ├── mesh/         Analyse et réparation des modèles 3D
│   │   ├── modules/      Atelier : stock, impressions, file, plan, entretien, coûts…
│   │   ├── printers/     Protocoles SDCP, OctoPrint, Moonraker, envoi de fichiers
│   │   └── simulation/   Simulation mécanique (gmsh + CalculiX)
│   ├── tests/          Tests automatisés (pytest)
│   └── printos-backend.spec   Empaquetage PyInstaller
├── frontend/           Interface React + TypeScript + Three.js
│   └── src/  (pages/ : un écran par fichier, ui/ : composants, lib/ : API et état, three/ : vue 3D)
├── src-tauri/          Application de bureau Windows (Tauri)
├── scripts/            Développement, installeur Windows, numéro de version
├── docs/               Documentation
├── .github/            Workflows (build Windows, publication des versions), modèles de tickets
└── CHANGELOG.md        Journal des versions
```

[← Retour au README](../README.md)
