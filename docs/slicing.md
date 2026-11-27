# Slicing (OrcaSlicer)

PRINT OS slices FDM models with **OrcaSlicer**, run in the background through its command line. OrcaSlicer's window never opens: presets, settings, progress, results and errors all go through PRINT OS.

Where to find it: **Slicing** tab of the **3D Studio**, **Settings › Slicer**, "Slice" buttons in the Library and in the Studio's analysis tab, and the AI assistant.

## In the interface

- **Settings › Slicer**: OrcaSlicer's state, version, path and presets folder, time limit, "Detect again" after an update; PRINT OS presets (create, change, import a file or the presets of the OrcaSlicer installed on the computer, export, delete).
- **3D Studio › Slicing** tab (menu 3D › 3D Studio, `g r`, `#/slicing`, or "Slice" from the Library / the analysis tab). Slicing works on the parts of the Studio scene: a file dropped in the 3D view or opened from the library is shown in 3D and sliced, without switching page. The left panel lists the scene, the right panel holds the slicing steps:
  1. parts of the scene (add from the library or a file), copies, automatic orientation. A new file is added to the library when slicing starts (OrcaSlicer reads library files). OrcaSlicer arranges the parts on the plate itself: their position in the 3D view is not sent;
  2. printer and material (optional), the three presets chosen from suggestions, PRINT OS presets or a search through OrcaSlicer's presets; "Remember these presets" links them to the printer / material;
  3. settings as real fields, **by category** (quality, walls, infill, speeds, accelerations, supports, adhesion, temperatures, cooling, flow and filament, retraction, special modes — about 100 settings). **Essentials** shows the dozen settings changed most often; **All settings** shows every category with a counter of changed values, a "Changed settings" list and "Other OrcaSlicer settings" (any other setting, by name). A search box finds a setting by its label or its OrcaSlicer name. Each field shows the preset's value in grey; a changed field is highlighted and can be reset on its own. Changed values can be saved as a PRINT OS preset;
  4. run: progress, cancel; results: time, filament, cost, layers, time per feature and per layer, warnings; download the G-code / 3MF / settings used, send to a printer (start only after the "machine ready" check) or add to the queue.
- **Layer preview** in the Studio's 3D view once a job is done (**Parts / G-code preview** switch at the top right): the extrusion moves of the plate in 3D, coloured by feature (walls, infill, supports…), a slider to go through the layers, "this layer only", features can be hidden; time of the current layer. Travel moves are not drawn.
- **Recent slicing jobs** at the bottom of the slicing tab: open one (its parts are loaded in the scene) to see its results, change it and slice again, or delete it.

## Layer preview

The engine reads the G-code itself (`slicing/preview.py`), so the preview shows exactly the file that will be printed: `G0/G1` moves, `G2/G3` arcs (split into short chords), absolute / relative positioning and extrusion, `G92`. Layers come from the `;LAYER_CHANGE` / `;Z:` comments (the purge line of the start G-code is counted in the first layer), features from `;TYPE:`. Consecutive straight moves of one feature are merged. Above 1.5 million segments the preview keeps every n-th move of each layer and says it is simplified. The result is cached next to the G-code (`preview_plate_N.bin`) and sent to the interface in binary (positions as float32, feature as one byte).

Checked: on the real OrcaSlicer 2.5.2 output the preview finds the same number of layers as OrcaSlicer's statistics (75 for an 18 mm part at 0.24 mm, 90 at 0.20 mm); about 0.5 s for a 3 MB G-code.

## AI assistant

Seven tools, the same functions as the interface:

| Tool | Confirmation | Use |
|---|---|---|
| `slicing_status` | no | OrcaSlicer's state, PRINT OS presets, presets linked to printers / materials, recent jobs |
| `slicing_find_presets` | no | Suggestions for a printer / material, search through OrcaSlicer's presets |
| `slicing_check` | no | Resolve a configuration **without creating or running anything**: effective settings, warnings, values from the material. Used to analyse settings and to test an optimisation before proposing it |
| `slicing_job` | no | Results and errors of a job (statistics, time per feature, OrcaSlicer's code and message, settings used) |
| `slice_models` | **yes** | Create and run a slicing job (waits up to 2 min for the result) |
| `save_slicer_preset` | **yes** | Save changed values as a PRINT OS preset |
| `add_slice_to_queue` | **yes** | Attach a finished G-code to the queue (launch stays manual) |

A "slicing" skill (`assistant/skills/tranchage.md`) gives the method (check before slicing, right preset type for each setting), how to read the statistics and OrcaSlicer's error codes, and prudent optimisation rules. Sending a file to a printer stays a user action in the interface.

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
- **Suggestions**: machine presets matching the printer's brand / model; process presets of the same vendor for that machine (same printer series when the vendor files its presets by series, e.g. Elegoo "EN4SERIES": a Neptune 4 goes with "@Elegoo N4"; same nozzle size; "Standard" first); filament presets of the material's type, the material's brand first. OrcaSlicer's own compatibility rule is inside its binary preset files, which PRINT OS does not read: the suggestions are a guess (checked with OrcaSlicer 2.5.2 on 60 machine presets taken at random: the first suggested process preset was accepted for 54 and refused for 6; the previous rule: 17 accepted, 34 refused, 9 without suggestion). Empty slots are filled from them when a printer or material is chosen, and the process preset is checked by OrcaSlicer itself first.
- **Find a compatible print preset**: when OrcaSlicer refuses the combination, PRINT OS tries the best suggestions one by one with OrcaSlicer (about 0.5 s each, 8 at most) and keeps the first one it accepts (`POST /api/slicing/orca/compatible-process`).

### Values taken from PRINT OS records (controlled conversion)

PRINT OS is the reference for materials and spools: stock, price, colour, diameter and density are kept in **Materials & stock** and passed to OrcaSlicer at each slice. The filament preset gives the slicing settings (temperatures, speeds, cooling, flow).

| PRINT OS | OrcaSlicer | Note |
|---|---|---|
| Material diameter (mm) | `filament_diameter` | |
| Material density (g/cm³) | `filament_density` | |
| Spool price ÷ spool weight (g) × 1000 | `filament_cost` (per kg) | |
| Material colour | `default_filament_colour` | Colour of the filament in the 3MF project |
| Print temperature (°C) | `nozzle_temperature`, `nozzle_temperature_initial_layer` | Only when "Use the temperatures of the material record" is ticked (default for a material that has them; off for jobs made before 1.7.5) |
| Bed temperature (°C) | `hot_plate_temp`, `textured_plate_temp`, `cool_plate_temp`, `eng_plate_temp`, `textured_cool_plate_temp`, `supertack_plate_temp` and their first layer values | Same option. Every plate type: which plate is on the printer is chosen at print time |
| Printer build volume | — | Compared with the machine preset (`printable_area`, `printable_height`); a difference above 2 mm is reported, nothing is changed |

A value typed in the slicing job wins over all of these. Nothing is ever written into an OrcaSlicer preset, nor into a PRINT OS preset: the values only apply to the job.

**The other way (preset → material), never destructive:**
- **Fill in the record**: when the material record lacks a value that the filament preset knows (type, brand, colour, diameter, density, print / bed temperature), the slicing tab lists them; "Fill in the record" copies **only the empty fields**. A field that already has a value is never replaced (`POST /api/slicing/orca/materials/{id}/fill`).
- **Create the material from this preset**: without a material, the slicing tab offers to create one from the filament preset (stock 0, price per kg as a 1 kg spool), linked to that preset (`POST /api/slicing/orca/materials/from-preset`).
- A material whose type differs from the preset's (e.g. PETG material, PLA preset) gives a warning; nothing is changed.
- The material record (Materials & stock) shows and changes its linked filament preset.

PRINT OS print profiles (machine × material, Materials & stock › Print profiles) are reference notes, mostly for resin: they are not translated into OrcaSlicer settings, and that page says so.

## Slicing jobs

- States: `draft` → `queued` → `running` → `done` / `error` / `cancelled`. A job keeps what was asked, so it can be changed and run again.
- One slice at a time; the next ones wait. Cancel stops the OrcaSlicer process and the processes it started (Linux / macOS: its process group, checked in the tests with a launcher; Windows: `taskkill /T`, **not tested** on Windows). Time limit: 30 min by default (settings). A job left running when PRINT OS was closed is marked as interrupted at the next start.
- Models come from the library, which accepts STL, OBJ and 3MF (OrcaSlicer itself also reads STEP and AMF, but the library does not import them). For a **3MF, only the geometry** is passed (converted to STL): project settings or scripts it may contain are not used.
- **Send to a printer**: the existing transfer job (upload, optional start after confirmation, print record with the filament weight for the stock). Refused for printers that do not accept G-code or file upload (Bambu Lab, resin printers).
- **Add to the queue**: the G-code is attached to a new or existing queue item; its duration is read from the file.

## API

| Route | Use |
|---|---|
| `GET /api/slicing/engines` | Engines, version, compatibility, problems |
| `GET/PUT /api/slicing/settings`, `POST /api/slicing/refresh` | Path, presets folder, time limit; re-detection after an update |
| `GET /api/slicing/orca/catalog?type=&q=&vendor=` | System presets |
| `GET /api/slicing/orca/keys?type=` | Settings of a preset type |
| `GET /api/slicing/orca/settings-catalog` | Settings shown as fields, by category (only those the installed OrcaSlicer knows) |
| `POST /api/slicing/orca/materials/from-preset`, `POST /api/slicing/orca/materials/{id}/fill` | Material created from a filament preset; empty fields of a material filled from it |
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

OrcaSlicer is licensed under the **AGPL-3.0**. PRINT OS (GPL-3.0-or-later) does not include, link or modify it. It starts the separately installed program as its own process, through its documented command line, and exchanges only files with it: STL in; G-code, 3MF and JSON out; preset files in OrcaSlicer's documented user format. This is communication between independent programs:
- no OrcaSlicer code is copied, compiled in or loaded into the PRINT OS process;
- the binary preset caches (`.opc`) are only linked or copied into a private data folder for OrcaSlicer to read, never parsed by PRINT OS.

`orca_keys.json` and `slicing/settings_catalog.py` only list OrcaSlicer's setting names and the values a preset file accepts for them, to send each value to the right preset type. The labels, categories and choice of settings are PRINT OS's own.

**OrcaSlicer is not shipped with PRINT OS** (the installers contain no OrcaSlicer file), so PRINT OS has no AGPL obligation today. If it were ever bundled, the release would have to:
- include OrcaSlicer's license text (AGPL-3.0) and copyright notices;
- offer its complete corresponding source code for that exact version, including any change made to it;
- keep it as a separate program (aggregate), without changing its license.

[← Back to the README](../README.md)
