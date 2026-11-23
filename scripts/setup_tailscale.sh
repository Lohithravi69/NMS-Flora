#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Option 2 (Alternative): Tailscale Private Mesh Network
# Connects PC, Phone, and Tablet in a 100% private encrypted network.
# ==============================================================================
set -euo pipefail

echo "=================================================================="
echo "🌸 NMS FLORA - Tailscale Private Mesh Setup"
echo "=================================================================="
echo ""

if ! command -v tailscale >/dev/null 2>&1; then
    echo "[1/2] Installing Tailscale..."
    curl -fsSL https://tailscale.com/install.sh | sh
else
    echo "[1/2] ✅ Tailscale already installed."
fi

echo ""
echo "[2/2] Connecting this PC to your private Tailscale network..."
echo "      Run: sudo tailscale up"
echo ""
echo "Once logged in, open the Tailscale app on your phone and browse to:"
echo "   http://$(hostname):8080"
echo "=================================================================="
