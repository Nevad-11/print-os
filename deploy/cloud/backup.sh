#!/bin/sh
# Backup of PRINT OS Cloud: the database and the files, encrypted, in a restic repository (another disk, another place).
# Run it every day; docs/saas/operations.md says how, and how to restore.
#
#   PRINTOS_CLOUD_OWNER_DATABASE_URL   role that owns the tables
#   PRINTOS_CLOUD_DATA_DIR             folder of the files
#   PRINTOS_CLOUD_S3_…                 when they are in a bucket: a copy of it is kept in that folder, so that only what is new comes
#   RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE   where to, and the file that holds the password: without it nothing can be read
#   KEEP                               default: --keep-daily 7 --keep-weekly 5 --keep-monthly 6
#
# Needs restic, rclone for a bucket, and pg_dump at least as recent as the server. PRINTOS_CLOUD_SECRET_KEY is not in the backup: keep it elsewhere.
set -eu
umask 077
: "${PRINTOS_CLOUD_OWNER_DATABASE_URL:?}" "${PRINTOS_CLOUD_DATA_DIR:?}" "${RESTIC_REPOSITORY:?}"
here=$(cd "$(dirname "$0")" && pwd) remote=
cd "$PRINTOS_CLOUD_DATA_DIR"
if [ -n "${PRINTOS_CLOUD_S3_URL:-}" ]; then
  . "$here/bucket.sh"
  bucket
  mkdir -p bucket-copy
  cd bucket-copy
fi
folder=$PWD
# nothing stored yet: the folder is made here, and must stay the service's when this runs as another user
[ -d workspaces ] || { mkdir workspaces && chown --reference=. workspaces; }
# one at a time; a folder left by a run that was cut is taken over after a day
find . -maxdepth 1 -name backup -mmin +1440 -exec rm -rf {} +
mkdir backup || { echo "another backup is running (or was cut: remove $folder/backup)" >&2; exit 1; }
trap 'rm -rf "$folder/backup"' EXIT

# The files, which take long; then the database; then both together with the files that came meanwhile. So every file that the
# database knows is there, without stopping the service. The dump is complete before anything is made of it.
[ -z "$remote" ] || rclone sync --use-server-modtime "$remote" workspaces
restic backup --quiet --tag printos-first workspaces
pg_dump --format=custom --compress=0 --file=backup/printos.dump "$PRINTOS_CLOUD_OWNER_DATABASE_URL"
[ -z "$remote" ] || rclone copy --use-server-modtime "$remote" workspaces
restic backup --quiet --tag printos workspaces backup/printos.dump

# shellcheck disable=SC2086
restic forget --quiet --tag printos --group-by tags ${KEEP:---keep-daily 7 --keep-weekly 5 --keep-monthly 6}
restic forget --quiet --tag printos-first --group-by tags --keep-last 1 --prune
restic check --quiet
echo "backup done"
