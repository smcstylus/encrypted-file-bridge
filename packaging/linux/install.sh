#!/bin/sh
# SMCstylus CRD Bridge – install the one-file binary for the current user (no root needed).
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
#
# Shipped inside the .tar.gz release (run it from the extracted folder) and
# used by scripts/install.sh for a source checkout, where it takes the binary
# that packaging/linux/build-client.sh made in dist/.
# Usage: ./install.sh              install into ~/.local
#        ./install.sh --uninstall  remove the binary, the menu entry and the icons
#
# Never touches your profile (~/.config/smcstylus-crd-bridge), received files,
# the optional sign-in or file-manager entries (turn those off in the app's
# Connection settings before uninstalling) or a downloaded Cloudflared.
set -eu

APP_ID=smcstylus-crd-bridge
BIN_DIR="$HOME/.local/bin"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor"
DESKTOP="$APP_DIR/$APP_ID.desktop"
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1 && [ -f "$ICON_DIR/index.theme" ]; then
        gtk-update-icon-cache -q -t -f "$ICON_DIR" || true
    fi
}

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$BIN_DIR/$APP_ID" "$DESKTOP" "$ICON_DIR/scalable/apps/$APP_ID.svg" "$ICON_DIR/256x256/apps/$APP_ID.png"
    refresh_caches
    echo "Removed the binary, the menu entry and the icons."
    echo "Kept your profile (~/.config/smcstylus-crd-bridge) and received files."
    exit 0
elif [ $# -gt 0 ]; then
    echo "Usage: $0 [--uninstall]" >&2
    exit 2
fi

if [ -f "$HERE/$APP_ID" ]; then
    # extracted .tar.gz
    BIN="$HERE/$APP_ID"; DESKTOP_SRC="$HERE/$APP_ID.desktop"; ICONS="$HERE/icons"
else
    # source checkout: this script lives in packaging/linux/
    ROOT=$(CDPATH= cd -- "$HERE/../.." && pwd)
    VER=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -n 1)
    BIN="$ROOT/dist/$APP_ID-$VER-linux-x86_64"
    DESKTOP_SRC="$HERE/$APP_ID.desktop"; ICONS="$ROOT/assets/icons"
    if [ ! -f "$BIN" ]; then
        echo "$BIN not found; build it with packaging/linux/build-client.sh (or run scripts/install.sh)." >&2
        exit 1
    fi
fi

mkdir -p "$BIN_DIR" "$APP_DIR"
# Copy next to the target, then rename: a running instance keeps its old file.
install -m 755 "$BIN" "$BIN_DIR/.$APP_ID.new"
mv -f "$BIN_DIR/.$APP_ID.new" "$BIN_DIR/$APP_ID"
# Absolute Exec path: the menu works even when ~/.local/bin is not on the session PATH.
sed "s|^Exec=.*|Exec=$BIN_DIR/$APP_ID|" "$DESKTOP_SRC" > "$DESKTOP"
chmod 644 "$DESKTOP"
install -Dm 644 "$ICONS/$APP_ID.svg" "$ICON_DIR/scalable/apps/$APP_ID.svg"
install -Dm 644 "$ICONS/$APP_ID.png" "$ICON_DIR/256x256/apps/$APP_ID.png"
refresh_caches

echo "Installed $BIN_DIR/$APP_ID."
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Warning: $BIN_DIR is not on your PATH; the menu entry works, but to run '$APP_ID' from a terminal add it (log out and back in after creating ~/.local/bin usually does it on Ubuntu)." ;;
esac
