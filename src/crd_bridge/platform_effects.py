# SMCstylus CRD Bridge – desktop transparency detection.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import ctypes
import ctypes.util
import sys


def desktop_transparency_available(platform_name: str) -> bool:
    """Check compositor availability for the active Qt platform without changing it."""
    if sys.platform in {"win32", "darwin"} or platform_name.lower().startswith("wayland"):
        return True
    return _x11_compositor_running() if platform_name.lower() in {"xcb", "x11"} else False


def _x11_compositor_running() -> bool:
    display = None
    try:
        library = ctypes.util.find_library("X11")
        if not library:
            return False
        x11 = ctypes.CDLL(library)
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x11.XDefaultScreen.restype = ctypes.c_int
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XGetSelectionOwner.restype = ctypes.c_ulong
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int
        display = x11.XOpenDisplay(None)
        if not display:
            return False
        screen = x11.XDefaultScreen(display)
        atom = x11.XInternAtom(display, f"_NET_WM_CM_S{screen}".encode("ascii"), True)
        return bool(atom and x11.XGetSelectionOwner(display, atom))
    except (OSError, AttributeError):
        return False
    finally:
        if display:
            x11.XCloseDisplay(display)
