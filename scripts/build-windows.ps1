# Builds the PRINT OS Windows installer (MSI + NSIS).
# Prerequisites: Python 3.12, Node.js 20+, Rust (stable, MSVC), WebView2 (preinstalled on Windows 10/11).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\pyinstaller --noconfirm printos-backend.spec
$triple = (rustc -vV | Select-String "host:").ToString().Split(" ")[1]
New-Item -ItemType Directory -Force "$root\src-tauri\binaries" | Out-Null
Copy-Item "dist\printos-backend.exe" "$root\src-tauri\binaries\printos-backend-$triple.exe" -Force
Set-Location "$root\frontend"; npm ci
Set-Location $root; npm ci; npm run tauri build
Write-Host "Installeurs : src-tauri\target\release\bundle\"
