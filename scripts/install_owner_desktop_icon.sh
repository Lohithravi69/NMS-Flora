#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Linux Desktop Icon Installer for Owner Console
# Installs Owner Application shortcut on Desktop and in App Menu.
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
Name=NMS Flora (Owner Console)
GenericName=Wholesale Mandi Owner Console
Comment=Executive Mandi Owner Console: Live Sales, Batch Verification, Approvals & WhatsApp Dispatch
Exec=xdg-open http://localhost:8080/#owner
Icon=$ICON_PATH
Terminal=false
Categories=Office;Finance;Spreadsheet;
StartupNotify=true
Actions=OpenApprovals;OpenDispatch;

[Desktop Action OpenApprovals]
Name=Open Approval Queue
Exec=xdg-open http://localhost:8080/#approvals

[Desktop Action OpenDispatch]
Name=Open WhatsApp Dispatch
Exec=xdg-open http://localhost:8080/#dispatch
"

echo "$LAUNCHER_CONTENT" > "$APPS_DIR/nms-flora-owner.desktop"
chmod +x "$APPS_DIR/nms-flora-owner.desktop"

if [ -d "$DESKTOP_DIR" ]; then
    echo "$LAUNCHER_CONTENT" > "$DESKTOP_DIR/NMS-Flora-Owner.desktop"
    chmod +x "$DESKTOP_DIR/NMS-Flora-Owner.desktop"
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/NMS-Flora-Owner.desktop" metadata::trusted true 2>/dev/null || true
    fi
fi

echo "=========================================================="
echo "👑 NMS Flora - Linux Owner Console Shortcut Installed"
echo "=========================================================="
echo "📁 Desktop Icon   : $DESKTOP_DIR/NMS-Flora-Owner.desktop"
echo "📁 App Menu Entry : $APPS_DIR/nms-flora-owner.desktop"
echo "🖼️ Icon Asset     : $ICON_PATH"
echo "=========================================================="
