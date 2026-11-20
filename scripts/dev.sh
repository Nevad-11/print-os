#!/usr/bin/env bash
# Dev mode in a browser: engine on :8765 + Vite on :5173.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
export PRINTOS_TOKEN="${PRINTOS_TOKEN:-dev}"
(cd "$root/backend" && ../.venv/bin/python -m printos.main --port 8765 --token "$PRINTOS_TOKEN" --data-dir "$root/data") &
trap 'kill %1' EXIT
cd "$root/frontend" && VITE_PRINTOS_TOKEN="$PRINTOS_TOKEN" npm run dev
