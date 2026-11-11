#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Offline LAN launcher
# Starts the host server. Other owner devices on the same WiFi/hotspot can then
# open the LAN address printed by the server. No internet is required.
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

export PORT="${PORT:-8080}"
export NMS_FLORA_TZ="${NMS_FLORA_TZ:-Asia/Kolkata}"
export NMS_FLORA_DB="${NMS_FLORA_DB:-$DIR/nms_flora.db}"
export NMS_FLORA_LOCAL_DIR="${NMS_FLORA_LOCAL_DIR:-$DIR/local_data}"
export NMS_FLORA_ARCHIVE="${NMS_FLORA_ARCHIVE:-$DIR/archive}"

exec python3 "$DIR/src/web/app.py"
