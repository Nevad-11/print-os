# Slicing (OrcaSlicer)

PRINT OS slices FDM models with **OrcaSlicer**, run in the background through its command line. OrcaSlicer's window never opens: presets, settings, progress, results and errors all go through PRINT OS.

> Status: engine side and interface are in place (**Slicing** page, **Settings › Slicer**, buttons in the Library and 3D Studio). The layer-by-layer G-code preview and the assistant tools come next.

## In the interface

- **Settings › Slicer**: OrcaSlicer's state, version, path and presets folder, time limit, "Detect again" after an update; PRINT OS presets (create, change, import a file or the presets of the OrcaSlicer installed on the computer, export, delete).
- **Slicing** page (menu 3D › Slicing, `g r`, or "Slice" from the Library / 3D Studio):
  1. parts from the library, copies, automatic orientation;
  2. printer and material (optional), the three presets chosen from suggestions, PRINT OS presets or a search through OrcaSlicer's presets; "Remember these presets" links them to the printer / material;
  3. common settings (layer height, walls, solid layers, infill, supports, brim, temperatures) shown with the preset's value; any other OrcaSlicer setting in "Advanced settings"; changed values can be saved as a PRINT OS preset;
  4. run: progress, cancel; results: time, filament, cost, layers, time per feature and per layer, warnings; download the G-code / 3MF / settings used, send to a printer (start only after the "machine ready" check) or add to the queue.
- Recent slicing jobs on the right: open one to see its results, change it and slice again, or delete it.

## What has been checked

| What | How |
|---|---|
| Detection, version, system preset list, inheritance, settings changed per preset, slicing, statistics, 3MF project, errors -50 / -17 / -5, cancelling | **Real OrcaSlicer 2.5.2** command line (Linux build from Flathub), automated test `test_real_orcaslicer` |
| Same flow on Windows and Linux in CI | Simulator `backend/tests/fake_orca.py`, written from what the real 2.5.2 does |
| Windows build of OrcaSlicer (`orca-slicer.exe`) | **Not tested**: no Windows machine here. Nothing relies on what it prints in a console (see below) |

## Install and detection

- OrcaSlicer is **not bundled** with PRINT OS. Install it from its official page (<https://github.com/SoftFever/OrcaSlicer/releases>). **Version 2.5.0 or later** is required: earlier versions cannot resolve preset inheritance or write statistics from the command line.
- PRINT OS looks for it in this order: the path given in the slicer settings, the `PRINTOS_ORCA_PATH` environment variable, `C:\Program Files\OrcaSlicer\orca-slicer.exe`, `%LOCALAPPDATA%\Programs\OrcaSlicer\orca-slicer.exe`, `/Applications/OrcaSlicer.app`, then `orca-slicer` on the `PATH`.
- System presets are read from `resources/profiles/*.opc` next to the program (or the folder given in the settings).
- A version newer than the tested ones (2.5.2) is used with a warning. After an OrcaSlicer update, **Refresh** re-reads the presets and re-checks every PRINT OS preset (a preset whose parent disappeared is marked "to fix", never silently changed).

## How it works

1. **Presets** are referenced as `system:<name>` (shipped with OrcaSlicer) or `printos:<id>` (stored by PRINT OS: one system preset + the values changed on top of it).
2. For each run PRINT OS builds a private data folder: the `.opc` caches of the vendors actually used (hard-linked from a per-version copy) and three user preset files (machine, process, filament) that `inherit` the chosen system presets. OrcaSlicer resolves the inheritance itself.
3. OrcaSlicer is started with an **argument list** (never a shell): `--datadir`, `--load-settings machine;process`, `--load-filaments`, `--slice 0`, `--export-statistics`, `--outputdir`, `--arrange 1`, optional `--orient 1`, `--allow-rotations`, `--clone-objects` (copies), `--export-3mf`.
4. **Progress** is read from OrcaSlicer's log (`--logfile`, level 4): the progress pipe and `result.json` only exist on Linux builds. **Errors** come from the exit code (table in `slicing/orca.py`), with OrcaSlicer's own text when it gives one.
5. **Outputs** kept per job: `plate_N.gcode`, `plate_N.statistics.json` (time, filament, cost, per feature, per layer), `project.3mf`, `settings.json` (every resolved setting, taken from the 3MF). The data folder and the input copies are deleted.

### Facts found while testing OrcaSlicer 2.5.2 (they shape the design)

- System presets ship as binary caches (`.opc`, internal format). PRINT OS never parses them; the preset list is read from OrcaSlicer's own log (`--debug 5`: "commit_vendor_preset, got preset …"). This is **not an official interface**: the automated tests check it for each tested version.
- A user preset must sit in `<datadir>/user/default/<type>/` and carry a `version`, otherwise it is ignored.
- A setting written in a preset of the wrong type is **silently ignored**. PRINT OS therefore routes and validates every value with the option lists of OrcaSlicer 2.5.2 (`slicing/orca_keys.json`: 207 machine, 391 process, 147 filament settings).
- A filament preset whose parent does not exist is **accepted without a warning** (OrcaSlicer falls back to defaults). PRINT OS checks every parent against the preset list before running.

## Presets and links

- **PRINT OS presets**: create, change, delete; values checked (right preset type, known setting, value type). `post_process` (would run programs on this computer) and `filename_format` (would rename the outputs) are always refused.
- **Import**: an OrcaSlicer preset (`.json`) or a bundle (`.zip`, `.orca_printer`, `.orca_filament`). A chain of user presets is flattened down to the system preset it starts from; refused or misplaced settings are dropped and listed. The user presets of the OrcaSlicer installed on the computer can be listed and imported (read only, from its own folder).
- **Export**: OrcaSlicer's user preset format, which OrcaSlicer can import back.
- **Links**: a printer can be linked to a machine and a process preset, a material to a filament preset. A slicing job uses them when no preset is chosen.
- **Suggestions**: machine presets matching the printer's brand / model, process presets made for that machine, filament presets of the material's type. Only a hint: the user chooses.

### Values taken from PRINT OS records (controlled conversion)

| PRINT OS | OrcaSlicer | Note |
|---|---|---|
| Material diameter (mm) | `filament_diameter` | |
| Material density (g/cm³) | `filament_density` | |
| Spool price ÷ spool weight (g) × 1000 | `filament_cost` (per kg) | |
| Printer build volume | — | Compared with the machine preset (`printable_area`, `printable_height`); a difference above 2 mm is reported, nothing is changed |

Nothing else is converted. PRINT OS print profiles (machine × material) are not translated into OrcaSlicer settings.

## Slicing jobs

- States: `draft` → `queued` → `running` → `done` / `error` / `cancelled`. A job keeps what was asked, so it can be changed and run again.
- One slice at a time; the next ones wait. Cancel stops the OrcaSlicer process. Time limit: 30 min by default (settings). A job left running when PRINT OS was closed is marked as interrupted at the next start.
- Models come from the library (STL, OBJ, 3MF, STEP, AMF). For a **3MF, only the geometry** is passed (converted to STL): project settings or scripts it may contain are not used.
- **Send to a printer**: the existing transfer job (upload, optional start after confirmation, print record with the filament weight for the stock). Refused for printers that do not accept G-code or file upload (Bambu Lab, resin printers).
- **Add to the queue**: the G-code is attached to a new or existing queue item; its duration is read from the file.

## API

| Route | Use |
|---|---|
| `GET /api/slicing/engines` | Engines, version, compatibility, problems |
| `GET/PUT /api/slicing/settings`, `POST /api/slicing/refresh` | Path, presets folder, time limit; re-detection after an update |
| `GET /api/slicing/orca/catalog?type=&q=&vendor=` | System presets |
| `GET /api/slicing/orca/keys?type=` | Settings of a preset type |
| `GET /api/slicing/orca/suggest?printer_id=&material_id=` | Suggested presets |
| `POST /api/slicing/orca/resolve` | Every setting OrcaSlicer would use + checks |
| `/api/slicing/orca/presets` (CRUD), `…/{id}/export`, `…/import`, `/api/slicing/orca/local-presets` | PRINT OS presets |
| `GET/PUT /api/slicing/orca/links/{printer\|material\|profile}/{id}` | Links |
| `/api/slicing/jobs` (CRUD), `…/{id}/start`, `…/{id}/cancel` | Jobs |
| `GET /api/slicing/jobs/{id}/files/{name}`, `…/plates/{n}/statistics` | Outputs |
| `POST /api/slicing/jobs/{id}/send`, `…/{id}/queue` | To a printer, to the queue |

## Adding another engine

Write a `SlicerAdapter` (`backend/printos/slicing/base.py`): `status`, `catalog`, `setting_type`, `resolve`, `slice` (plus `blocked_keys`, `reserved_keys`, `encode`), declare its `technology` (`fdm` or `resin`) and model formats, then `register()` it. The managers, the API and the jobs do not change. No resin engine is provided today: OrcaSlicer only slices FDM.

## License

OrcaSlicer is licensed under the **AGPL-3.0**. PRINT OS (GPL-3.0-or-later) does not include, link or modify it: it starts the separately installed program and reads the files it writes. `orca_keys.json` only lists OrcaSlicer's setting names, to know which preset each one belongs to. If OrcaSlicer were ever bundled with the installer, its license text and its complete corresponding source code would have to be provided with it.

[← Back to the README](../README.md)
