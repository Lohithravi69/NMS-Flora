#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Option 2: 24/7 Cloudflare Tunnel Setup (Linux / Ubuntu)
# Connects your local Mandi billing server to the internet via Cloudflare
# with a free, secure, encrypted HTTPS URL.
# Zero port forwarding required. Works over 4G/5G mobile data from home at night.
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
BACKUP_DIR="$DIR/backups"
LOCAL_DATA="$DIR/local_data"
LOG_FILE="$BACKUP_DIR/tunnel.log"
URL_FILE="$LOCAL_DATA/tunnel_url.txt"
SERVICE_NAME="nms-flora-tunnel"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

mkdir -p "$BACKUP_DIR" "$LOCAL_DATA"

echo "=================================================================="
echo "🌸 NMS FLORA - 24/7 Secure Cloudflare Remote Tunnel Setup"
echo "=================================================================="
echo "📁 Project Directory : $DIR"
echo "🌐 Local Mandi Server: http://127.0.0.1:8080"
echo "=================================================================="
echo ""

# 1. Check or install cloudflared
if ! command -v cloudflared >/dev/null 2>&1; then
    echo "[1/4] cloudflared CLI is not installed."
    echo "       Installing cloudflared binary..."
    
    ARCH=$(uname -m)
    case "$ARCH" in
        x86_64)  BIN_NAME="cloudflared-linux-amd64" ;;
        aarch64) BIN_NAME="cloudflared-linux-arm64" ;;
        armv7l)  BIN_NAME="cloudflared-linux-arm" ;;
        *)       BIN_NAME="cloudflared-linux-amd64" ;;
    esac

    TMP_BIN="/tmp/cloudflared"
    echo "       Downloading https://github.com/cloudflare/cloudflared/releases/latest/download/$BIN_NAME..."
    if curl -fL "https://github.com/cloudflare/cloudflared/releases/latest/download/$BIN_NAME" -o "$TMP_BIN"; then
        chmod +x "$TMP_BIN"
        if [ "$EUID" -eq 0 ]; then
            mv "$TMP_BIN" /usr/local/bin/cloudflared
        else
            sudo mv "$TMP_BIN" /usr/local/bin/cloudflared
        fi
        echo "✅ Installed cloudflared to /usr/local/bin/cloudflared"
    else
        echo "❌ Automatic download failed. Please install cloudflared using:"
        echo "   sudo apt-get install cloudflared"
        echo "   or download from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
        exit 1
    fi
else
    echo "[1/4] ✅ cloudflared CLI is already installed: $(which cloudflared)"
fi

# 2. Check if user passed a permanent tunnel token
CLOUDFLARE_TOKEN="${1:-}"

if [ -n "$CLOUDFLARE_TOKEN" ]; then
    echo ""
    echo "[2/4] Registering Permanent Named Tunnel with provided token..."
    cloudflared service install "$CLOUDFLARE_TOKEN" || true
    echo "✅ Permanent tunnel service configured!"
    exit 0
fi

# 3. Create or Update systemd service for Quick Tunnel
echo ""
echo "[2/4] Configuring background systemd service (${SERVICE_NAME}.service)..."

TARGET_USER="${SUDO_USER:-${USER:-$(id -un)}}"
CLOUDFLARED_BIN="$(command -v cloudflared)"

cat <<EOF | ( [ "$EUID" -eq 0 ] && cat > "$SERVICE_FILE" || sudo tee "$SERVICE_FILE" >/dev/null )
[Unit]
Description=NMS Flora 24/7 Secure Cloudflare Tunnel (Remote 4G/5G Access)
After=network-online.target nms-flora.service
Wants=network-online.target

[Service]
Type=simple
User=$TARGET_USER
WorkingDirectory=$DIR
ExecStart=$CLOUDFLARED_BIN tunnel --url http://127.0.0.1:8080 --logfile $LOG_FILE
Restart=always
RestartSec=5s
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF

echo "✅ Created $SERVICE_FILE"

# 4. Enable and start the tunnel service
echo ""
echo "[3/4] Starting 24/7 tunnel service..."
if [ "$EUID" -eq 0 ]; then
    systemctl daemon-reload
    systemctl enable --now "$SERVICE_NAME"
else
    sudo systemctl daemon-reload
    sudo systemctl enable --now "$SERVICE_NAME"
fi

# 5. Extract and print the public URL
echo ""
echo "[4/4] Waiting for secure public URL from Cloudflare (5 seconds)..."
sleep 5

TUNNEL_URL=""
if [ -f "$LOG_FILE" ]; then
    TUNNEL_URL=$(grep -o 'https://[-a-zA-Z0-9\.]*\.trycloudflare\.com' "$LOG_FILE" | tail -n 1 || true)
fi

if [ -n "$TUNNEL_URL" ]; then
    echo "$TUNNEL_URL" > "$URL_FILE"
    echo "=================================================================="
    echo "🎉 SUCCESS! Your 24/7 Remote URL is LIVE:"
    echo ""
    echo "   🌍  $TUNNEL_URL"
    echo ""
    echo "=================================================================="
    echo "📱 You can open this URL on ANY phone, tablet, or laptop from:"
    echo "   - Home at night over 4G/5G mobile data"
    echo "   - Travel or outside the Mandi"
    echo "   - All changes will sync in real-time to your local database!"
    echo "=================================================================="
else
    echo "Tunnel is running in the background. Check logs with:"
    echo "   journalctl -u $SERVICE_NAME -f"
    echo "   or view: cat $LOG_FILE"
fi
