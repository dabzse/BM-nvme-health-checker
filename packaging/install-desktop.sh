#!/usr/bin/env bash
#
# Install the desktop launcher and icon for the current user, so GNOME (and
# other XDG desktops) can show the app in the dock / app grid with its icon.
#
# Nothing is hard-coded to this checkout: the .desktop file references the
# launcher by name (found on PATH), and the launcher resolves its own location.
# Re-run this script if you move the project folder.
#
# Usage:  packaging/install-desktop.sh
#
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS_DIR="$DATA_DIR/applications"
ICONS_DIR="$DATA_DIR/icons"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"

# 1. Icon theme (scalable SVG plus PNG fallbacks).
mkdir -p "$ICONS_DIR/hicolor"
cp -r "$REPO_DIR/assets/icons/hicolor/." "$ICONS_DIR/hicolor/"

# 2. Portable launcher on PATH (~/.local/bin/nvme-health-checker).
chmod +x "$REPO_DIR/nvme-health-checker"
mkdir -p "$BIN_DIR"
ln -sf "$REPO_DIR/nvme-health-checker" "$BIN_DIR/nvme-health-checker"

# 3. Launcher entry (no absolute paths inside).
mkdir -p "$APPS_DIR"
cp "$REPO_DIR/packaging/nvme-health-checker.desktop" \
   "$APPS_DIR/nvme-health-checker.desktop"

# 4. Refresh the caches so the new launcher and icon show up immediately.
update-desktop-database "$APPS_DIR" 2>/dev/null || true
gtk-update-icon-cache -f -t "$ICONS_DIR/hicolor" 2>/dev/null || true

echo "Launcher: $APPS_DIR/nvme-health-checker.desktop"
echo "Command:  $BIN_DIR/nvme-health-checker"
echo "Icon:     $ICONS_DIR/hicolor/scalable/apps/nvme-health-checker.svg"

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "note: add $BIN_DIR to your PATH so the app grid can find the command." ;;
esac
