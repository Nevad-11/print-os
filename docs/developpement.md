# Développement et installeur

## Démarrage (développement)

Prérequis : Python 3.12+, Node.js 20+, (Rust stable pour l'application de bureau).

```bash
python -m venv .venv
```
```bash
.venv/bin/pip install -r backend/requirements-dev.txt
```
```bash
npm install && npm --prefix frontend install
```

Mode navigateur (moteur sur :8765 + Vite sur :5173) :
```bash
bash scripts/dev.sh
```
puis ouvrir `http://localhost:5173`.

Application de bureau en développement (moteur lancé à la main) :
```bash
PRINTOS_DEV_BACKEND=1 PRINTOS_TOKEN=dev npm run tauri dev
```

Tests du moteur :
```bash
npm test
```

## Installeur Windows

Sous Windows (PowerShell) :
```powershell
./scripts/build-windows.ps1
```
Produit `src-tauri/target/release/bundle/msi/*.msi` et `nsis/*.exe`. Le workflow `.github/workflows/windows.yml` fait la même chose en CI (tests, moteur PyInstaller, typecheck, bundle).

[← Retour au README](../README.md)
