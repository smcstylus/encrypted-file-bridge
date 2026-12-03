# SMCstylus CRD Bridge – tests for platform effects.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import ctypes
import unittest
from unittest.mock import Mock, patch

from crd_bridge.platform_effects import _x11_compositor_running, desktop_transparency_available


class PlatformEffectsTest(unittest.TestCase):
    def test_windows_macos_and_wayland_do_not_query_x11(self) -> None:
        with patch("crd_bridge.platform_effects._x11_compositor_running") as query:
            for system, platform in (("win32", "windows"), ("darwin", "cocoa"), ("linux", "wayland"), ("linux", "wayland-egl")):
                with self.subTest(system=system, platform=platform), patch("crd_bridge.platform_effects.sys.platform", system):
                    self.assertTrue(desktop_transparency_available(platform))
            query.assert_not_called()

    def test_x11_uses_query_and_unknown_backends_are_opaque(self) -> None:
        with patch("crd_bridge.platform_effects.sys.platform", "linux"), patch(
            "crd_bridge.platform_effects._x11_compositor_running", return_value=True,
        ) as query:
            self.assertTrue(desktop_transparency_available("xcb"))
            query.return_value = False
            self.assertFalse(desktop_transparency_available("x11"))
            self.assertFalse(desktop_transparency_available("offscreen"))
            self.assertFalse(desktop_transparency_available("minimal"))
            self.assertEqual(query.call_count, 2)

    def test_missing_or_unloadable_x11_is_opaque(self) -> None:
        with patch("crd_bridge.platform_effects.ctypes.util.find_library", return_value=None), patch(
            "crd_bridge.platform_effects.ctypes.CDLL",
        ) as load:
            self.assertFalse(_x11_compositor_running())
            load.assert_not_called()
        with patch("crd_bridge.platform_effects.ctypes.util.find_library", return_value="libX11.so"), patch(
            "crd_bridge.platform_effects.ctypes.CDLL", side_effect=OSError("Unavailable library"),
        ):
            self.assertFalse(_x11_compositor_running())

    def test_x11_owner_query_uses_default_screen_and_closes_display(self) -> None:
        x11 = Mock()
        x11.XOpenDisplay.return_value = 0x100000001
        x11.XDefaultScreen.return_value = 2
        x11.XInternAtom.return_value = 77
        with patch("crd_bridge.platform_effects.ctypes.util.find_library", return_value="libX11.so"), patch(
            "crd_bridge.platform_effects.ctypes.CDLL", return_value=x11,
        ):
            for owner, expected in ((0, False), (42, True)):
                with self.subTest(owner=owner):
                    x11.XGetSelectionOwner.return_value = owner
                    self.assertEqual(_x11_compositor_running(), expected)
            self.assertIs(x11.XOpenDisplay.restype, ctypes.c_void_p)
            x11.XInternAtom.assert_called_with(0x100000001, b"_NET_WM_CM_S2", True)
            x11.XGetSelectionOwner.assert_called_with(0x100000001, 77)
            self.assertEqual(x11.XCloseDisplay.call_count, 2)
            x11.XCloseDisplay.assert_called_with(0x100000001)

    def test_null_display_never_reaches_native_queries_or_close(self) -> None:
        x11 = Mock()
        x11.XOpenDisplay.return_value = None
        with patch("crd_bridge.platform_effects.ctypes.util.find_library", return_value="libX11.so"), patch(
            "crd_bridge.platform_effects.ctypes.CDLL", return_value=x11,
        ):
            self.assertFalse(_x11_compositor_running())
        x11.XDefaultScreen.assert_not_called()
        x11.XInternAtom.assert_not_called()
        x11.XGetSelectionOwner.assert_not_called()
        x11.XCloseDisplay.assert_not_called()

    def test_missing_selection_or_failed_query_is_opaque_and_closes_display(self) -> None:
        x11 = Mock()
        x11.XOpenDisplay.return_value = 100
        x11.XDefaultScreen.return_value = 0
        x11.XInternAtom.return_value = 0
        with patch("crd_bridge.platform_effects.ctypes.util.find_library", return_value="libX11.so"), patch(
            "crd_bridge.platform_effects.ctypes.CDLL", return_value=x11,
        ):
            self.assertFalse(_x11_compositor_running())
            x11.XGetSelectionOwner.assert_not_called()
            x11.XInternAtom.side_effect = OSError("Unavailable display")
            self.assertFalse(_x11_compositor_running())
            self.assertEqual(x11.XCloseDisplay.call_count, 2)
