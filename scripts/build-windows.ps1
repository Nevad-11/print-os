# Builds the PRINT OS Windows installer (MSI + NSIS).
# Prerequisites: Python 3.12, Node.js 20+, Rust (stable, MSVC), Go (phone access from anywhere; optional),
# WebView2 (preinstalled on Windows 10/11).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\pyinstaller --noconfirm printos-backend.spec
New-Item -ItemType Directory -Force "$root\src-tauri\binaries" | Out-Null
if (Test-Path "$root\src-tauri\binaries\printos-backend") { Remove-Item -Recurse -Force "$root\src-tauri\binaries\printos-backend" }
Copy-Item -Recurse "dist\printos-backend" "$root\src-tauri\binaries\printos-backend"
# Tailscale helper next to the engine (without Go, the app is built without "from anywhere" access)
if (Get-Command go -ErrorAction SilentlyContinue) {
  Set-Location "$root\tailnet"
  go build -trimpath -tags ts_omit_logtail -ldflags "-s -w" -o "$root\src-tauri\binaries\printos-backend\printos-tailnet.exe" .
} else { Write-Warning "Go not found: built without the Tailscale helper" }
Set-Location "$root\frontend"; npm ci
Set-Location $root; npm ci; npm run tauri build
Write-Host "Installers: src-tauri\target\release\bundle\"
