#!/usr/bin/env bash
# Builds the PRINT OS app on macOS (.app + .dmg) or Linux (AppImage + .deb).
# Prerequisites: Python 3.12, Node.js 20+, Rust (stable), Go (phone access from anywhere; optional).
#   macOS: Xcode command line tools (xcode-select --install).
#   Linux (Debian / Ubuntu): sudo apt install libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf libfuse2 libglu1-mesa libxcursor1 libxft2 libxinerama1
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/pyinstaller --noconfirm printos-backend.spec
rm -rf "$root/src-tauri/binaries/printos-backend"
mkdir -p "$root/src-tauri/binaries"
cp -R dist/printos-backend "$root/src-tauri/binaries/printos-backend"
if command -v go >/dev/null; then   # Tailscale helper next to the engine
  (cd "$root/tailnet" && go build -trimpath -tags ts_omit_logtail -ldflags "-s -w" -o "$root/src-tauri/binaries/printos-backend/printos-tailnet" .)
else echo "Go not found: built without the Tailscale helper"; fi
cd "$root/frontend" && npm ci
cd "$root" && npm ci
if [ "$(uname)" = "Darwin" ]; then bundles=app,dmg; else bundles=appimage,deb; fi
npm run tauri build -- --bundles "$bundles"
echo "Installers: src-tauri/target/release/bundle/"
