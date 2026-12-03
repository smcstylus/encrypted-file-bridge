#!/usr/bin/env bash
# SMCstylus CRD Bridge – build the one-file Linux x86_64 binary with PyInstaller.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
set -euo pipefail

project="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
version="$(sed -nE 's/^version = "([^"]+)"/\1/p' "$project/pyproject.toml" | head -n 1)"
architecture="$(uname -m)"

if [[ "$architecture" != "x86_64" || -z "$version" ]]; then
  echo "This builder currently supports Ubuntu x86_64 with a valid project version." >&2
  exit 1
fi

name="smcstylus-crd-bridge-$version-linux-x86_64"
uv --directory "$project" run --with 'pyinstaller==6.22.3' python -m PyInstaller \
  --noconfirm --clean --onefile --windowed --name "$name" \
  --paths "$project/src" --add-data "$project/assets:assets" \
  --distpath "$project/dist" --workpath "$project/build/pyinstaller-linux" \
  --specpath "$project/build/pyinstaller-linux" "$project/packaging/windows/launcher.py"

echo "Built Ubuntu client: $project/dist/$name"
