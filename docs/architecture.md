# Architecture

```
┌──────────────────────────── PRINT OS (Tauri 2, Windows) ────────────────────────────┐
│  WebView2 window: React 18 + TypeScript + Three.js           (frontend/)            │
│        │  HTTP + SSE, random per-session token, 127.0.0.1 only                       │
│        ▼                                                                            │
│  Python engine (PyInstaller folder, started and stopped by Tauri)    (backend/printos)│
│   ├─ api/          FastAPI: REST routes, event stream                                │
│   ├─ core/         config, SQLite (WAL, migrations), FTS5, event bus,                │
│   │                background jobs, secrets (Windows credential store), notifications│
│   ├─ modules/      repositories, business services, costs, automations, backups,    │
│   │                reports                                                           │
│   ├─ printers/     catalog, SDCP / OctoPrint / Moonraker adapters, monitor           │
│   ├─ mesh/         STL/OBJ/3MF loading, geometry analysis (numpy)                    │
│   ├─ simulation/   gmsh + CalculiX                                                   │
│   ├─ slicing/      slicing engines (OrcaSlicer command line), presets, slicing jobs  │
│   └─ assistant/    AI providers, tools, skills, loop with confirmation               │
└─────────────────────────────────────────────────────────────────────────────────────┘
Data: %APPDATA%\PrintOS  (printos.db, files/, thumbnails/, photos/, attachments/,
      reports/, backups/, analysis/, simulation/, slicing/, skills/)
```

Key design choices:
- **Independent modules**: each domain has its repository, service and routes; the assistant and the automations call the same services as the user interface (one single business logic).
- **Versioned migrations** (`PRAGMA user_version`): older backups are migrated when restored.
- **Heavy work in the background** (analysis, simulation, backup) with progress pushed to the interface.
- **Native append-only AI history** (required by Claude's thinking blocks), rebuilt as text when the provider is changed.

## Repository layout

```
print-os/
├── backend/            Python engine (FastAPI)
│   ├── printos/
│   │   ├── api/          HTTP routes used by the interface
│   │   ├── assistant/    AI assistant: providers, tools, memory
│   │   ├── camera/       Camera streams, timelapses, failure watch
│   │   ├── core/         SQLite database, configuration, events, background jobs
│   │   ├── mesh/         3D model analysis and repair
│   │   ├── modules/      Workshop: stock, prints, queue, plan, maintenance, costs…
│   │   ├── printers/     SDCP, OctoPrint, Moonraker protocols, file transfer
│   │   ├── simulation/   Mechanical simulation (gmsh + CalculiX)
│   │   └── slicing/      Slicing with OrcaSlicer (separate program, command line)
│   ├── tests/          Automated tests (pytest)
│   └── printos-backend.spec   PyInstaller packaging
├── frontend/           React + TypeScript + Three.js interface
│   └── src/  (pages/: one screen per file, ui/: components, lib/: API and state, three/: 3D view)
├── src-tauri/          Windows desktop application (Tauri)
├── tailnet/            Tailscale helper (Go, tsnet): phone access from anywhere
├── scripts/            Development, Windows installer, version number
├── docs/               Documentation
├── .github/            Workflows (Windows build, releases), issue templates
└── CHANGELOG.md        Version history
```

[← Back to the README](../README.md)
