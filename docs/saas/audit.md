# Audit before the move to a service

State examined: commit `d02fa77` (version 1.9.1 and the fixes after it). Everything below was read in the code or run; the existing documentation was only used as a starting point.

## Reference before any change

- Engine tests on the untouched commit: **189 passed, 4 skipped, 1 failed**. The failure (`test_camera.py::test_rtsp_stream_via_ffmpeg`) needs GStreamer, absent from the Linux container used; it is not a defect of the code.
- About 45,700 tracked lines. 222 HTTP routes, 46 assistant tools, 1 database (SQLite, versioned migrations).

## What is there

| Part | Content | For the service |
|---|---|---|
| `backend/printos/modules`, `api/workshop.py` | Business rules: stock, prints, costs, maintenance, post-processing, statistics | **Reused as is.** Plain functions over a repository; nearly standard SQL |
| `backend/printos/printers` | Drivers (SDCP, Moonraker, OctoPrint, PrusaLink, Bambu, serial), monitor, control | **Reused as is, on the workshop's side**: this is the Bridge |
| `backend/printos/camera`, `slicing`, `simulation`, `mesh` | FFmpeg, OrcaSlicer, gmsh + CalculiX, trimesh | Heavy or tied to the workshop: stay local first |
| `backend/printos/assistant` | Providers, 46 tools, confirmation loop | Reusable once keys, quotas and history belong to a workspace |
| `backend/printos/core` | Database, settings, event bus, jobs, secrets | Reused, **after removing the "one workshop per process" assumption** |
| `frontend/src` | React pages, component kit, translations (3 languages) | **Reused**: same pages, a second entry point |
| `src-tauri`, `tailnet` | Desktop shell, phone access through Tailscale | Desktop only |

The business modules import neither Tauri nor anything from a browser. Loading all the API routes loads no heavy package (gmsh, trimesh, AI, serial, MQTT): they are imported when used. This is what makes one code base for three programs realistic.

## What prevented several users

| Obstacle | Where | Answer |
|---|---|---|
| One SQLite file, opened from anywhere | `core/db.py` | Second database behind the same functions (`db.set_backend`) |
| Settings, language, secrets, event bus, jobs: one per process | `core/*` | They look up the current workspace (`core/tenancy.py`), a no-op on the desktop |
| Rows without an owner, guessable numbers | whole schema | `workspace_id` in every table and every key, row-level security in PostgreSQL |
| One token, no notion of a person | `main.py` (`auth`) | Accounts, sessions, roles; the engine's token is not used by the service |
| Accent-insensitive search with SQLite FTS5 | `core/search.py` | Same words, same ranking idea, PostgreSQL text search |
| Printers reached directly | `printers/monitor.py` | `monitor.remote`: the state comes from a Bridge, commands go through it |
| Local paths, `subprocess` | library, slicing | Not opened by the service until each has its own answer (see the [roadmap](roadmap.md)) |
| Webhooks to any address | automations | Sent by the service itself, to public servers only ([security](security.md)) |

## Map of the features

Where each one runs once finished — **A** cloud only, **B** needs the Bridge, **C** both, **D** desktop only — and where it stands today. The list of routes behind it is in `backend/printos_cloud/modules.py`; the test `test_every_engine_route_has_a_place` fails if a route of the engine is neither served nor listed as still to do.

| Feature | Class | In the service today | What is left |
|---|---|---|---|
| Dashboard, statistics | A | **Yes** | — |
| Printer records, profiles, log | A | **Yes** | — |
| Printer state in real time | B | **Yes** | — |
| Pause, resume, stop | B | **Yes**, off until allowed on the Bridge | — |
| Discovery, adding a printer | B | **Yes**; an access code is typed on the Bridge | — |
| Machine control (axes, heaters, macros) | B | **Yes**, off until allowed on the Bridge | — |
| G-code console, raw state of a machine | D | In the workshop only | — |
| Sending a print | B | **Yes**, off until allowed on the Bridge | — |
| Files on the printer (list, delete, start) | B | **Yes**, off until allowed on the Bridge | — |
| Cameras (live view, photo added to a print) | B | **Yes**, off until allowed on the Bridge | — |
| Timelapses (start, stop, films) | B | **Yes**, off until allowed on the Bridge | — |
| Timelapse settings, failure watch and its alerts | B | **Yes**, off until allowed on the Bridge | — |
| Which camera (address, device, rotation), AI opinion of the watch | D | Set in the workshop only | — |
| Print history, photos | A | **Yes**, fed by the Bridge, also after a cut | — |
| Print queue, workshop plan | C | **Yes** | — |
| Automatic starts | D | Programmed in the workshop only | — |
| Maintenance | A | **Yes** | — |
| Post-processing timers | A | **Yes** | — |
| Materials, stock, consumables | A | **Yes** | — |
| Costs | A | **Yes** | — |
| Notifications | A | **Yes**, in the interface and on the devices that ask for them; by e-mail through an automation | A trial on a real telephone |
| Search | A | **Yes**, over the modules served | Follows the modules |
| Library | A | **Yes**, with a storage limit | Bringing the desktop's own files |
| 3D Studio (viewer) | A | **Yes** | — |
| Reports | A | **Yes** | — |
| Mesh analysis and repair | C | **Yes**, computed by the service | — |
| Slicing (OrcaSlicer) | B | **Yes**, by the OrcaSlicer of a computer of the workshop, if it allows it | Importing presets straight from that OrcaSlicer |
| Simulation (gmsh, CalculiX) | C | **Yes**, by a computer of the workshop, if it allows it | Cloud workers if there is demand |
| Automations | C | **Yes**, with e-mails to the members; those of the application stay on the computer | — |
| AI assistant, its tools and memory | C | **Yes**, with each workspace's own key, private conversations and the tools of the modules served | Models of the workshop's computers |
| Backups | D, A for the export | Export of a workspace (JSON) and of its files (ZIP); **import** of the desktop's workshop | Models and photos in the import |
| Audit log | A | Security log of the workspace | Merge both |
| Phone access (Wi-Fi, Tailscale) | D | — | Replaced by the web interface for cloud users |
| Association with the cloud, its permissions | D | Managed in the application's settings | — |
| Installation, updates, tray, data folder | D | — | — |

Nothing was removed from the desktop application. In the service, a module that is not ready has no menu entry, and its routes answer 404.
