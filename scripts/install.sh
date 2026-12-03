#!/bin/sh
# SMCstylus CRD Bridge – build from a source checkout and install for the current user.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
#
# Usage: ./scripts/install.sh              build and install into ~/.local
#        ./scripts/install.sh --uninstall  remove it again
#
# Checks for uv (prints the install command when it is missing), builds the
# one-file binary with packaging/linux/build-client.sh (uv fetches Python 3.12,
# the dependencies and PyInstaller into the project) and installs it with the
# same installer as the .tar.gz release, packaging/linux/install.sh.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

if [ "${1:-}" != "--uninstall" ]; then
    if ! command -v uv >/dev/null 2>&1; then
        echo "uv is not installed. Install it with:" >&2
        echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
        exit 1
    fi
    "$ROOT/packaging/linux/build-client.sh"
fi
exec sh "$ROOT/packaging/linux/install.sh" "$@"
