#!/bin/bash
# SMCstylus CRD Bridge – build the Ubuntu packages (.deb and .tar.gz) into dist/.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
#
# Packages the one-file binary made by packaging/linux/build-client.sh
# (dist/smcstylus-crd-bridge-<v>-linux-x86_64); it does not run PyInstaller.
# Usage: packaging/linux/build.sh
#        UPSTREAM_CHANGELOG=<public copy>/CHANGELOG.md packaging/linux/build.sh
#        (the English changelog shipped as /usr/share/doc/<pkg>/changelog.gz;
#        default: CHANGELOG.md of this tree)
# Output: dist/smcstylus-crd-bridge_<v>_amd64.deb,
#         dist/smcstylus-crd-bridge-<v>-linux-x86_64.tar.gz and dist/SHA256SUMS
#         (which also lists dist/smcstylus-crd-bridge-<v>-windows-x64.exe when present)
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$ROOT"

PKG=smcstylus-crd-bridge
VER=$(sed -nE 's/^version = "([^"]+)"/\1/p' pyproject.toml | head -n 1)
DIST="$ROOT/dist"
SRC_BIN="$DIST/$PKG-$VER-linux-x86_64"
WIN_EXE="$PKG-$VER-windows-x64.exe"
DEB="${PKG}_${VER}_amd64.deb"
NAME="$PKG-$VER-linux-x86_64"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

command -v dpkg-deb >/dev/null || { echo "dpkg-deb is required (Debian/Ubuntu)." >&2; exit 1; }
[ -n "$VER" ] || { echo "no version in pyproject.toml" >&2; exit 1; }
[ -f "$SRC_BIN" ] || { echo "missing $SRC_BIN; run packaging/linux/build-client.sh first." >&2; exit 1; }
CHANGELOG_SRC=${UPSTREAM_CHANGELOG:-CHANGELOG.md}
[ -f "$CHANGELOG_SRC" ] || { echo "changelog not found: $CHANGELOG_SRC" >&2; exit 1; }

# The PyInstaller archive lives in the ELF section "pydata": removing only the
# compiler's .comment section keeps it intact (a full strip would not).
objcopy --remove-section=.comment "$SRC_BIN" "$WORK/$PKG"
chmod 755 "$WORK/$PKG"

# Only this package's outputs are replaced; the binaries made by the
# build-client scripts stay in dist/.
rm -f "$DIST/${PKG}_"*_amd64.deb "$DIST/$PKG-"*-linux-x86_64.tar.gz "$DIST/SHA256SUMS"

# ---- .deb ----
D="$WORK/deb"
install -Dm 755 "$WORK/$PKG" "$D/usr/bin/$PKG"
install -Dm 644 "packaging/linux/$PKG.desktop" "$D/usr/share/applications/$PKG.desktop"
install -Dm 644 "assets/icons/$PKG.svg" "$D/usr/share/icons/hicolor/scalable/apps/$PKG.svg"
install -Dm 644 "assets/icons/$PKG.png" "$D/usr/share/icons/hicolor/256x256/apps/$PKG.png"
DOC="$D/usr/share/doc/$PKG"
mkdir -p "$DOC"
{
    echo "Upstream-Name: SMCstylus CRD Bridge"
    echo "Source: https://github.com/smcstylus/encrypted-file-bridge"
    echo
    cat NOTICE
    echo
    echo "On Debian systems the complete texts of the GNU General Public License"
    echo "version 3 (the licence of this program), the Apache License 2.0, the GNU"
    echo "General Public License version 2 and the GNU Lesser General Public License"
    echo "version 3 (named above for bundled components) are in"
    echo "/usr/share/common-licenses/GPL-3, /usr/share/common-licenses/Apache-2.0,"
    echo "/usr/share/common-licenses/GPL-2 and /usr/share/common-licenses/LGPL-3."
} > "$DOC/copyright"
gzip -9n -c "$CHANGELOG_SRC" > "$DOC/changelog.gz"
# Debian changelog of the package itself (the upstream one is changelog.gz)
MAINT="Mihai Calin Simion <simion.mihai.calin@gmail.com>"
{
    echo "$PKG ($VER-1) noble; urgency=medium"
    echo
    echo "  * Package of upstream release $VER."
    echo
    echo " -- $MAINT  $(LC_ALL=C date -R)"
} | gzip -9n > "$DOC/changelog.Debian.gz"
chmod 644 "$DOC/copyright" "$DOC/changelog.gz" "$DOC/changelog.Debian.gz"

install -d "$D/usr/share/man/man1"
gzip -9n -c "packaging/linux/$PKG.1" > "$D/usr/share/man/man1/$PKG.1.gz"
chmod 644 "$D/usr/share/man/man1/$PKG.1.gz"

install -d "$D/usr/share/lintian/overrides"
cat > "$D/usr/share/lintian/overrides/$PKG" <<OVR
# The non-PIE part is only PyInstaller's prebuilt bootloader, which unpacks the
# bundled app and loads it: Python, Qt and every extension module run from
# position-independent shared libraries with full address randomisation.
# Removing the tag needs a bootloader compiled from source with -pie.
$PKG: hardening-no-pie [usr/bin/$PKG]
# Packaged for direct download, not for the Debian archive: no ITP bug exists.
$PKG: initial-upload-closes-no-bugs [usr/share/doc/$PKG/changelog.Debian.gz:*]
OVR
chmod 644 "$D/usr/share/lintian/overrides/$PKG"

SIZE_KB=$(du -sk "$D" | cut -f1)
mkdir -p "$D/DEBIAN"
# Depends: the libraries that the bundled Python, Qt and plugins load from the
# system (NEEDED entries not inside the PyInstaller archive); glibc 2.38 is the
# newest symbol version they use (Ubuntu 24.04 ships 2.39).
cat > "$D/DEBIAN/control" <<CTL
Package: $PKG
Version: $VER-1
Architecture: amd64
Maintainer: $MAINT
Installed-Size: $SIZE_KB
Depends: libc6 (>= 2.38), zlib1g, libgl1, libegl1, libdrm2, libxcb1, libwayland-client0, libwayland-cursor0, libwayland-egl1
Section: net
Priority: optional
Homepage: https://github.com/smcstylus/encrypted-file-bridge
Description: send files and folders between paired devices, end-to-end encrypted
 Desktop app for Linux and Windows that sends files and folders between
 paired devices through a self-hosted relay, on the local network or through
 an optional Cloudflare quick tunnel. Pairing uses one-use invitations that
 the inviting device approves; names, manifests and contents are encrypted
 with AES-GCM, every chunk and file is checked with SHA-256, and interrupted
 transfers resume.
CTL
for h in postinst postrm; do
    cat > "$D/DEBIAN/$h" <<'HOOK'
#!/bin/sh
set -e
# refresh menu and icon caches when the tools exist; never fail
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
exit 0
HOOK
    chmod 755 "$D/DEBIAN/$h"
done
find "$D" -type d -exec chmod 755 {} +
(cd "$D" && find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)
chmod 644 "$D/DEBIAN/md5sums"
nice -n 19 dpkg-deb --root-owner-group --build "$D" "$DIST/$DEB" >/dev/null

if command -v lintian >/dev/null; then
    LOUT=$(nice -n 19 lintian --info --pedantic "$DIST/$DEB" || true)
    echo "$LOUT"
    if grep -q '^E:' <<<"$LOUT"; then echo "lintian reported errors." >&2; exit 1; fi
else
    echo "lintian not installed; skipping the package check (sudo apt install lintian)."
fi

# ---- .tar.gz ----
T="$WORK/$NAME"
mkdir -p "$T/icons"
install -m 755 "$WORK/$PKG" "$T/$PKG"
install -m 644 "packaging/linux/$PKG.desktop" "$T/"
install -m 644 "assets/icons/$PKG.svg" "assets/icons/$PKG.png" "$T/icons/"
install -m 644 LICENSE NOTICE "$T/"
install -m 755 packaging/linux/install.sh "$T/install.sh"
{
    echo "SMCstylus CRD Bridge $VER"
    echo "Send files and folders between paired devices, end-to-end encrypted."
    echo
    echo "Install for your user: ./install.sh   (./install.sh --uninstall to remove)."
    echo "Your profile (~/.config/smcstylus-crd-bridge) is never removed."
    echo "Documentation: https://github.com/smcstylus/encrypted-file-bridge"
} > "$T/README.txt"
chmod 644 "$T/README.txt"
find "$T" -type d -exec chmod 755 {} +
nice -n 19 tar --owner=0 --group=0 --numeric-owner --sort=name -C "$WORK" -czf "$DIST/$NAME.tar.gz" "$NAME"

SUMS=("$DEB" "$NAME.tar.gz")
[ -f "$DIST/$WIN_EXE" ] && SUMS+=("$WIN_EXE")
(cd "$DIST" && sha256sum "${SUMS[@]}" > SHA256SUMS)
ls -l "$DIST"
