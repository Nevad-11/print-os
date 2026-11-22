# Changelog

The Windows installers of each version are attached to the [Releases](../../releases) page.
Numbering: `major.minor.patch` — a new feature raises the minor number, a fix alone the patch number.

## 1.3.0 — 2026-11-22

### New
- **Workshop plan**: when to launch each print of the queue and on which machine, so that parts are launched and collected during your working hours (long prints in the evening, no resin part left overnight when it can be avoided). Absences, preparation time, acceptable wait, due dates, urgent parts, optional off-peak hours. Calendar, list of interventions, comparison with the plain queue order, reminders, order applied to the queue. Never starts anything on its own.
- Print time read automatically from a G-code file attached to the queue (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D); durations corrected per machine from the real prints.
- "Workshop plan" tool for the AI assistant.

### Other
- Documentation moved to `docs/`, changelog, automatic publishing of the installers.
- Print-sending test made reliable (it sometimes failed by reading the stock too early).

## 1.2.0 — 2026-11-22

### New
- **Camera failure watch**: the image is checked every N layers (black image, frozen stream, part that stops changing), with an optional AI opinion. Alert, photo attached to the print, Pause and "False alarm" buttons. Never pauses on its own; not validated on real failures.

### Fixes
- Moonraker (Neptune 4…): a finished print is no longer recorded as cancelled when the machine goes straight back to idle; the outcome is read from Moonraker's job history.
- Simulation: elapsed time shown, Cancel button (CalculiX stopped), time limit; on Windows a missing CalculiX DLL no longer blocks the solve silently.
- Simulation: round parts no longer make CalculiX fail; clear message pointing to "Repair" for an open or self-intersecting surface.

## 1.1.0 — 2026-11-21

### New
- **Mesh repair**: welding, degenerate and duplicate faces, non-manifold edges, holes, debris, orientation (cavities kept), union of overlapping shells. The repaired model is a new model; the original is kept.

## 1.0.0 — 2026-11-21

First published version (pre-release).
- SDCP (Elegoo Saturn 4 Ultra 12K), OctoPrint and Moonraker printers: live monitoring, commands, file upload.
- Live camera and timelapses; Saturn 4 Ultra camera confirmed on a real machine.
- Print queue, maintenance tracking, post-processing timers.
- 3D Studio (analysis, measurements), mechanical simulation (gmsh + CalculiX), materials and stock, history, costs, automations, backups, AI assistant.
