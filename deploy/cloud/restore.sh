#!/bin/sh
# Restores a backup made by backup.sh into an EMPTY database and an EMPTY folder: it never replaces anything.
#   restore.sh [snapshot]      (the latest by default; `restic snapshots --tag printos` lists them)
# Same settings as backup.sh, PRINTOS_CLOUD_OWNER_DATABASE_URL and PRINTOS_CLOUD_DATA_DIR being the new ones.
# The two roles (owner and service) must exist, with the same names: roles.sh creates them.
set -eu
umask 077
: "${PRINTOS_CLOUD_OWNER_DATABASE_URL:?}" "${PRINTOS_CLOUD_DATA_DIR:?}" "${RESTIC_REPOSITORY:?}"
if [ -n "$(ls -A "$PRINTOS_CLOUD_DATA_DIR" 2>/dev/null)" ]; then echo "$PRINTOS_CLOUD_DATA_DIR is not empty: nothing done" >&2; exit 1; fi
tables=$(psql -XAt -c "SELECT count(*) FROM pg_tables WHERE schemaname IN ('cloud','workshop')" "$PRINTOS_CLOUD_OWNER_DATABASE_URL")
if [ "$tables" != 0 ]; then echo "this database already holds PRINT OS Cloud: nothing done" >&2; exit 1; fi
mkdir -p "$PRINTOS_CLOUD_DATA_DIR"
cd "$PRINTOS_CLOUD_DATA_DIR"
restic restore --quiet "${1:-latest}" --tag printos --target .
pg_restore --exit-on-error --single-transaction --dbname="$PRINTOS_CLOUD_OWNER_DATABASE_URL" backup/printos.dump
rm -rf backup
# a new folder belongs to whoever runs this; the files came back with their owner, the user of the service
[ "$(id -u)" != 0 ] || chown --reference=workspaces .
echo "restored. Now: python -m printos_cloud verify --contents, then migrate, then serve"
