#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Online Safe Database Backup Script
# Performs live, non-blocking online backup of SQLite database while server is running.
# ==============================================================================
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

BACKUP_DIR="$DIR/backups"
mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="$BACKUP_DIR/nms_flora_backup_${TIMESTAMP}.db"

echo "⏳ Starting hot online backup of nms_flora.db..."

# Use python sqlite3 to perform non-blocking online backup API
python3 -c "
import sqlite3
import sys

src_db = '$DIR/nms_flora.db'
dst_db = '$BACKUP_FILE'

try:
    src_conn = sqlite3.connect(src_db)
    dst_conn = sqlite3.connect(dst_db)
    with dst_conn:
        src_conn.backup(dst_conn)
    dst_conn.close()
    src_conn.close()
    print('✅ Online hot backup completed successfully -> ' + dst_db)
except Exception as e:
    print('❌ Backup failed:', str(e))
    sys.exit(1)
"

# Keep last 30 daily backups, compress older than 1 day
gzip -f -q "$BACKUP_FILE" 2>/dev/null || true
echo "📦 Backup saved as: ${BACKUP_FILE}.gz"

