#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Self-Healing Watchdog (Zero-Downtime Daemon)
# Pings the local billing server every minute. If down, revives it instantly.
# ==============================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
PORT="${PORT:-8080}"
URL="http://127.0.0.1:${PORT}/"
LOG_DIR="$DIR/backups"
LOG_FILE="$LOG_DIR/watchdog.log"
mkdir -p "$LOG_DIR"

# Test server health with a 3-second timeout
if curl -s -f -m 3 "$URL" >/dev/null 2>&1; then
    # Server is healthy and responding
    exit 0
fi

# If we reached here, the server is NOT responding!
TIMESTAMP=$(date +"%Y-%m-%d %H:%M:%S")
echo "[$TIMESTAMP] ⚠️ NMS Flora port $PORT is down! Triggering self-healing recovery..." >> "$LOG_FILE"

# 1. Try systemd service restart first
if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active nms-flora >/dev/null 2>&1 || systemctl is-failed nms-flora >/dev/null 2>&1; then
        echo "[$TIMESTAMP] 🔄 Restarting via systemctl..." >> "$LOG_FILE"
        systemctl restart nms-flora 2>/dev/null || sudo -n systemctl restart nms-flora 2>/dev/null || true
        sleep 2
        if curl -s -f -m 3 "$URL" >/dev/null 2>&1; then
            echo "[$TIMESTAMP] ✅ Recovered successfully via systemd!" >> "$LOG_FILE"
            exit 0
        fi
    fi
fi

# 2. Fallback: Direct background process restart if systemd is not running
if ! pgrep -f "src/web/app.py" >/dev/null 2>&1; then
    echo "[$TIMESTAMP] 🔄 Spawning fallback background process..." >> "$LOG_FILE"
    cd "$DIR"
    nohup /usr/bin/python3 src/web/app.py >> "$LOG_DIR/server_runtime.log" 2>&1 &
    sleep 2
    if curl -s -f -m 3 "$URL" >/dev/null 2>&1; then
        echo "[$TIMESTAMP] ✅ Recovered successfully via background fallback!" >> "$LOG_FILE"
        exit 0
    fi
fi

echo "[$TIMESTAMP] ❌ Recovery attempted." >> "$LOG_FILE"

