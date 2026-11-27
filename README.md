# PRINT OS

Desktop command center for a 3D printing workshop (resin and FDM): printers, 3D analysis and viewing, mechanical simulation, materials and stock, history, costs, automations and an AI assistant connected to the workshop data.

All data stays local (SQLite + files). No demo data is created: the application starts empty. Available in **English, French and Spanish** (interface, engine messages, reports and AI assistant replies).

---

## Features

| Module | What works |
|---|---|
| **Command palette & shortcuts** | `Ctrl+K` opens a palette to go anywhere, run actions (send a print, add a part, start a timer, back up, theme, language), command a printer or search everything. `g` + letter jumps to a page, `?` lists the shortcuts, `[` collapses the menu. |
| **Dashboard** | Live state of connected printers, running prints (progress, layer, time left), alerts (including maintenance due), low stock, print queue with launch, running post-processing timers and prints waiting for post-processing, 30-day statistics (success rate, hours, consumption), background jobs. |
| **All printer brands** | One interface for every machine through **drivers**: Elegoo / Chitu (SDCP), Klipper / Moonraker (Elegoo Neptune 4, Creality K1, Sovol, Qidi, Voron…), OctoPrint, **PrusaLink** (Prusa MK4, XL, MINI, Core One), **Bambu Lab** on the local network (X1, P1, A1 — community protocol), **USB / serial Marlin** (Creality Ender, Anycubic Kobra, Prusa MK3…). Automatic discovery (network broadcast, USB ports, optional scan of the local network), firmware / protocol version and features read from each machine, firmware changes logged, warnings for untested versions, and **plugins** to add other manufacturers. See [docs/drivers.md](docs/drivers.md). |
| **Printers** | Resin/FDM printer records, catalog (including the **Elegoo Saturn 4 Ultra 12K**, with sourced specifications), profiles, log (maintenance, incidents, part changes), hours of use. Monitoring over **SDCP v3** (Elegoo/Chitu, UDP network discovery), **OctoPrint**, **Moonraker/Klipper**. Print records are created and closed automatically from the machine state. Pause/resume/stop and camera commands **only when the printer announces them**, with confirmation and audit log. |
| **Sending prints** | From the dashboard or the printer page: upload a sliced file (`.goo`/`.ctb` for SDCP, G-code for OctoPrint/Moonraker) with a progress bar, optional start after a "machine ready" checklist, link to the model, the material and the estimated consumption (deducted from stock at the end of the print). **Files** tab: contents of the printer's internal memory / USB drive, start and delete with confirmation. |
| **Camera & timelapses** | Live view in the app (full screen, snapshot, capture added to the current print) from the printer's camera (SDCP, OctoPrint, Moonraker), a **network camera** (RTSP, MJPEG stream or HTTP snapshot) or a **USB webcam** plugged into the PC. One connection to the camera, shared by every viewer and the recorder, closed automatically when nobody is watching. **Timelapses** by time interval or by layer (SDCP/Moonraker), manual or automatic start/stop with each print, background MP4 H.264 encoding, gallery, built-in player, download, recovery after a crash. **Failure watch**: the image is checked every N layers (or at an interval) during the print — free local check (black image, frozen stream, part that stops changing while the print goes on) and, optionally, the opinion of the configured AI on the photo. When in doubt: notification, photo attached to the print record, Pause and "False alarm" buttons. **Alerts only**: PRINT OS never pauses a printer on its own. FFmpeg is bundled. |
| **Machine control** | Every printer on one page: state, progress, layer, time left, temperatures; filters; pause / resume / stop on several printers at once with one confirmation (each printer answers on its own, audit log). |
| **Print queue** | Parts to print, with N copies, on a given printer or on "the first free resin / FDM printer". Sliced file stored by PRINT OS (optional), slicer estimates (time, material), due date, urgency, editable order, estimated load per machine. **Launching is always manual**, after the "machine ready" checklist: upload then start, restart of the file already on the printer (next copies without a new transfer), or start from the machine's screen (the job is attached to the part automatically as soon as it begins). A success counts one copy; a failure puts the part back in the queue with its cause. When a printer becomes free, the next part is suggested by a notification. Unconnected printers: end of print entered by hand. |
| **Workshop plan** | Spreads the queue over the printers so that you launch **and** collect the parts during your working hours: a long print starts in the evening to end when you are back, short ones fill the day, and nothing stays overnight on a resin printer when it can be avoided. Takes into account absences, preparation time, the acceptable wait per technology, due dates and urgent parts, running prints and, optionally, off-peak electricity hours. Durations: slicer estimate, read automatically from a G-code file (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D) or taken from earlier prints of the same model; corrected per machine from the real durations (after 3 prints). Calendar over 24 h / 48 h / 7 days, "your interventions" list, figures compared with the plain queue order, reminder when it is time to launch, order applied to the queue in one click. **Never starts anything on its own.** |
| **Maintenance** | Maintenance tasks per machine (vat film, LCD screen, vat, Z axis, nozzle, belts, rails…) tracked on a counter measured by PRINT OS: print hours, number of prints, **printed layers** (read automatically from SDCP/Moonraker printers) or days. **Intervals entered by the user**: PRINT OS suggests what to track, never a lifetime. "Soon" alert (adjustable threshold) then "due", one notification per level, event for automations. "Done" resets the counter, records the usage, cost and notes, writes to the machine log and can take the spare part out of stock. |
| **Post-processing** | Chained wash, dry and cure timers (the first step starts at once, the next ones when the part has been moved), pause, resume, ±1 min, early finish. Notification and sound at the end of each step, kept across restarts (a timer that ended while the app was closed is reported as such). List of successful resin prints without post-processing. **Presets** created by the user, optionally tied to a resin (offered first for that resin): no default durations. |
| **3D Studio** | STL / OBJ / 3MF viewer (Three.js): rotate, zoom, several models, point-to-point measurements, dimensions, wireframe, machine build volume with fit test. **Geometry analysis** (Python engine, in the background): open edges, non-manifold edges, inconsistent or inverted normals, degenerate faces, self-intersections, thin walls, shells, volume, area. Defects overlaid in color in the view, HTML report. **Mesh repair**: welding, degenerate and duplicate faces, non-manifold edges, holes (including several holes touching each other), loose debris, orientation (hollowing cavities kept), boolean union of overlapping shells. The repaired model is saved as a new model (the original is kept), analysed again and compared before / after (defects, volume); STL download. |
| **Slicing** | FDM slicing with **OrcaSlicer** (2.5 or later, installed separately) run in the background, its window never opens, in a **tab of the 3D Studio**: the parts of the 3D scene (dropped files or library models), printer / material / presets (OrcaSlicer system presets or PRINT OS presets, suggestions, links per printer and material), common and advanced settings, progress and cancel, results (time, filament, cost, per feature and per layer), 3D **layer preview** of the G-code (by feature, layer slider), G-code / 3MF download, send to a printer or add to the queue. PRINT OS presets import / export in OrcaSlicer's format. The AI assistant can check settings, slice after confirmation and explain the results. See [docs/slicing.md](docs/slicing.md). |
| **Simulation** | Linear static finite-element analysis: **gmsh** volume meshing, **CalculiX** solver (C3D10), fixed face / loaded face, uniform traction, von Mises stress and displacement maps, safety factor, report. Validated against beam theory (error < 5 %). The assistant interprets the results. |
| **Materials & stock** | Resins and filaments (brand, color, price, capacity, density, mechanical/thermal properties), tracked stock movements, alert thresholds, consumables (IPA, gloves, FEP, nozzles…), print profiles per machine × material. |
| **Prints** | Full history (machine, model, material, profile, parameters, duration, consumption, result, failure cause, photos). Stock deducted exactly once at the end of the print. Cost computed and stored for each print. |
| **Library** | Multiple import, de-duplicated storage (SHA-256), automatic thumbnails, categories, tags, source, license, description, pagination and search. |
| **Costs** | Material (volume or quantity, supports), electricity (measured power × time + post-processing), machine depreciation, consumables, labour, provision for failures, margin. Missing data is reported and left out — never replaced by an invented value. |
| **Automations** | Scenarios triggered by an event (print finished/failed, low stock, printer offline/in error, backup, analysis) or a schedule (interval, daily, chosen days), with conditions. Actions: notification, backup, report (stock, activity), stock check, webhook. Run history, manual test. |
| **AI assistant** | Multimodal (text, photos, PDF*, text/G-code files, 3D files analysed by a tool). 41 tools connected to the modules (search, machine state, inventory, history, queue, workshop plan, maintenance, post-processing, 3D analysis, slicing, costs, simulation, print photos…). **Every action that changes the workshop or drives a machine waits for explicit confirmation** (approval card, audit log). Persistent, editable technical memory. 8 specialised skills picked automatically (resin, FDM, slicing, materials, geometry, vision, diagnosis, finance), extensible with Markdown files. Providers: **Anthropic Claude** (default `claude-opus-5-5`), **OpenAI**, **local OpenAI-compatible servers** (Ollama, LM Studio, vLLM…). |
| **Global search** | Full text (SQLite FTS5, accent-insensitive, prefixes) over printers, materials, consumables, profiles, prints, queue, models, conversations and memory. `Ctrl+K`. |
| **Notifications** | Persistent notification center, live toasts (SSE), Windows system notifications. |
| **Settings** | Language (English, French, Spanish), general, AI (providers, models, keys, connection test), costs, backups (create, integrity check, import, restore, rotation), simulation (CalculiX path), security (secret storage, audit log). |

\* PDF: Anthropic provider only.

---

## Download

The Windows installers (`.msi` and `.exe`) are published on the [Releases](../../releases) page. What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

## Documentation

| Document | Contents |
|---|---|
| [Configuration](docs/configuration.md) | Saturn 4 Ultra, AI assistant, camera, workshop plan, print queue, simulation |
| [Development and installer](docs/development.md) | Run in development, tests, build the Windows installer |
| [Architecture](docs/architecture.md) | Python engine, user interface, database, folder layout |
| [Security](docs/security.md) | Token, API keys, network, audit log |
| [What has been verified](docs/verification.md) | Automated tests and walkthroughs actually performed |
| [Limitations](docs/limitations.md) | What is not supported or not verified on a real machine |
| [Printer drivers](docs/drivers.md) | Supported protocols, discovery, common status format, writing a plugin for another brand |
| [Slicing (OrcaSlicer)](docs/slicing.md) | OrcaSlicer in the background: detection, presets, slicing jobs, what was checked, license |
| [Mechanical simulation](docs/simulation.md) | gmsh + CalculiX: accuracy levels, what makes it faster, benchmarks, reliability |
| [Releasing a version](docs/releasing.md) | Version number, changelog, installers attached automatically |

## License

PRINT OS is free software under the **GNU GPL v3 or later** (see [LICENSE](LICENSE)): you may use, study, modify and redistribute it, provided you also redistribute the source code under the same license. Provided **without any warranty**.

The installer contains third-party components under their own licenses, including Gmsh and FFmpeg (GPL): see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
