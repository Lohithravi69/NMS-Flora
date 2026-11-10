#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Systemd Production Service Installer
# Automatically installs and enables the background self-healing service.
# ==============================================================================
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
SERVICE_SRC="$DIR/nms-flora.service"
SERVICE_DST="/etc/systemd/system/nms-flora.service"

echo "=========================================================="
echo "🌸 NMS Flora - Installing Systemd Production Service"
echo "=========================================================="
echo "📁 Source : $SERVICE_SRC"
echo "📁 Target : $SERVICE_DST"

if [ ! -f "$SERVICE_SRC" ]; then
    echo "❌ Error: Could not find $SERVICE_SRC"
    exit 1
fi

if [ "$EUID" -ne 0 ]; then
    echo "⚠️  Please run with sudo: sudo ./scripts/install_service.sh"
    exit 1
fi

# Copy service unit
cp "$SERVICE_SRC" "$SERVICE_DST"
echo "✅ Copied service file to $SERVICE_DST"

# Reload systemd daemon
systemctl daemon-reload
echo "✅ Systemd daemon reloaded"

# Enable and start service
systemctl enable --now nms-flora
echo "✅ Service enabled and started successfully"

# Setup watchdog and backup in crontab for user lohith if not present
CRON_USER="lohith"
WATCHDOG_LINE="* * * * * $DIR/scripts/watchdog.sh >/dev/null 2>&1"
BACKUP_LINE="59 23 * * * $DIR/scripts/backup_db.sh >/dev/null 2>&1"

if id "$CRON_USER" &>/dev/null; then
    CURRENT_CRON=$(crontab -u "$CRON_USER" -l 2>/dev/null || true)
    NEW_CRON="$CURRENT_CRON"
    if ! echo "$CURRENT_CRON" | grep -q "watchdog.sh"; then
        NEW_CRON=$(printf "%s\n%s" "$NEW_CRON" "$WATCHDOG_LINE")
    fi
    if ! echo "$CURRENT_CRON" | grep -q "backup_db.sh"; then
        NEW_CRON=$(printf "%s\n%s" "$NEW_CRON" "$BACKUP_LINE")
    fi
    if [ "$NEW_CRON" != "$CURRENT_CRON" ]; then
        echo "$NEW_CRON" | crontab -u "$CRON_USER" -
        echo "✅ Self-healing watchdog & nightly backup scheduled in cron"
    fi
fi

echo "=========================================================="
echo "📊 Service Status:"
systemctl status nms-flora --no-pager -l
echo "=========================================================="
echo "🌐 Access NMS Flora at: http://localhost:8080"
echo "=========================================================="

