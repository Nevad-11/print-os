# Development and installer

## Running in development

Requirements: Python 3.12+, Node.js 20+, (stable Rust for the desktop application; Go for the Tailscale helper, optional).

```bash
python -m venv .venv
```
```bash
.venv/bin/pip install -r backend/requirements-dev.txt
```
```bash
npm install && npm --prefix frontend install
```

Browser mode (engine on :8765 + Vite on :5173):
```bash
bash scripts/dev.sh
```
then open `http://localhost:5173`.

Desktop application in development (engine started by hand):
```bash
PRINTOS_DEV_BACKEND=1 PRINTOS_TOKEN=dev npm run tauri dev
```

Engine tests:
```bash
npm test
```

## Translations

The French text written in the code is the translation key.
- Interface: `tr("Enregistrer")`, `tr("{0} impressions", { 0: n })` from `frontend/src/lib/i18n.ts`; dictionaries in `frontend/src/i18n/en.json` and `es.json`. `npm run typecheck` (frontend) fails if a text has no English or Spanish translation, or if placeholders differ.
- Engine: `tr("Imprimante introuvable")`, `tr("Fin vers {0}", when)` from `printos/core/i18n.py` (module-level constants use `N_()` and are translated where they are shown); dictionaries in `backend/printos/i18n/`. The test `tests/test_i18n.py` checks the same rules. Texts meant only for the AI model stay in French; the model is told to answer in the user's language.
- To add a language: add it to `LANGS` in both `i18n` modules, create the two JSON files and fill every key.

## Installers

### Windows

On Windows (PowerShell):
```powershell
./scripts/build-windows.ps1
```
Produces `src-tauri/target/release/bundle/msi/*.msi` and `nsis/*.exe`. The `.github/workflows/windows.yml` workflow does the same in CI (tests, PyInstaller engine, typecheck, bundle).

### macOS and Linux

```bash
./scripts/build-unix.sh
```
macOS: `.app` and `.dmg` in `src-tauri/target/release/bundle/` (for the Mac's own processor). Linux: `.AppImage` and `.deb` (needs `libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf libfuse2`). The Release workflow builds all of them (see [releasing](releasing.md)).

The engine is built by PyInstaller as a folder (`backend/dist/printos-backend/`), copied to `src-tauri/binaries/printos-backend/` and installed as an app resource (`engine/` next to the app); the shell starts `engine/printos-backend` (`.exe` on Windows; inside `PRINT OS.app/Contents/Resources/` on macOS). A folder rather than a single file: a single file unpacks its whole content (~400 MB with FFmpeg and gmsh) to a temporary folder on every start.

The **Tailscale helper** (`tailnet/`, Go, phone access from anywhere) is built into the same folder (`printos-tailnet.exe` next to `printos-backend.exe`), where the engine looks for it; build it with `go build -trimpath -tags ts_omit_logtail -ldflags "-s -w" -o printos-tailnet .` in `tailnet/` (Go version from `tailnet/go.mod`; downloaded automatically by `go` when needed). The `ts_omit_logtail` tag keeps it from uploading logs to Tailscale. Without it, the option shows as not included. `go test -tags ts_omit_logtail ./...` tests the forwarding; the engine tests use a stand-in (`backend/tests/fake_tailnet.py`).

[← Back to the README](../README.md)
