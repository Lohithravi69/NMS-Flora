#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Online Safe Backup
# Performs a live, non-blocking SQLite backup while the server is running and
# also preserves the portable local mirror (append-only journal + snapshot).
# Nothing is ever deleted from the live ledger.
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

DB_FILE="${NMS_FLORA_DB:-$DIR/nms_flora.db}"
LOCAL_DIR="${NMS_FLORA_LOCAL_DIR:-$DIR/local_data}"
BACKUP_DIR="${NMS_FLORA_BACKUP_DIR:-$DIR/backups}"
mkdir -p "$BACKUP_DIR"

TIMESTAMP="$(date +"%Y%m%d_%H%M%S")"
BACKUP_FILE="$BACKUP_DIR/nms_flora_backup_${TIMESTAMP}.db"

if [ ! -f "$DB_FILE" ]; then
    echo "❌ Database not found: $DB_FILE"
    exit 1
fi

echo "⏳ Starting hot online backup of $DB_FILE..."

# SQLite's online backup API is safe while the server is actively writing.
python3 - "$DB_FILE" "$BACKUP_FILE" <<'PY'
import sqlite3
import sys

src_db, dst_db = sys.argv[1], sys.argv[2]
try:
    src_conn = sqlite3.connect(src_db, timeout=30.0)
    dst_conn = sqlite3.connect(dst_db)
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    print('✅ Online hot backup completed -> ' + dst_db)
except Exception as exc:
    print('❌ Backup failed:', exc)
    sys.exit(1)
PY

gzip -f -q "$BACKUP_FILE"
echo "📦 Database backup saved as: ${BACKUP_FILE}.gz"

# Preserve the portable local mirror alongside the database backup. The journal
# is append-only; copying it keeps an off-site readable history.
if [ -d "$LOCAL_DIR" ]; then
    MIRROR_ARCHIVE="$BACKUP_DIR/local_mirror_${TIMESTAMP}.tar.gz"
    tar -czf "$MIRROR_ARCHIVE" -C "$(dirname "$LOCAL_DIR")" "$(basename "$LOCAL_DIR")"
    chmod 600 "$MIRROR_ARCHIVE" 2>/dev/null || true
    echo "📁 Local mirror archived as: ${MIRROR_ARCHIVE}"
else
    echo "⚠️  Local mirror folder not found: $LOCAL_DIR (journal/snapshot skipped)"
fi

# Backups are intentionally never pruned automatically. Archive/rotate them
# manually only after verifying a working restore.
echo "✅ Backup finished. Existing backups were left untouched."
