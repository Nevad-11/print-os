# Development and installer

## Running in development

Requirements: Python 3.12+, Node.js 20+, (stable Rust for the desktop application).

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

## Windows installer

On Windows (PowerShell):
```powershell
./scripts/build-windows.ps1
```
Produces `src-tauri/target/release/bundle/msi/*.msi` and `nsis/*.exe`. The `.github/workflows/windows.yml` workflow does the same in CI (tests, PyInstaller engine, typecheck, bundle).

[← Back to the README](../README.md)
