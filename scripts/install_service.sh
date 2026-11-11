#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Systemd Production Service Installer
# Resolves the service template for the current project location and user,
# then installs and enables the background self-healing service.
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
SERVICE_SRC="$DIR/nms-flora.service"
SERVICE_DST="/etc/systemd/system/nms-flora.service"
TARGET_USER="${SUDO_USER:-${USER:-$(id -un)}}"
PYTHON_BIN="$(command -v python3)"

echo "=========================================================="
echo "🌸 NMS Flora - Installing Systemd Production Service"
echo "=========================================================="
echo "📁 Project : $DIR"
echo "👤 User    : $TARGET_USER"
echo "🐍 Python  : $PYTHON_BIN"
echo "📁 Target  : $SERVICE_DST"

if [ ! -f "$SERVICE_SRC" ]; then
    echo "❌ Error: Could not find $SERVICE_SRC"
    exit 1
fi

if [ "$EUID" -ne 0 ]; then
    echo "⚠️  Please run with sudo: sudo ./scripts/install_service.sh"
    exit 1
fi

# Create the storage folders with the correct ownership before first start.
mkdir -p "$DIR/local_data" "$DIR/archive" "$DIR/backups"
chown -R "$TARGET_USER":"$(id -gn "$TARGET_USER")" "$DIR/local_data" "$DIR/archive" "$DIR/backups"

# Resolve the template (no hardcoded paths or usernames in the unit itself).
sed -e "s|@@PROJECT_DIR@@|$DIR|g" \
    -e "s|@@RUN_USER@@|$TARGET_USER|g" \
    -e "s|@@PYTHON@@|$PYTHON_BIN|g" \
    "$SERVICE_SRC" > "$SERVICE_DST"
chmod 644 "$SERVICE_DST"
echo "✅ Installed resolved service file at $SERVICE_DST"

systemctl daemon-reload
echo "✅ Systemd daemon reloaded"

systemctl enable --now nms-flora
echo "✅ Service enabled and started successfully"

# Schedule watchdog and nightly backup for the project owner.
WATCHDOG_LINE="* * * * * $DIR/scripts/watchdog.sh >/dev/null 2>&1"
BACKUP_LINE="59 23 * * * $DIR/scripts/backup_db.sh >/dev/null 2>&1"

if id "$TARGET_USER" &>/dev/null; then
    CURRENT_CRON=$(crontab -u "$TARGET_USER" -l 2>/dev/null || true)
    NEW_CRON="$CURRENT_CRON"
    if ! echo "$CURRENT_CRON" | grep -q "watchdog.sh"; then
        NEW_CRON=$(printf "%s\n%s" "$NEW_CRON" "$WATCHDOG_LINE")
    fi
    if ! echo "$CURRENT_CRON" | grep -q "backup_db.sh"; then
        NEW_CRON=$(printf "%s\n%s" "$NEW_CRON" "$BACKUP_LINE")
    fi
    if [ "$NEW_CRON" != "$CURRENT_CRON" ]; then
        echo "$NEW_CRON" | crontab -u "$TARGET_USER" -
        echo "✅ Self-healing watchdog & nightly backup scheduled in cron"
    fi
fi

echo "=========================================================="
echo "📊 Service Status:"
systemctl status nms-flora --no-pager -l || true
echo "=========================================================="
echo "🌐 Local access : http://localhost:8080"
LAN_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
if [ -n "$LAN_IP" ]; then
    echo "📱 LAN access   : http://$LAN_IP:8080 (same WiFi/hotspot)"
fi
echo "📁 Dual storage : $DIR/nms_flora.db + $DIR/local_data/"
echo "=========================================================="
