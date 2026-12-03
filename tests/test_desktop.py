# SMCstylus CRD Bridge – tests for desktop.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QTimer, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QMessageBox, QToolButton

from crd_bridge.configuration import BridgeSettings
from crd_bridge.desktop import BridgeApp, application_root, apply_theme, confirm_action, plain_tip, platform_icon


class DesktopSmokeTest(unittest.TestCase):
    def test_peer_text_in_tooltips_stays_literal(self):
        self.assertEqual(plain_tip("<b>x</b> & y\nz"), "<p style='white-space:pre'>&lt;b&gt;x&lt;/b&gt; &amp; y\nz</p>")

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        config = patch("crd_bridge.desktop.load_settings", return_value=BridgeSettings(device_name="Preview workstation"))
        config.start()
        self.addCleanup(config.stop)
        confirmation = patch("crd_bridge.desktop.confirm_action", return_value=True)
        self.confirmation = confirmation.start()
        self.addCleanup(confirmation.stop)

    def test_frozen_bundle_uses_its_asset_root(self) -> None:
        bundle = Path("/tmp/smcstylus-frozen-assets")
        with patch.object(sys, "_MEIPASS", str(bundle), create=True):
            self.assertEqual(application_root("/unrelated/module.py"), bundle)

    @classmethod
    def tearDownClass(cls) -> None:
        for widget in QApplication.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        cls.app.processEvents()
        cls.app.quit()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_primary_transfer_interactions(self) -> None:
        window = BridgeApp()

        self.assertEqual(window.selected, {"Design Laptop", "Ubuntu Studio"})
        self.assertEqual(len(window.topology.cards), 20)
        self.assertEqual(window.file_list.count(), 10)

        window._toggle_pause()
        self.assertTrue(window.paused)

        window.transfer_filter.setCurrentText("Completed")
        self.assertEqual(window.table.rowCount(), 6)

        previous_transfers = len(window.state.transfers)
        window._send()
        self.assertEqual(len(window.state.transfers), previous_transfers + 10)
        self.assertEqual(window.file_list.count(), 0)
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_bridge_and_tunnel_controls_keep_separate_states(self) -> None:
        window = BridgeApp()
        self.assertFalse(window.bridge_running)
        window._start_bridge()
        self.assertFalse(window.bridge_running)
        self.assertIn("Install Cloudflared", window.log_view.toPlainText())
        window.install_button.click()
        window.start_button.click()
        self.assertTrue(window.bridge_running)
        self.assertTrue(window.relay_running)
        window.stop_button.click()
        self.assertFalse(window.bridge_running)
        self.assertTrue(window.relay_running)
        self.assertTrue(window.copy_url_button.isEnabled())
        queued = list(window.state.transfers)
        window.clear_log_button.click()
        self.assertEqual(window.log_view.toPlainText(), "")
        self.assertEqual(window.state.transfers, queued)
        window.destroy_button.click()
        self.assertFalse(window.relay_running)
        self.assertEqual(window.tunnel_url.text(), "")
        self.assertFalse(window.copy_url_button.isEnabled())
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_both_file_choosers_have_readable_dark_lists(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QTreeView

        for mode in (QFileDialog.FileMode.ExistingFiles, QFileDialog.FileMode.Directory):
            dialog = QFileDialog()
            dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
            dialog.setFileMode(mode)
            dialog.show()
            self.app.processEvents()
            tree = dialog.findChild(QTreeView, "treeView")
            palette = tree.viewport().palette()
            self.assertLess(palette.color(QPalette.ColorRole.Base).lightnessF(), 0.2)
            self.assertGreater(palette.color(QPalette.ColorRole.Text).lightnessF(), 0.8)
            self.assertLess(palette.color(QPalette.ColorRole.HighlightedText).lightnessF(), 0.2)
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_client_shows_remote_relay_and_cannot_destroy_it(self) -> None:
        settings = BridgeSettings(
            device_name="Test client", is_server=False, relay_url="wss://relay.example.invalid",
        )
        with patch("crd_bridge.desktop.load_settings", return_value=settings):
            window = BridgeApp()
        window.start_button.click()
        self.assertTrue(window.bridge_running)
        self.assertIn("Online", window.relay_status.text())
        self.assertEqual(window.tunnel_url.text(), settings.relay_url)
        self.assertFalse(window.build_button.isEnabled())
        self.assertFalse(window.destroy_button.isEnabled())
        window.stop_button.click()
        self.assertIn("Offline", window.relay_status.text())
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_connection_change_invalidates_tunnel_without_logging_pairing_key(self) -> None:
        window = BridgeApp()
        window._install_cloudflared()
        window._start_bridge()
        changed = replace(window.settings, relay_port=9001, pairing_key="synthetic-secret")
        with patch("crd_bridge.desktop.SettingsDialog") as dialog, patch.object(
            window, "_persist_settings", return_value=True,
        ):
            dialog.return_value.exec.return_value = True
            dialog.return_value.settings = changed
            window._settings()
        self.assertFalse(window.bridge_running)
        self.assertFalse(window.relay_running)
        self.assertEqual(window.tunnel_url.text(), "")
        self.assertNotIn(changed.pairing_key, window.log_view.toPlainText())
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_row_actions_target_the_correct_transfer_after_filtering(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)

        def action_button(command, transfer_id):
            return next(button for row in range(window.table.rowCount())
                        for button in window.table.cellWidget(row, 7).findChildren(QToolButton)
                        if button.property("command") == command and button.property("transferId") == transfer_id)

        window.transfer_filter.setCurrentText("Queued")
        transfer_id = window.table.item(0, 1).data(Qt.ItemDataRole.UserRole)
        action_button("start", transfer_id).click()
        self.assertEqual(window.table.rowCount(), 6)
        window.transfer_filter.setCurrentText("Transferring")
        action_button("pause", transfer_id).click()
        window.transfer_filter.setCurrentText("Paused")
        self.assertEqual(window.table.item(0, 1).data(Qt.ItemDataRole.UserRole), transfer_id)
        action_button("resume", transfer_id).click()
        self.assertEqual(window.table.rowCount(), 0)
        window.transfer_filter.setCurrentText("Transferring")
        self.confirmation.return_value = False
        action_button("cancel", transfer_id).click()
        target = next(item for item in window.state.transfers if item.transfer_id == transfer_id)
        self.assertEqual(target.state, "Transferring")
        self.confirmation.return_value = True
        action_button("cancel", transfer_id).click()
        window.transfer_filter.setCurrentText("Cancelled")
        self.assertEqual(window.table.rowCount(), 1)
        self.assertEqual(window.table.item(0, 1).data(Qt.ItemDataRole.UserRole), transfer_id)
        action_button("delete", transfer_id).click()
        self.assertEqual(window.table.rowCount(), 0)
        self.assertFalse(any(item.transfer_id == transfer_id for item in window.state.transfers))

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_global_pause_disables_row_resume_and_preserves_manual_pause(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)
        transfer_id = window.state.transfers[0].transfer_id
        window._transfer_action(transfer_id, "pause")
        window._toggle_pause()
        window.transfer_filter.setCurrentText("Paused")
        self.assertEqual(window.table.rowCount(), 7)
        for row in range(window.table.rowCount()):
            buttons = window.table.cellWidget(row, 7).findChildren(QToolButton)
            resume = next(button for button in buttons if button.property("command") == "resume")
            self.assertFalse(resume.isEnabled())
        window._toggle_pause()
        self.assertEqual(window.table.rowCount(), 1)
        self.assertEqual(window.table.item(0, 1).data(Qt.ItemDataRole.UserRole), transfer_id)

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_shutdown_does_not_resume_paused_transfers(self) -> None:
        for action in ("stop", "destroy", "settings"):
            with self.subTest(action=action):
                window = BridgeApp()
                self.addCleanup(window.close)
                window._install_cloudflared()
                window._start_bridge()
                manual_id = window.state.transfers[0].transfer_id
                window._transfer_action(manual_id, "pause")
                window._toggle_pause()
                if action == "settings":
                    with patch("crd_bridge.desktop.SettingsDialog") as dialog, patch.object(window, "_persist_settings", return_value=True):
                        dialog.return_value.exec.return_value = True
                        dialog.return_value.settings = replace(window.settings, relay_port=9001)
                        window._settings()
                else:
                    (window._stop_bridge if action == "stop" else window._destroy_tunnel)()
                self.assertFalse(window.bridge_running)
                self.assertTrue(window.paused)
                self.assertEqual(window.table.item(1, 6).text(), "Paused")
                self.assertEqual(window.table.item(1, 4).text(), "—")
                window._start_bridge()
                self.assertFalse(window.paused)
                self.assertEqual(window.table.item(0, 6).text(), "Paused")
                self.assertEqual(window.table.item(1, 6).text(), "Transferring")

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_declining_confirmations_keeps_service_and_visible_data(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)
        self.confirmation.return_value = False
        window.install_button.click()
        self.assertFalse(window.cloudflared_ready)
        self.confirmation.return_value = True
        window.install_button.click()
        self.confirmation.return_value = False
        window.build_button.click()
        self.assertFalse(window.relay_running)
        self.confirmation.return_value = True
        window.start_button.click()
        self.confirmation.return_value = False
        window.stop_button.click()
        window.destroy_button.click()
        self.assertTrue(window.bridge_running)
        self.assertTrue(window.relay_running)
        log = window.log_view.toPlainText()
        window.clear_log_button.click()
        self.assertEqual(window.log_view.toPlainText(), log)
        event_count = window.events.count()
        window.clear_events_button.click()
        self.assertEqual(window.events.count(), event_count)
        window.file_list._remove_file(window.file_list.item(0))
        self.assertEqual(window.file_list.count(), 10)
        self.confirmation.return_value = True
        window.file_list._remove_file(window.file_list.item(0))
        self.assertEqual(window.file_list.count(), 9)

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_copy_log_precedes_clear_and_copies_exact_text(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)
        window.show()
        window.activity_tabs.setCurrentIndex(1)
        self.app.processEvents()
        expected = window.log_view.toPlainText()
        window.copy_log_button.click()
        self.assertEqual(QApplication.clipboard().text(), expected)
        self.assertLess(window.copy_log_button.geometry().right(), window.clear_log_button.geometry().left())
        window.clear_log_button.click()
        self.assertEqual(window.log_view.toPlainText(), "")
        self.assertEqual(len(window.state.transfers), 20)

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_confirmation_defaults_to_cancel_and_escape_is_safe(self) -> None:
        observed = {}

        def dismiss():
            dialog = self.app.activeModalWidget()
            observed["frameless"] = bool(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
            dialog.reject()

        window = BridgeApp()
        self.addCleanup(window.close)
        QTimer.singleShot(0, dismiss)
        self.assertFalse(confirm_action(window, "Cancel transfer?", "Synthetic confirmation", "Cancel transfer"))
        self.assertEqual(observed, {"frameless": True})

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_device_icons_and_hover_do_not_shift_layout(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        card = window.topology.cards[0]
        geometry = card.geometry()
        self.app.sendEvent(card, QEvent(QEvent.Type.Enter))
        self.assertEqual(card.device_icon.pixmap().width(), 40)
        self.assertEqual(card.geometry(), geometry)
        self.app.sendEvent(card, QEvent(QEvent.Type.Leave))
        self.assertEqual(card.device_icon.pixmap().width(), 36)
        for platform, expected in (("Windows 11", "windows-fill.svg"), ("macOS 15", "apple-fill.svg"),
                                   ("Ubuntu 24.04", "linux-penguin.svg"), ("Android 15", "android-fill.svg"),
                                   ("Raspberry Pi OS", "raspberry-pi-board.svg")):
            self.assertEqual(platform_icon(platform), expected)
        for card in window.topology.cards:
            self.assertFalse(card.os_icon.pixmap().isNull())
            self.assertLess(card.device_icon.geometry().right(), card.os_icon.geometry().left())

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_hover_highlights_the_whole_transfer_row(self) -> None:
        window = BridgeApp()
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        window.table._hover_row(-1)
        self.app.processEvents()
        before = window.table.viewport().grab().toImage()
        window.table._hover_row(0)
        self.app.processEvents()
        after = window.table.viewport().grab().toImage()
        for column in (1, 4):
            rect = window.table.visualItemRect(window.table.item(0, column))
            self.assertNotEqual(before.pixelColor(rect.left() + 4, rect.top() + 4),
                                after.pixelColor(rect.left() + 4, rect.top() + 4))

    @unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
    def test_topology_does_not_overlap_files_at_short_desktop_height(self) -> None:
        window = BridgeApp()
        window.resize(1900, 950)
        window.show()
        self.app.processEvents()

        self.assertGreater(window.topology.device_scroll.verticalScrollBar().maximum(), 0)
        for topology_card in (window.topology.local, window.topology.relay):
            widgets = [topology_card.layout().itemAt(index).widget() for index in range(topology_card.layout().count())]
            for upper, lower in zip(widgets, widgets[1:]):
                self.assertLess(upper.geometry().bottom(), lower.geometry().top())
        topology_bottom = window.topology.mapTo(window.centralWidget(), window.topology.rect().bottomLeft()).y()
        divider_top = window.files_divider.mapTo(window.centralWidget(), window.files_divider.rect().topLeft()).y()
        self.assertLess(topology_bottom, divider_top)
        self.assertGreater(window.main_scroll.verticalScrollBar().maximum(), 0)
        self.assertGreater(window.table.columnWidth(1), window.table.columnWidth(6))
        self.assertGreater(window.table.columnWidth(2), window.table.columnWidth(6))
        self.assertEqual(window.table.item(0, 6).textAlignment(), int(Qt.AlignmentFlag.AlignCenter))
        self.assertGreater(window.table.verticalScrollBar().maximum(), 0)
        self.assertGreater(window.drop_zone.width(), window.file_list.width())
        self.assertEqual(window.send_button.width(), window.drop_zone.width())

        window.resize(1180, 820)
        self.app.processEvents()
        self.assertGreater(window.sidebar_scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(window.sidebar_scroll.verticalScrollBar().isVisible())
        self.assertLessEqual(window.events.height(), 180)
        window.sidebar_scroll.verticalScrollBar().setValue(window.sidebar_scroll.verticalScrollBar().maximum())
        self.app.processEvents()
        about_rect = QRect(window.about_button.mapTo(window.sidebar_scroll.viewport(), window.about_button.rect().topLeft()), window.about_button.size())
        self.assertTrue(window.sidebar_scroll.viewport().rect().intersects(about_rect))
        self.assertGreater(window.main_scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(window.topology.relay.geometry().intersects(window.topology.device_scroll.geometry()))
        self.assertGreaterEqual(window.drop_zone.height(), window.drop_zone.layout().minimumSize().height())
        icon = window.drop_zone.layout().itemAt(0).widget()
        title = window.drop_zone.layout().itemAt(1).layout().itemAt(0).widget()
        self.assertLess(icon.geometry().bottom(), title.geometry().top())
        self.assertGreaterEqual(title.height(), title.minimumSizeHint().height())

        window.close()
        window.deleteLater()
        self.app.processEvents()
