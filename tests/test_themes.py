# SMCstylus CRD Bridge – tests for themes.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QProgressBar, QTreeView

from crd_bridge.configuration import BridgeSettings
from crd_bridge.desktop import BridgeApp, TEXT, TransferHoverDelegate, apply_theme
from crd_bridge.themes import THEME_LABELS, theme_color
from test_theme_colors import contrast


@unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
class ThemeIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def settle(self) -> None:
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def setUp(self) -> None:
        with patch("crd_bridge.desktop.load_settings", return_value=BridgeSettings(device_name="Theme test")):
            self.window = BridgeApp()
        persistence = patch.object(self.window, "_persist_settings", return_value=True)
        self.persist = persistence.start()
        self.addCleanup(persistence.stop)
        self.window.show()
        self.settle()

    def tearDown(self) -> None:
        for widget in QApplication.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        self.settle()
        apply_theme(self.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.quit()

    def test_menu_switch_preserves_data_runtime_state_and_scrolls(self) -> None:
        window = self.window
        window.resize(1180, 820)
        window.paused = True
        window.bridge_running = window.relay_running = window.cloudflared_ready = True
        window.active_tunnel_url = "wss://example.invalid"
        window.transfer_filter.setCurrentText("Queued")
        window._refresh_controls()
        self.settle()
        scrollbars = [window.main_scroll.verticalScrollBar(), window.sidebar_scroll.verticalScrollBar(),
                      window.topology.device_scroll.verticalScrollBar(), window.file_list.verticalScrollBar(),
                      window.table.verticalScrollBar()]
        for bar in scrollbars:
            bar.setValue(bar.maximum() // 2)
        positions = [bar.value() for bar in scrollbars]
        transfers = deepcopy(window.state.transfers)
        files = window.file_list.count()
        selected = set(window.selected)
        log = window.log_view.toPlainText()
        self.assertEqual([action.text() for action in window.theme_button.menu().actions()], list(THEME_LABELS.values()))
        for name in ("dark_matte", "dark", "blue_light", "blue"):
            window.theme_actions[name].trigger()
            self.settle()
            with self.subTest(theme=name):
                self.assertEqual(window.settings.theme, name)
                self.assertEqual(self.app.property("themeName"), name)
                self.assertTrue(window.theme_actions[name].isChecked())
                self.assertEqual(window.state.transfers, transfers)
                self.assertEqual(window.selected, selected)
                self.assertEqual(window.file_list.count(), files)
                self.assertEqual(window.log_view.toPlainText(), log)
                self.assertEqual(window.transfer_filter.currentText(), "Queued")
                self.assertEqual([bar.value() for bar in scrollbars], positions)
                self.assertTrue(window.paused and window.bridge_running and window.relay_running)
                self.assertEqual(window.active_tunnel_url, "wss://example.invalid")
                self.assertEqual(window.width(), 1180)
                self.assertLess(window.identity.geometry().right(), window.theme_button.geometry().left())
        self.assertEqual(self.persist.call_count, 4)

    def test_failed_save_keeps_current_theme_and_checked_action(self) -> None:
        self.persist.return_value = False
        before = self.app.styleSheet()
        self.window.theme_actions["blue_light"].trigger()
        self.assertEqual(self.window.settings.theme, "blue")
        self.assertEqual(self.app.styleSheet(), before)
        self.assertTrue(self.window.theme_actions["blue"].isChecked())
        self.assertFalse(self.window.theme_actions["blue_light"].isChecked())

    def test_saved_theme_is_applied_before_first_display(self) -> None:
        with patch("crd_bridge.desktop.load_settings", return_value=BridgeSettings(device_name="Saved theme", theme="dark_matte")):
            restored = BridgeApp()
        self.assertEqual(self.app.property("themeName"), "dark_matte")
        self.assertTrue(restored.theme_actions["dark_matte"].isChecked())
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Text).name(), theme_color(TEXT, "dark_matte"))

    def test_file_folder_and_dropdown_palettes_follow_each_theme(self) -> None:
        for name in THEME_LABELS:
            self.window._change_theme(name)
            self.settle()
            for mode in (QFileDialog.FileMode.ExistingFiles, QFileDialog.FileMode.Directory):
                dialog = QFileDialog(self.window)
                dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
                dialog.setFileMode(mode)
                dialog.show()
                self.settle()
                tree = dialog.findChild(QTreeView, "treeView")
                for view in (tree, self.window.transfer_filter.view()):
                    palette = view.viewport().palette()
                    self.assertEqual(palette.color(QPalette.ColorRole.Text).name(), theme_color(TEXT, name))
                    for foreground, background in ((QPalette.ColorRole.Text, QPalette.ColorRole.Base),
                                                   (QPalette.ColorRole.HighlightedText, QPalette.ColorRole.Highlight)):
                        self.assertGreaterEqual(contrast(palette.color(foreground).name(), palette.color(background).name()), 4.5)
                dialog.close()
                dialog.deleteLater()
                self.settle()

    def test_translucent_panels_reveal_background_without_fading_text(self) -> None:
        root = self.window.centralWidget()
        panel = self.window.findChild(QFrame, "panel")
        for name in ("dark_matte", "dark", "blue_light", "blue"):
            self.window._change_theme(name)
            samples = []
            for background in ("#000000", "#ffffff"):
                root.setStyleSheet(f"#root {{ background: {background}; }}")
                self.settle()
                image = self.window.grab().toImage()
                point = panel.mapTo(self.window, panel.rect().bottomRight())
                samples.append(image.pixelColor(point.x() - 12, point.y() - 12))
            with self.subTest(theme=name):
                self.assertEqual(samples[0] == samples[1], name == "blue")
                self.assertEqual(self.window.windowOpacity(), 1.0)
                self.assertEqual(self.window.theme_button.palette().color(QPalette.ColorRole.ButtonText).alpha(), 255)
        root.setStyleSheet("")

    def test_existing_svg_icons_recolor_and_blue_roundtrip_is_exact(self) -> None:
        glyph = self.window.topology.cards[0].device_icon
        original = glyph.pixmap().toImage()
        self.window._change_theme("blue_light")
        self.settle()
        self.assertNotEqual(glyph.pixmap().toImage(), original)
        self.window._change_theme("blue")
        self.settle()
        self.assertEqual(glyph.pixmap().toImage(), original)

    def test_selected_devices_keep_glass_hover_in_every_theme(self) -> None:
        card = self.window.topology.cards[0]
        for name in THEME_LABELS:
            self.window._change_theme(name)
            QTest.mouseMove(self.window, QPoint(100, 30))
            QTest.qWait(20)
            self.settle()
            before = card.grab().toImage().pixelColor(100, 65)
            QTest.mouseMove(card, QPoint(100, 65))
            QTest.qWait(20)
            self.settle()
            self.assertNotEqual(card.grab().toImage().pixelColor(100, 65), before, name)

    def test_dark_progress_is_segmented_with_a_hatched_remaining_track(self) -> None:
        self.window._change_theme("dark")
        self.settle()
        progress = self.window.table.cellWidget(0, 3).findChild(QProgressBar)
        image = progress.grab().toImage()
        self.assertEqual(image.height(), 14)
        filled = [image.pixelColor(x, 7).name() for x in range(5, 40)]
        self.assertGreater(sum(a != b for a, b in zip(filled, filled[1:])), 8)
        remaining = {image.pixelColor(x, y).name() for x in range(image.width() - 16, image.width() - 4)
                     for y in range(2, image.height() - 2)}
        self.assertGreater(len(remaining), 1)
        self.assertEqual(progress.value(), 68)
        self.window._change_theme("blue")
        self.settle()
        self.assertEqual(self.window.table.cellWidget(0, 3).findChild(QProgressBar).height(), 9)

    def test_dark_status_badges_are_readable_and_keep_accessible_item_text(self) -> None:
        for background, foreground in TransferHoverDelegate.DARK_STATUS_COLORS.values():
            self.assertGreaterEqual(contrast(background, foreground), 4.5)
        self.window._change_theme("dark")
        self.settle()
        table = self.window.table
        item = table.item(0, 6)
        self.assertEqual(item.text(), "Transferring")
        image = table.viewport().grab().toImage()
        rect = table.visualItemRect(item)
        self.assertEqual(image.pixelColor(rect.center().x(), rect.center().y() - 9).name(), "#ffe6b8")
        self.assertGreaterEqual(contrast("#2671e5", "#ffffff"), 4.5)

    def test_desktop_glass_has_real_alpha_and_opaque_fallback(self) -> None:
        from PySide6.QtCore import Qt

        self.assertTrue(self.window.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(self.window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        with patch("crd_bridge.desktop.desktop_transparency_available", return_value=True):
            self.window._change_theme("blue_light")
            self.settle()
            image = self.window.grab().toImage()
            self.assertLess(image.pixelColor(10, 100).alpha(), 255)
            panel = self.window.findChild(QFrame, "panel")
            point = panel.mapTo(self.window, panel.rect().bottomRight())
            glass = image.pixelColor(point.x() - 20, point.y() - 12)
            self.assertLess(glass.alpha(), 255)
            black_composite = glass.toRgb()
            black_composite.setRed(round(glass.red() * glass.alphaF()))
            black_composite.setGreen(round(glass.green() * glass.alphaF()))
            black_composite.setBlue(round(glass.blue() * glass.alphaF()))
            for color in (TEXT, "#9db0c7", "#20a9ff", "#3de38a", "#ffb743"):
                self.assertGreaterEqual(contrast(theme_color(color, "blue_light"), black_composite.name()), 4.5)
        with patch("crd_bridge.desktop.desktop_transparency_available", return_value=False):
            apply_theme(self.app, "blue_light")
            self.settle()
            self.assertEqual(self.window.grab().toImage().pixelColor(10, 100).alpha(), 255)
