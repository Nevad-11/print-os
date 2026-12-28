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

## PRINT OS Cloud and the Bridge

The web service (`backend/printos_cloud`) and the workshop's agent (`backend/printos/bridge`): [architecture](saas/architecture.md). The service is not part of the installers; the link to it is in the application, off by default.

To look at it with a sample workshop, with Docker and nothing to fill in:
```bash
docker compose -f deploy/cloud/demo.yaml up --build
```
It prints the address and the account to use. The service and its Bridge are the real ones; the four printers, their cameras and two months of history are simulated (`backend/tests/cloud/demo.py`). Everything is gone when it stops. `PRINTOS_DEMO_LANG=en` or `es` fills it in another language. Without Docker, in `backend/`, with the two requirements files and a PostgreSQL where it may create a database of its own: `PRINTOS_CLOUD_TEST_URL=postgresql://… python -m tests.cloud.demo` (`--ai http://127.0.0.1:11434/v1` gives its assistant the models of an Ollama or LM Studio of this computer). The pictures of the welcome page are taken from it by `frontend/scripts/welcome-pictures.cjs`.

For a workshop of your own, with Docker, on this computer only:
```bash
docker compose -f deploy/cloud/setup.yaml run --rm setup
```
Fill in the three passwords, then:
```bash
docker compose -f deploy/cloud/compose.yaml up --build
```
and open `http://127.0.0.1:8790`. In development, e-mails (address check, invitations, automations) are written to the service's log, and `PRINTOS_CLOUD_PRIVATE_WEBHOOKS=true` lets webhooks and AI servers be `http://` and local addresses, as seen from the container. The AI assistant appears once `PRINTOS_CLOUD_SECRET_KEY` is set.

Without Docker: PostgreSQL 16 or later with two roles (see `deploy/cloud/roles.sh`), the `PRINTOS_CLOUD_…` variables of `.env.example`, `pip install -r backend/requirements-cloud.txt`, then in `backend/` `python -m printos_cloud migrate` and `python -m printos_cloud serve`. `npm run dev:cloud` in `frontend/` serves the interface with live reload; `npm run build:cloud` builds what the service serves.

The Bridge is the desktop application: Settings › General › PRINT OS Cloud, with the address of the service and the code given by the browser. `PRINTOS_BRIDGE_CLOUD` fills in the address.

Without the application, in `backend/` with the engine's dependencies, this asks for the same things in the terminal:
```bash
python -m printos.bridge setup
```
or, one by one:
```bash
python -m printos.bridge pair CODE --cloud http://127.0.0.1:8790
```
```bash
python -m printos.bridge run
```
`stop` ends the one that runs in the background, `autostart on` starts it with the computer. The program for a computer without Python (`dist/printos-bridge/`, a folder to copy where it will stay; opened without a command, it asks its questions):
```bash
pyinstaller --noconfirm printos-backend.spec -- bridge
```
`PRINTOS_TEST_BRIDGE=…/printos-bridge` runs `tests/test_bridge_alone.py` and `tests/cloud/test_bridge_process.py` on it.

`python -m printos.bridge allow machine_control` lets the web interface pause, resume and stop, `allow manual_control` lets it move, heat and calibrate a machine and run its macros, `allow remote_prints` lets it send files and start prints, `allow printer_files` lets it list and delete the files kept on the printers, `allow cameras` lets its members watch the cameras, `allow timelapses` lets them start timelapses and keeps the films finished from then on in the workspace, `allow failure_watch` lets them set the failure watch and receive its alerts with their picture, `allow computing` lets them slice with the OrcaSlicer of this computer and simulate with its gmsh and CalculiX, `allow library` lets its administrators copy the models, photos and notes of this computer, `allow assistant` lets its assistant ask the AI models of the server given with `python -m printos.bridge ai http://localhost:11434/v1` (`deny …` withdraws it at once); `printers scan` and `printers add` add a machine from the command line; `--data-dir` before the command chooses another folder.

Without a printer, a simulated Moonraker one, on an address of this computer the Bridge can find:
```bash
python -m tests.cloud.fake_moonraker --host 192.168.1.10 --port 7125
```
With a camera (`python -m tests.fake_webcam --port 8081` in another terminal), add `--webcam http://127.0.0.1:8081/stream`.

Tests of the service, on a real PostgreSQL (each test has its own database, dropped afterwards):
```bash
PRINTOS_CLOUD_TEST_URL=postgresql://postgres@127.0.0.1:5432/postgres python -m pytest -q tests/cloud
```
The browser tests also need `npm run build`, `npm run build:cloud` and Playwright for Node. Without the variable, these tests are skipped.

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
