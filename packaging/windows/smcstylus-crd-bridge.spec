# SMCstylus CRD Bridge – PyInstaller spec of the Windows one-file build.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from pathlib import Path


PROJECT = Path(SPEC).resolve().parents[2]
ICON = PROJECT / "assets" / "icons" / "smcstylus-crd-bridge.png"

a = Analysis(
    [str(PROJECT / "packaging" / "windows" / "launcher.py")],
    pathex=[str(PROJECT / "src")],
    binaries=[],
    datas=[(str(PROJECT / "assets"), "assets")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="SMCstylus-CRD-Bridge-Windows-x64",
    icon=str(ICON),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
