#!/usr/bin/env bash
# NMS Flora - Cloud Tunnel Connector for Linux
set -euo pipefail

echo "======================================================================"
echo "  NMS FLORA — Cloud Tunnel Connector (Worldwide Secure HTTPS Access)"
echo "======================================================================"

if command -v cloudflared &> /dev/null; then
    echo "[*] Starting secure HTTPS cloud tunnel to http://localhost:8080..."
    cloudflared tunnel --url http://localhost:8080
elif command -v ngrok &> /dev/null; then
    echo "[*] Starting secure HTTPS cloud tunnel to port 8080..."
    ngrok http 8080
else
    echo "[!] Please install cloudflared (https://github.com/cloudflare/cloudflared) or ngrok."
    exit 1
fi
