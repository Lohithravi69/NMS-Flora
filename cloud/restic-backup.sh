#!/bin/sh
set -eu

if [ -z "${RESTIC_REPOSITORY:-}" ] || [ -z "${RESTIC_PASSWORD:-}" ]; then
  echo "[restic] ERROR: RESTIC_REPOSITORY and RESTIC_PASSWORD must be set." >&2
  exit 1
fi

echo "[restic] Initializing or verifying repository ${RESTIC_REPOSITORY}..."
restic snapshots >/dev/null 2>&1 || restic init

TARGET_HOUR="${RESTIC_BACKUP_HOUR_IST:-2}"
KEEP_DAILY="${RESTIC_RETENTION_DAILY:-14}"
KEEP_MONTHLY="${RESTIC_RETENTION_MONTHLY:-12}"

run_backup() {
  echo "[restic] $(date -Iseconds) Starting backup of /data..."
  restic backup /data --tag nms-flora --exclude "*.tmp"
  restic forget --keep-daily "$KEEP_DAILY" --keep-monthly "$KEEP_MONTHLY" --prune
  restic check --read-data-subset=5%
  echo "[restic] $(date -Iseconds) Backup and verification succeeded."
}

# Run an initial backup right after app becomes healthy, then nightly at 02:xx IST
run_backup
LAST_DAY="$(date +%Y-%m-%d)"

while true; do
  sleep 300
  TODAY="$(date +%Y-%m-%d)"
  HOUR="$(date +%H | sed 's/^0*//')"
  HOUR="${HOUR:-0}"
  if [ "$TODAY" != "$LAST_DAY" ] && [ "$HOUR" -ge "$TARGET_HOUR" ]; then
    run_backup
    LAST_DAY="$TODAY"
  fi
done
