#!/usr/bin/env bash
# ==============================================================================
# NMS FLORA - Linux Deployment Bundle Packager
# Packages complete standalone Linux distribution tarball (.tar.gz)
# ==============================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

DIST_DIR="$DIR/dist/linux/nms-flora"
ARCHIVE_NAME="nms-flora-linux-$(date +%Y%m%d).tar.gz"

echo "=========================================================="
echo "🌸 Packaging NMS Flora Linux Production Bundle"
echo "=========================================================="

rm -rf "$DIR/dist/linux"
mkdir -p "$DIST_DIR"

# Copy application files
cp -r src "$DIST_DIR/"
cp -r scripts "$DIST_DIR/"
cp start_server.sh "$DIST_DIR/"
cp nms-flora.service "$DIST_DIR/"
cp NMS-Flora.desktop "$DIST_DIR/"
cp README.md "$DIST_DIR/"
chmod +x "$DIST_DIR/start_server.sh" "$DIST_DIR/scripts/"*.sh

# Create Linux install script inside bundle
cat << 'EOF' > "$DIST_DIR/install.sh"
#!/usr/bin/env bash
set -e
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"

echo "=== Installing NMS Flora on Linux ==="
# 1. Desktop shortcut
"$DIR/scripts/install_desktop_icon.sh"

# 2. Systemd service (optional)
if [ "$(id -u)" -eq 0 ]; then
    echo "Installing systemd service..."
    cp "$DIR/nms-flora.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable nms-flora
    systemctl start nms-flora
    echo "NMS Flora service started and enabled on boot!"
else
    echo "Note: Run 'sudo ./install.sh' if you wish to install the automatic systemd service."
fi

echo "Installation complete! Launch from Application Menu or run ./start_server.sh"
EOF
chmod +x "$DIST_DIR/install.sh"

# Compress into tarball
cd "$DIR/dist/linux"
tar -czf "$ARCHIVE_NAME" nms-flora
echo "=========================================================="
echo "✅ Package created: $DIR/dist/linux/$ARCHIVE_NAME"
echo "=========================================================="
