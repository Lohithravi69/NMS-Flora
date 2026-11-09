#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Production Server Launcher
# ==============================================================================
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

PORT="${PORT:-8080}"
PYTHON_BIN="$(which python3 || which python)"

if [ -z "$PYTHON_BIN" ]; then
    echo "❌ Error: Python 3 not found. Please install Python 3.8+."
    exit 1
fi

echo "=========================================================="
echo "🌸 Starting NMS Flora Mandi Billing Server on port $PORT"
echo "=========================================================="
echo "📁 Database : $DIR/nms_flora.db"
echo "📁 Archive  : $DIR/archive"
echo "🌐 URL      : http://localhost:$PORT"
echo "=========================================================="

exec "$PYTHON_BIN" src/web/app.py

