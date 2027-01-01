#!/bin/sh
# Looks at this server as its visitors do (backend/printos_cloud/check.py), then at its backups.    ./check.sh [--mail ADDRESS]
cd "$(dirname "$(readlink -f "$0")")" || exit 2
site=$(sed -n 's/^SITE_DOMAIN=//p' .env)
docker compose run --rm --no-deps -T migrate python -m printos_cloud check ${site:+--address "https://$site"} "$@"
status=$?
printf '\nSauvegardes hors du serveur :\n'
if grep -q '^RESTIC_REPOSITORY=[^/]' .env; then
  docker compose run --rm --no-deps -T backup restic snapshots --tag printos --latest 3 --compact || { echo "[PROBLÈME] l'emplacement des sauvegardes ne répond pas"; status=1; }
else
  echo "[PROBLÈME] aucune : RESTIC_REPOSITORY est vide ou reste sur ce serveur"; status=1
fi
exit $status
