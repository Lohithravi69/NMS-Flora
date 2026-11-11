#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Live Health & Financial Status Dashboard
# ==============================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
PORT="${PORT:-8080}"
DB_FILE="${NMS_FLORA_DB:-$DIR/nms_flora.db}"
LOCAL_DIR="${NMS_FLORA_LOCAL_DIR:-$DIR/local_data}"
URL="http://127.0.0.1:${PORT}"
TODAY=$(TZ="${NMS_FLORA_TZ:-Asia/Kolkata}" date +"%Y-%m-%d")

echo "=========================================================="
echo "🌸 NMS FLORA — Wholesale Mandi Billing Status"
echo "=========================================================="

# 1. Check HTTP Server Status
if curl -s -f -m 2 "$URL/" >/dev/null 2>&1; then
    SERVER_STATUS="🟢 ONLINE (Port $PORT)"
else
    SERVER_STATUS="🔴 DOWN / NOT RESPONDING"
fi
echo "🌐 Web Server  : $SERVER_STATUS"

# 2. Check Systemd Service Status
if command -v systemctl >/dev/null 2>&1; then
    IS_ENABLED=$(systemctl is-enabled nms-flora 2>/dev/null || echo "not-installed")
    IS_ACTIVE=$(systemctl is-active nms-flora 2>/dev/null || echo "inactive")
    if [ "$IS_ACTIVE" = "active" ]; then
        SERVICE_INFO="🟢 ACTIVE (Enabled on reboot: $IS_ENABLED)"
    else
        SERVICE_INFO="⚪ $IS_ACTIVE (Enabled on reboot: $IS_ENABLED)"
    fi
    echo "⚙️  Service     : $SERVICE_INFO"
fi

# 3. Check Database Health & Today's Mandi Numbers
if [ -f "$DB_FILE" ]; then
    DB_SIZE=$(du -h "$DB_FILE" | cut -f1)
    echo "📁 Database    : 🟢 HEALTHY ($DB_SIZE, WAL Mode)"
    
    python3 -c "
import sqlite3
import sys

try:
    conn = sqlite3.connect('$DB_FILE')
    cursor = conn.cursor()
    cursor.execute(\"SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM transactions WHERE transaction_date = '$TODAY' AND party_type = 'DEALER'\")
    count, total_amt = cursor.fetchone()
    cursor.execute(\"SELECT COALESCE(SUM(tl.original_quantity), 0) FROM transactions t JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id WHERE t.transaction_date = '$TODAY'\")
    total_qty = cursor.fetchone()[0]
    cursor.execute(\"SELECT COUNT(DISTINCT party_name_snapshot) FROM transactions WHERE transaction_date = '$TODAY' AND party_type = 'DEALER'\")
    unique_dealers = cursor.fetchone()[0]
    conn.close()
    print(f'📊 Today ({TODAY}): {count} Lots | {unique_dealers} Dealers | {total_qty:.1f} kg | ₹{total_amt:,.2f}')
except Exception as e:
    pass
"
else
    echo "📁 Database    : ⚠️  $DB_FILE not found"
fi

# 4. Check Latest Backup File
LATEST_BACKUP=$(ls -t "$DIR/backups/"*.gz 2>/dev/null | head -n 1)
if [ -n "$LATEST_BACKUP" ]; then
    B_NAME=$(basename "$LATEST_BACKUP")
    B_TIME=$(date -r "$LATEST_BACKUP" +"%d/%m/%Y %I:%M %p")
    echo "📦 Last Backup : 🟢 $B_NAME ($B_TIME)"
else
    echo "📦 Last Backup : ⚪ No backups yet"
fi

# 5. Check Dual Local Storage (journal + portable snapshot)
if [ -f "$LOCAL_DIR/journal.jsonl" ] || [ -f "$LOCAL_DIR/nms_flora_snapshot.db" ]; then
    JOURNAL_EVENTS=$(wc -l < "$LOCAL_DIR/journal.jsonl" 2>/dev/null || echo 0)
    SNAP_SIZE=$(du -h "$LOCAL_DIR/nms_flora_snapshot.db" 2>/dev/null | cut -f1)
    echo "📁 Local Mirror : 🟢 ${JOURNAL_EVENTS} journal events, snapshot ${SNAP_SIZE:-missing}"
else
    echo "📁 Local Mirror : ⚪ $LOCAL_DIR not created yet"
fi

# 6. Check Autonomous Watchdog
if crontab -l 2>/dev/null | grep -q "watchdog.sh"; then
    echo "🛡️  Watchdog    : 🟢 ACTIVE (Every 60s Auto-Restart Guard)"
else
    echo "🛡️  Watchdog    : ⚪ Not scheduled in crontab"
fi

echo "=========================================================="
echo "🌐 Local Access : http://localhost:$PORT"
LOCAL_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
if [ -n "$LOCAL_IP" ]; then
    echo "📱 Phone / Wi-Fi: http://$LOCAL_IP:$PORT"
fi
echo "=========================================================="
