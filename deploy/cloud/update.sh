#!/bin/bash
# Brings this server to the last version: backup, new version, check. The service is away for a few seconds.    sudo ./update.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
before=$(git rev-parse HEAD)
git fetch -q origin main
if [ "$(git rev-parse FETCH_HEAD)" = "$before" ] && [ "${1:-}" != --again ]; then echo "Déjà à jour."; exit 0; fi
git --no-pager log --oneline --no-decorate "$before..FETCH_HEAD" | head -30
if grep -q '^RESTIC_REPOSITORY=[^/]' .env; then
  echo "== Sauvegarde"
  docker compose run --rm backup
else
  echo "Arrêt : aucune sauvegarde hors de ce serveur (RESTIC_REPOSITORY dans .env)." >&2; exit 1
fi
echo "== Nouvelle version"
git merge -q --ff-only FETCH_HEAD
if ! docker compose build -q; then git reset -q --keep "$before"; echo "Arrêt : la nouvelle version ne se fabrique pas. Rien n'a changé." >&2; exit 1; fi
docker compose up -d
docker image prune -f >/dev/null
echo "== Contrôle"
sleep 10
./check.sh || echo "Pour revenir à la version d'avant : git checkout $before, puis voir « Updating » dans docs/saas/operations.md"
