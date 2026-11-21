#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Linux Desktop Icon Installer
# Installs application shortcut on Desktop and in App Menu for 1-click launch.
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
ICON_PATH="$DIR/src/web/static/img/icon-192.png"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"
APPS_DIR="$HOME/.local/share/applications"

mkdir -p "$DESKTOP_DIR" "$APPS_DIR"

LAUNCHER_CONTENT="[Desktop Entry]
Version=1.0
Type=Application
Name=NMS Flora
GenericName=Wholesale Mandi Billing System
Comment=Wholesale Flower Mandi Billing & Ledger System with Brother Printer Support
Exec=xdg-open http://localhost:8080
Icon=$ICON_PATH
Terminal=false
Categories=Office;Finance;Spreadsheet;
StartupNotify=true
Actions=OpenLAN;

[Desktop Action OpenLAN]
Name=Open LAN Wi-Fi Access
Exec=xdg-open http://localhost:8080#devices
"

echo "$LAUNCHER_CONTENT" > "$APPS_DIR/nms-flora.desktop"
chmod +x "$APPS_DIR/nms-flora.desktop"

if [ -d "$DESKTOP_DIR" ]; then
    echo "$LAUNCHER_CONTENT" > "$DESKTOP_DIR/NMS-Flora.desktop"
    chmod +x "$DESKTOP_DIR/NMS-Flora.desktop"
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/NMS-Flora.desktop" metadata::trusted true 2>/dev/null || true
    fi
fi

echo "=========================================================="
echo "🌸 NMS Flora - Linux Desktop Shortcut Installed"
echo "=========================================================="
echo "📁 Desktop Icon   : $DESKTOP_DIR/NMS-Flora.desktop"
echo "📁 App Menu Entry : $APPS_DIR/nms-flora.desktop"
echo "🖼️ Icon Asset     : $ICON_PATH"
echo "=========================================================="
