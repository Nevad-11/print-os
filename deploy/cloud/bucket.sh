#!/bin/sh
# The bucket of PRINTOS_CLOUD_S3_…, for rclone: `remote` is its address. Read by backup.sh and restore.sh.
# Run by itself, it moves a service from its folder to the bucket: it copies there every file of PRINTOS_CLOUD_DATA_DIR,
# and deletes nothing. Asked again, it only brings what is new (docs/saas/operations.md).
bucket() {
  case "$PRINTOS_CLOUD_S3_URL" in http://?*/?* | https://?*/?*) ;; *) echo "PRINTOS_CLOUD_S3_URL: expected https://host/bucket" >&2; exit 1 ;; esac
  place=${PRINTOS_CLOUD_S3_URL#*://}
  export RCLONE_CONFIG="" RCLONE_S3_NO_CHECK_BUCKET=true RCLONE_CONFIG_PRINTOS_TYPE=s3 RCLONE_CONFIG_PRINTOS_PROVIDER=Other \
    RCLONE_CONFIG_PRINTOS_ENDPOINT="${PRINTOS_CLOUD_S3_URL%%://*}://${place%%/*}" RCLONE_CONFIG_PRINTOS_REGION="${PRINTOS_CLOUD_S3_REGION:-us-east-1}" \
    RCLONE_CONFIG_PRINTOS_ACCESS_KEY_ID="${PRINTOS_CLOUD_S3_KEY_ID:?}" RCLONE_CONFIG_PRINTOS_SECRET_ACCESS_KEY="${PRINTOS_CLOUD_S3_SECRET:?}"
  remote=printos:${place#*/}
}
case "$0" in *bucket.sh)
  set -eu
  : "${PRINTOS_CLOUD_DATA_DIR:?}" "${PRINTOS_CLOUD_S3_URL:?}"
  bucket
  rclone copy "$PRINTOS_CLOUD_DATA_DIR/workspaces" "$remote"
  echo "files copied to the bucket" ;;
esac
