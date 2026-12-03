#!/usr/bin/env bash
# SMCstylus CRD Bridge – install the one-file binary in ~/.local/lib with a menu entry.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
set -euo pipefail

project="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
shopt -s nullglob
artifacts=("$project"/dist/smcstylus-crd-bridge-*-linux-x86_64)

if [[ ${#artifacts[@]} -ne 1 || ! -f "${artifacts[0]}" ]]; then
  echo "Build exactly one Ubuntu client first: packaging/linux/build-client.sh" >&2
  exit 1
fi

install_dir="$HOME/.local/lib/smcstylus-crd-bridge"
applications_dir="$HOME/.local/share/applications"
icons_dir="$HOME/.local/share/icons/hicolor/256x256/apps"
binary="$install_dir/SMCstylus CRD Bridge"
desktop_file="$applications_dir/smcstylus-crd-bridge.desktop"

install -Dm755 "${artifacts[0]}" "$binary"
install -Dm644 "$project/assets/icons/smcstylus-crd-bridge.png" "$icons_dir/smcstylus-crd-bridge.png"
mkdir -p "$applications_dir"
printf '%s\n' \
  '[Desktop Entry]' \
  'Version=1.0' \
  'Type=Application' \
  'Name=SMCstylus CRD Bridge' \
  'Comment=Secure file and folder transfer between paired devices' \
  "Exec=$binary" \
  'Icon=smcstylus-crd-bridge' \
  'Terminal=false' \
  'Categories=Network;' \
  'Keywords=file;folder;transfer;relay;bridge;SMCstylus;' \
  'StartupNotify=true' > "$desktop_file"

if command -v update-desktop-database >/dev/null; then
  update-desktop-database "$applications_dir"
fi

echo "Installed for this user: $binary"
