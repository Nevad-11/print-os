#!/bin/sh
# A backup each night at 3 (UTC), or at the hour of NIGHTLY_HOUR. The repository is made the first time.
set -u
umask 022
hour=${NIGHTLY_HOUR:-3}
trap 'exit 0' TERM INT
if [ -z "${RESTIC_PASSWORD:-}" ]; then echo "no backup: RESTIC_PASSWORD is empty in .env" >&2; fi
case "$RESTIC_REPOSITORY" in /*) echo "the backups stay on this server: set RESTIC_REPOSITORY to another place in .env" >&2;; esac
while :; do
  now=$(date -u +%s)
  next=$(( now - now % 86400 + hour * 3600 ))
  [ "$next" -gt "$now" ] || next=$(( next + 86400 ))
  sleep $(( next - now )) & wait $!
  restic cat config >/dev/null 2>&1 || restic init --quiet
  if backup.sh; then date -u +%FT%TZ > "$PRINTOS_CLOUD_DATA_DIR/last-backup"; else echo "BACKUP FAILED on $(date -u +%F)" >&2; fi
done
