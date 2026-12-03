# SMCstylus CRD Bridge – tests for live.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
from PySide6.QtTest import QTest

from crd_bridge.configuration import BridgeSettings
from crd_bridge import __version__
from crd_bridge.model import Transfer
from crd_bridge.desktop import AMBER, GREEN, confirm_action, current_color
from crd_bridge.live import HELP_TEXT, LiveBridge, connection_invite, parse_invite
from crd_bridge.runtime import Runtime


class FakeRuntime(QObject):
    event = Signal(dict)

    def __init__(self, settings, directory):
        super().__init__()
        self.settings = settings
        self.commands = []
        self.stopped = False

    def command(self, name, *args):
        self.commands.append((name, args))

    def shutdown(self):
        self.stopped = True


class LiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        settings = BridgeSettings(device_name="Test host", download_folder=str(self.root / "received"))
        with patch("crd_bridge.desktop.load_settings", return_value=settings):
            self.window = LiveBridge(self.root, FakeRuntime)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        with patch("crd_bridge.live.confirm_action", return_value=True):
            for widget in self.app.topLevelWidgets():
                widget.close()
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temp.cleanup()

    def test_live_screen_has_no_sample_data_and_stages_real_folders(self):
        window = self.window
        self.assertEqual(window.state.devices, [])
        self.assertEqual(window.state.transfers, [])
        self.assertEqual(window.table.rowCount(), 0)
        self.assertEqual(window.file_list.count(), 0)
        self.assertEqual(window.events.count(), 0)
        self.assertNotIn("DEMO", window.mode_badge.text())
        folder = self.root / "A folder"
        folder.mkdir()
        (folder / "hello.txt").write_text("hello")
        window._add_files([str(folder)])
        self.assertEqual(window.file_list.paths(), [str(folder)])
        self.assertFalse(window.send_button.isEnabled())

    def test_confirmation_accepts_the_explicit_action_button(self):
        def approve():
            dialog = self.app.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(25, approve)
                return
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "Forget device").click()

        QTimer.singleShot(25, approve)
        self.assertTrue(confirm_action(self.window, "Forget paired device?", "Test", "Forget device"))

    def test_recipient_selection_uses_ids_not_duplicate_names(self):
        window = self.window
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Same name", "platform": "Linux", "paired": True},
            {"id": "b" * 32, "name": "Same name", "platform": "Windows", "paired": False},
        ]})
        first, second = window.topology.cards
        self.assertFalse(second.check.isEnabled())
        first.check.setChecked(True)
        self.assertEqual(window.selected, {"a" * 32})
        source = self.root / "file.txt"
        source.write_text("data")
        window._add_files([str(source)])
        window._runtime_event({"kind": "status", "connected": True})
        window._send()
        self.assertEqual(window.runtime.commands[-1], ("send", ([str(source)], ["a" * 32])))
        self.assertFalse(window.send_button.isEnabled())
        window._runtime_event({"kind": "operation_done", "operation": "send"})
        self.assertTrue(window.send_button.isEnabled())
        window._runtime_event({"kind": "queued", "paths": [str(source)]})
        self.assertEqual(window.file_list.count(), 0)
        self.assertFalse(window.send_button.isEnabled())

    def _ready_window(self, count=4):
        window = self.window
        window._runtime_event({"kind": "peers", "peers": [{"id": "a" * 32, "name": "Host", "platform": "Linux", "paired": True, "online": True}]})
        window.topology.cards[0].check.setChecked(True)
        window._runtime_event({"kind": "status", "connected": True})
        paths = []
        for index in range(count):
            source = self.root / f"f{index}.txt"
            source.write_text("x")
            paths.append(str(source))
        window._add_files(paths)
        return window, paths

    def test_ready_files_start_ticked_and_only_ticked_files_are_sent_and_removed(self):
        window, paths = self._ready_window()
        self.assertEqual(window.file_list.checked_paths(), paths)
        self.assertTrue(window.ready_all.isChecked())
        self.assertEqual(window.send_button.text(), "Send 4 files to 1 device")
        window.file_list.itemWidget(window.file_list.item(1)).check.setChecked(False)
        window.file_list.itemWidget(window.file_list.item(3)).check.setChecked(False)
        self.assertFalse(window.ready_all.isChecked())
        self.assertEqual(window.file_count.text(), "2 of 4 files selected")
        window._send()
        self.assertEqual(window.runtime.commands[-1], ("send", ([paths[0], paths[2]], ["a" * 32])))
        window._runtime_event({"kind": "operation_done", "operation": "send"})
        window._runtime_event({"kind": "queued", "paths": [paths[0], paths[2]]})
        self.assertEqual(window.file_list.paths(), [paths[1], paths[3]])
        self.assertFalse(window.send_button.isEnabled(), "nothing ticked: nothing to send")
        window.ready_all.click()
        self.assertTrue(window.send_button.isEnabled())
        window.ready_all.click()
        self.assertEqual(window.file_list.checked_paths(), [])
        self.assertFalse(window.send_button.isEnabled())

    def test_remove_selected_files_only_touches_the_list(self):
        window, paths = self._ready_window()
        window.file_list.itemWidget(window.file_list.item(0)).check.setChecked(False)
        with patch("crd_bridge.desktop.confirm_action", return_value=True):
            window.ready_remove.click()
        self.assertEqual(window.file_list.paths(), [paths[0]])
        self.assertTrue(all(Path(path).exists() for path in paths))

    def _transfer_event(self, name, state, index):
        return {"kind": "transfer", "id": f"{index:032x}", "name": name, "state": state, "total": 10, "done": 10 if state == "Completed" else 0,
                "speed": 0, "source_id": "s" * 32, "target_id": "t" * 32, "item_kind": "file"}

    def test_transfer_rows_have_checks_select_all_and_batch_delete(self):
        window = self.window
        for index, state in enumerate(["Completed", "Completed", "Queued", "Failed"]):
            window._runtime_event(self._transfer_event(f"n{index}", state, index))
        window._render_transfers()
        ids = [f"{index:032x}" for index in range(4)]
        self.assertEqual(window.table.rowCount(), 4)
        self.assertFalse(window.delete_selected_button.isEnabled())
        self.assertTrue(window.delete_completed_button.isEnabled())
        window.table.item(2, 0).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(window.table.checked_ids(), [ids[2]])
        self.assertEqual(window.delete_selected_button.text(), "Delete selected (1)")
        with patch("crd_bridge.desktop.confirm_action", return_value=True):
            window.delete_selected_button.click()
            self.assertEqual(window.runtime.commands[-1], ("delete_many", ([ids[2]],)))
            window.delete_completed_button.click()
            self.assertEqual(window.runtime.commands[-1], ("delete_many", ([ids[0], ids[1]],)))
        window.transfer_filter.setCurrentText("Failed")
        window.transfer_select_all.click()
        self.assertEqual(window.table.checked_ids(), [ids[2], ids[3]])  # select all adds only the filtered row
        window._runtime_event({"kind": "transfers_deleted", "ids": [ids[3]]})
        self.assertEqual([t.transfer_id for t in window.state.transfers], ids[:3])
        self.assertNotIn(ids[3], window.table.checked)

    def test_thousand_transfers_update_without_rebuilding_every_row(self):
        window = self.window
        for index in range(1000):
            window.state.transfers.append(Transfer(f"n{index}", "me", ("peer",), "Queued", transfer_id=f"{index:032x}"))
        window.table.refresh("All transfers")
        deadline = time.monotonic() + 60
        while None in window.table._shown and time.monotonic() < deadline:
            QTest.qWait(10)  # remaining rows are built in the background, 25 per pass
        self.assertNotIn(None, window.table._shown)
        started = time.monotonic()
        window.state.transfers[5] = replace(window.state.transfers[5], state="Transferring", progress=40)
        window.table.refresh("All transfers")
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(window.table.rowCount(), 1000)

    def test_chat_uses_only_online_paired_devices_and_sends_text(self):
        window = self.window
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Online host", "platform": "Linux", "paired": True, "online": True},
            {"id": "b" * 32, "name": "Offline host", "platform": "Windows", "paired": True, "online": False},
        ]})
        window._runtime_event({"kind": "status", "connected": True})
        window._show_chat()
        self.assertEqual(window.chat_devices.count(), 2)
        self.assertEqual(window._chat_peer_id(), "a" * 32)
        window.chat_input.setText("hello")
        window._send_chat()
        self.assertEqual(window.runtime.commands[-1], ("chat", ("a" * 32, "hello")))
        window._runtime_event({"kind": "chat", "peer_id": "a" * 32, "name": "Online host", "text": "reply", "outgoing": False})
        self.assertIn("Online host\nreply", [window.chat_feed_layout.itemAt(index).widget().text() for index in range(window.chat_feed_layout.count() - 1)])
        window._runtime_event({"kind": "chat", "peer_id": "a" * 32, "name": "Online host", "text": "<b>urgent</b> <a href='x'>open</a>", "outgoing": False})
        bubbles = [window.chat_feed_layout.itemAt(index).widget() for index in range(window.chat_feed_layout.count() - 1)]
        self.assertTrue(all(bubble.textFormat() == Qt.TextFormat.PlainText for bubble in bubbles))
        self.assertEqual(window.chat_title.textFormat(), Qt.TextFormat.PlainText)

    def test_chat_marks_messages_unread_until_their_conversation_is_selected(self):
        window = self.window
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "First", "platform": "Linux", "paired": True, "online": True},
            {"id": "b" * 32, "name": "Second", "platform": "Windows", "paired": True, "online": True},
        ]})
        window._show_chat()
        self.assertTrue(window.chat_dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
        window._runtime_event({"kind": "chat", "peer_id": "b" * 32, "name": "Second", "text": "new", "outgoing": False})
        self.assertEqual(window.chat_unread, {"b" * 32: 1})
        self.assertIn("1 new", window.chat_devices.item(1).text())
        window.chat_devices.setCurrentRow(1)
        self.assertEqual(window.chat_unread, {})
        self.assertEqual(window.chat_button.text(), "Open chat")

    def test_sidebar_can_be_hidden_and_restored_from_the_header(self):
        window = self.window
        window._toggle_sidebar()
        self.assertFalse(window.sidebar_scroll.isVisible())
        self.assertEqual(window.sidebar_toggle.text(), "Show sidebar")
        window._toggle_sidebar()
        self.assertTrue(window.sidebar_scroll.isVisible())
        self.assertEqual(window.sidebar_toggle.text(), "Sidebar")

    def test_chat_can_be_saved_as_utf8_text(self):
        window = self.window
        export = self.root / "chat.txt"
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Online host", "platform": "Linux", "paired": True, "online": True},
        ]})
        window._show_chat()
        window._runtime_event({"kind": "chat", "peer_id": "a" * 32, "name": "Online host", "text": "Bună", "outgoing": False})
        with patch("crd_bridge.live.QFileDialog.getSaveFileName", return_value=(str(export), "Text files (*.txt)")):
            window._save_chat()
        self.assertEqual(export.read_text(encoding="utf-8"), "SMCstylus CRD Bridge chat export\n\nOnline host:\nBună\n")

    def test_offline_trust_and_local_relay_controls_remain_accessible(self):
        window = self.window
        window.settings.pairing_key = "synthetic-lan-key"
        window._pair_devices()
        window.copy_relay_key.click()
        self.assertEqual(self.app.clipboard().text(), "synthetic-lan-key")
        self.assertNotIn("synthetic-lan-key", window.log_view.toPlainText())
        self.app.clipboard().clear()
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Offline host", "platform": "Linux", "paired": True, "online": False},
        ]})
        self.assertTrue(window.forget_device.isEnabled())
        self.assertIn("offline", window.relay_devices.currentItem().text())
        self.assertFalse(window.topology.cards[0].check.isEnabled())
        window._runtime_event({"kind": "relay", "running": True})
        self.assertTrue(window.destroy_button.isEnabled())
        self.assertIn("Relay online", window.relay_status.text())
        self.assertIn("Tunnel off", window.relay_status.text())
        self.assertEqual(window.tunnel_url.placeholderText(), "No public tunnel — Build relay / tunnel")
        self.assertIn(current_color(GREEN), window.relay_status.styleSheet())
        self.assertEqual(window.sidebar_scroll.width(), 520)
        self.assertTrue(window.relay_status.wordWrap())
        self.assertTrue(window.topology.relay.property("relayOnline"))
        self.assertIn("RELAY ONLINE", window.topology.relay.status.text())
        self.assertTrue(window.topology.relay.relay_glow.isEnabled())
        with patch("crd_bridge.live.show_message_dialog") as notice:
            window._choose_downloads()
        notice.assert_called_once()
        window._runtime_event({"kind": "peers", "peers": []})
        self.assertFalse(window.forget_device.isEnabled())

    def test_server_can_preapprove_any_device_seen_through_the_relay(self):
        window = self.window
        window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Client", "platform": "Linux", "paired": False, "drive_access": False},
        ]})
        window._pair_devices()
        self.assertEqual(window.relay_devices.count(), 1)
        self.assertIn("not paired", window.relay_devices.currentItem().text())
        self.assertFalse(window.drive_access.isChecked())
        window.drive_access.setChecked(True)
        self.assertEqual(window.runtime.commands[-1], ("drive_access", ("a" * 32, True)))
        with patch("crd_bridge.live.confirm_action", return_value=True):
            window._toggle_block()
        self.assertEqual(window.runtime.commands[-1], ("block", ("a" * 32, True)))

    def test_google_drive_connect_button_uses_a_server_local_oauth_json(self):
        window = self.window
        with patch("crd_bridge.live.QFileDialog.getOpenFileName", return_value=("/tmp/oauth.json", "JSON files (*.json)")):
            window._connect_drive()
        self.assertEqual(window.runtime.commands[-1], ("drive_connect", ("/tmp/oauth.json",)))
        window._runtime_event({"kind": "drive", "configured": True, "connected": True})
        self.assertEqual(window.drive_button.text(), "Disconnect Google Drive")

    def test_drive_browser_searches_only_the_selected_server(self):
        window = self.window
        window._runtime_event({"kind": "drive", "configured": True, "connected": True})
        window._show_drive_browser()
        self.assertEqual(window.runtime.commands[-1], ("drive_search", ("", "")))
        window._runtime_event({"kind": "drive_results", "server_id": window.device_id, "items": [{"id": "item", "name": "Archive", "folder": True, "size": 0, "owner": "a" * 32}]})
        self.assertIn("Archive", window.drive_results.item(0).text())

    def test_server_can_create_a_google_drive_folder_from_the_browser(self):
        window = self.window
        window._runtime_event({"kind": "drive", "configured": True, "connected": True})
        window._show_drive_browser()
        self.assertTrue(window.drive_dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
        window.drive_folder_name.setText("Archive")
        window._create_drive_folder()
        self.assertEqual(window.runtime.commands[-1], ("drive_create_folder", ("Archive",)))

    def test_retained_tunnel_is_not_reported_online_without_a_relay(self):
        window = self.window
        window.active_tunnel_url = "wss://retained.trycloudflare.com"
        window.relay_running = False
        window._refresh_controls()
        self.assertIn("Tunnel retained", window.relay_status.text())
        self.assertIn(current_color(AMBER), window.relay_status.styleSheet())
        self.assertIn("retained", window.relay_details.text())
        self.assertIn("start bridge", window.cloudflared_status.text())

    def test_pairing_explains_that_trust_outlives_the_short_invitation(self):
        self.window._pair_devices()
        hint = next(label for label in self.window.pair_dialog.findChildren(QLabel) if "invitation" in label.text())
        self.assertIn("5 minutes", hint.text())
        self.assertIn("stays trusted until you choose Forget device", hint.text())

    def test_help_explains_lan_internet_transfers_and_recovery(self):
        self.assertIn("LAN", HELP_TEXT)
        self.assertIn("INTERNET", HELP_TEXT)
        self.assertIn("console.cloud.google.com", HELP_TEXT)
        self.assertIn("Google Drive API", HELP_TEXT)
        self.assertIn("Desktop app", HELP_TEXT)
        self.assertIn("drive.file", HELP_TEXT)
        self.assertIn("Test users", HELP_TEXT)
        self.assertIn("127.0.0.1", HELP_TEXT)
        self.assertIn("File changed while opening/reading", HELP_TEXT)
        self.assertIn("Keep public tunnel running after Exit", HELP_TEXT)
        self.assertEqual(self.window.settings_button.objectName(), "sideButton")
        self.assertEqual(self.window.help_button.objectName(), "sideButton")
        with patch("crd_bridge.live.QDialog.exec", return_value=0) as execute:
            self.window._show_help()
        execute.assert_called_once()

    def test_about_reports_the_package_version(self):
        with patch("crd_bridge.live.show_about_dialog") as about:
            self.window._about()
        self.assertEqual(about.call_args.args[1], "SMCstylus CRD Bridge — About")
        self.assertIn(f"Version {__version__}", about.call_args.args[2])

    def test_transfer_table_uses_a_folder_icon_for_directories(self):
        for transfer_id, name, kind in (("folder", "wordpress", "directory"), ("file", "readme.txt", "file")):
            self.window._runtime_event({
                "kind": "transfer", "id": transfer_id, "name": name, "source_id": "sender", "source_name": "Sender",
                "target_id": "", "target_name": "Test host", "state": "Completed", "total": 1, "done": 1, "speed": 0,
                "error": "", "item_kind": kind,
            })
        self.window._render_transfers()
        self.assertNotEqual(self.window.table.item(0, 1).icon().cacheKey(), self.window.table.item(1, 1).icon().cacheKey())

    def test_keep_tunnel_preference_saves_without_disconnecting(self):
        updated = replace(self.window.settings, keep_tunnel=False)
        self.window.bridge_running = self.window.relay_running = True
        self.window.runtime.commands.clear()
        with patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, patch(
            "crd_bridge.live.confirm_action"
        ) as confirm, patch.object(self.window, "_persist_settings", return_value=True):
            dialog.return_value.exec.return_value = True
            dialog.return_value.settings = updated
            self.window._settings()
        confirm.assert_not_called()
        self.assertEqual(self.window.runtime.commands, [])
        self.assertIs(self.window.settings, updated)
        self.assertIs(self.window.runtime.settings, updated)

    def test_window_close_hides_to_tray_until_exit_is_selected(self):
        class CloseEvent:
            ignored = False

            def ignore(self):
                self.ignored = True

        window = self.window
        window.tray = object()
        event = CloseEvent()
        with patch.object(window, "hide") as hide, patch.object(window.runtime, "shutdown") as shutdown:
            window.closeEvent(event)
        self.assertTrue(event.ignored)
        hide.assert_called_once()
        shutdown.assert_not_called()
        window.tray = None

    def test_window_close_quits_instead_of_hiding_when_the_tray_icon_is_not_registered(self):
        class LostIcon:
            registered = False

            def hide(self):
                pass

        window = self.window
        window.tray = LostIcon()
        event = QCloseEvent()
        with patch.object(window, "hide") as hide, patch.object(window.runtime, "shutdown") as shutdown:
            window.closeEvent(event)
        self.assertTrue(event.isAccepted(), "an app hidden with no icon could never be reopened")
        hide.assert_not_called()
        shutdown.assert_called_once()
        window.tray = None
        window.closing = False

    def test_tray_exit_quits_after_a_successful_window_close(self):
        def close() -> None:
            self.window.closing = True

        with patch.object(self.window, "close", side_effect=close) as window_close, patch.object(self.app, "quit") as quit_app:
            self.window._exit_from_tray()
        self.assertTrue(self.window.tray_exit_requested)
        window_close.assert_called_once()
        quit_app.assert_called_once()

    def test_tray_exit_quits_after_a_successful_window_close(self):
        def close() -> None:
            self.window.closing = True

        with patch.object(self.window, "close", side_effect=close) as window_close, patch.object(self.app, "quit") as quit_app:
            self.window._exit_from_tray()
        self.assertTrue(self.window.tray_exit_requested)
        window_close.assert_called_once()
        quit_app.assert_called_once()

    def test_tray_prevents_the_application_from_quitting_when_last_window_hides(self):
        original = self.app.quitOnLastWindowClosed()
        self.app.setQuitOnLastWindowClosed(True)
        self.window.tray = None
        with patch("crd_bridge.live.QSystemTrayIcon") as tray:
            tray.isSystemTrayAvailable.return_value = True
            self.window._install_tray()
        self.assertFalse(self.app.quitOnLastWindowClosed())
        self.app.setQuitOnLastWindowClosed(original)

    @unittest.skipUnless(__import__("sys").platform.startswith("linux"), "Linux StatusNotifier only")
    def test_linux_status_notifier_is_used_on_xcb(self):
        original = self.app.quitOnLastWindowClosed()
        self.app.setQuitOnLastWindowClosed(True)
        with patch("crd_bridge.live.QGuiApplication.platformName", return_value="xcb"), patch(
            "crd_bridge.live._LinuxStatusNotifier"
        ) as notifier:
            self.assertTrue(self.window._install_linux_status_notifier(self.window.tray_menu))
        self.assertIs(self.window.tray, notifier.return_value)
        self.assertFalse(self.app.quitOnLastWindowClosed())
        self.app.setQuitOnLastWindowClosed(original)

    def test_pairing_requires_explicit_approval_and_cancel_confirmation(self):
        window = self.window
        with patch("crd_bridge.live.confirm_action", return_value=False) as question:
            window._runtime_event({"kind": "pair_request", "request_id": "request", "peer_id": "a" * 32, "name": "Unknown"})
        self.assertEqual(question.call_args.args[-1], "Pair device")
        self.assertEqual(window.runtime.commands[-1], ("approve", ("request", False)))
        before = len(window.runtime.commands)
        with patch("crd_bridge.live.confirm_action", return_value=False):
            window._transfer_action("job", "cancel")
        self.assertEqual(len(window.runtime.commands), before)

    def test_pause_indicator_uses_confirmed_runtime_state(self):
        window = self.window
        window._toggle_pause()
        self.assertFalse(window.paused)
        self.assertFalse(window.pause.isEnabled())
        window._runtime_event({"kind": "paused", "paused": True})
        self.assertTrue(window.paused)
        self.assertEqual(window.pause.text(), "Resume transfers")
        window._runtime_event({"kind": "operation_done", "operation": "pause"})
        self.assertTrue(window.pause.isEnabled())
        window._runtime_event({"kind": "paused", "paused": False})
        self.assertFalse(window.paused)

    def test_server_settings_show_the_built_tunnel_and_forget_it_on_destroy(self):
        window = self.window
        window.settings = window.runtime.settings = replace(window.settings, relay_url="wss://stale-relay.trycloudflare.com")
        with patch.object(window, "_persist_settings", return_value=True) as persist:
            window.runtime.event.emit({"kind": "tunnel", "url": "wss://built-relay.trycloudflare.com"})
            self.assertEqual(window.settings.relay_url, "wss://built-relay.trycloudflare.com")
            self.assertEqual(persist.call_args.args[0].relay_url, "wss://built-relay.trycloudflare.com")
            window.runtime.event.emit({"kind": "tunnel", "url": ""})
            self.assertEqual(window.settings.relay_url, "")
            self.assertIs(window.runtime.settings, window.settings)
            window.runtime.event.emit({"kind": "tunnel", "url": ""})
            self.assertEqual(persist.call_count, 2)
        client = replace(window.settings, is_server=False, relay_url="wss://server-relay.trycloudflare.com")
        window.settings = client
        window.state.is_server = False
        window.runtime.event.emit({"kind": "tunnel", "url": ""})
        self.assertIs(window.settings, client)

    def test_active_settings_cancel_and_unchanged_save_are_noops(self):
        window = self.window
        original = window.settings
        window.bridge_running = window.relay_running = window.paused = True
        window.active_tunnel_url = "wss://test.trycloudflare.com"
        window.runtime.commands.clear()
        for accepted in (False, True):
            with self.subTest(accepted=accepted), patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
                patch("crd_bridge.live.confirm_action") as confirm, patch("crd_bridge.live.show_message_dialog") as notice, \
                patch.object(window, "_persist_settings") as persist, patch("crd_bridge.services.set_context_menu") as context:
                dialog.return_value.exec.return_value = accepted
                dialog.return_value.settings = replace(original)
                window._settings()
                dialog.assert_called_once_with(original, window)
                dialog.return_value.exec.assert_called_once()
                confirm.assert_not_called()
                notice.assert_not_called()
                persist.assert_not_called()
                context.assert_not_called()
                self.assertIs(window.settings, original)
                self.assertTrue(window.bridge_running and window.relay_running and window.paused)
                self.assertEqual(window.active_tunnel_url, "wss://test.trycloudflare.com")
                self.assertEqual(window.runtime.commands, [])

    def test_settings_can_remove_old_context_entries_without_changing_connection(self):
        window = self.window
        with patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, patch(
            "crd_bridge.services.remove_legacy_context_menu", return_value=("Nautilus", "Dolphin")
        ) as remove, patch.object(window, "_persist_settings") as persist:
            dialog.return_value.exec.return_value = True
            dialog.return_value.settings = window.settings
            dialog.return_value.remove_legacy_context = True
            window._settings()
        remove.assert_called_once_with()
        persist.assert_not_called()
        self.assertIn("Removed old Send to… entries", window.log_view.toPlainText())

    def test_runtime_setting_changes_confirm_only_after_save_and_decline_preserves_state(self):
        window = self.window
        original = window.settings
        window.relay_running = True
        window.runtime.commands.clear()
        changes = ({"device_name": "Renamed"}, {"is_server": False}, {"relay_url": "wss://relay.example"},
                   {"listen_ip": "0.0.0.0"}, {"relay_port": 8766}, {"session": "new-room"},
                   {"pairing_key": "synthetic-new-key"}, {"download_folder": str(self.root / "other")},
                   {"simultaneous_transfers": 4})
        for change in changes:
            with self.subTest(change=change), patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
                patch("crd_bridge.live.confirm_action", return_value=False) as confirm, \
                patch.object(window, "_persist_settings") as persist, patch("crd_bridge.services.set_context_menu") as context:
                order = []
                dialog.return_value.exec.side_effect = lambda: order.append("save") or True
                dialog.return_value.settings = replace(original, context_menu=True, **change)
                confirm.side_effect = lambda *args, **kwargs: order.append("confirm") or False
                window._settings()
                self.assertEqual(order, ["save", "confirm"])
                persist.assert_not_called()
                context.assert_not_called()
                self.assertIs(window.settings, original)
                self.assertTrue(window.relay_running)
                self.assertEqual(window.runtime.commands, [])

    def test_accepted_settings_save_configures_once_and_offline_save_needs_no_confirmation(self):
        window = self.window
        for active in (False, True):
            with self.subTest(active=active), patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
                patch("crd_bridge.live.confirm_action", return_value=True) as confirm, \
                patch.object(window, "_persist_settings", return_value=True) as persist:
                window.pending_operations.clear()
                window.bridge_running = active
                window.runtime.commands.clear()
                updated = replace(window.settings, relay_port=window.settings.relay_port + 1)
                order = []
                dialog.return_value.exec.side_effect = lambda: order.append("save") or True
                dialog.return_value.settings = updated
                confirm.side_effect = lambda *args, **kwargs: order.append("confirm") or True
                persist.side_effect = lambda value: order.append("persist") or True
                window._settings()
                self.assertEqual(order, ["save", "confirm", "persist"] if active else ["save", "persist"])
                self.assertEqual(confirm.call_count, int(active))
                persist.assert_called_once_with(updated)
                self.assertIs(window.settings, updated)
                self.assertEqual(window.runtime.commands, [("configure", (updated,))])

    def test_pending_connection_change_also_requires_confirmation(self):
        window = self.window
        window.runtime.commands.clear()
        for operation in ("start", "build", "join", "configure"):
            with self.subTest(operation=operation), patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
                patch("crd_bridge.live.confirm_action", return_value=False) as confirm, \
                patch.object(window, "_persist_settings") as persist:
                window.pending_operations = {operation}
                dialog.return_value.exec.return_value = True
                dialog.return_value.settings = replace(window.settings, relay_port=8766)
                window._settings()
                confirm.assert_called_once()
                persist.assert_not_called()
                self.assertEqual(window.runtime.commands, [])

    def test_packaged_build_registers_the_file_manager_action_with_its_own_executable(self):
        window = self.window
        with patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, patch("crd_bridge.live.sys.frozen", True, create=True), \
            patch.object(window, "_persist_settings", return_value=True), \
            patch("crd_bridge.services.set_context_menu", return_value=["PCManFM-Qt"]) as context:
            dialog.return_value.exec.return_value = True
            dialog.return_value.settings = replace(window.settings, context_menu=True)
            window._settings()
        self.assertEqual(context.call_args.args[1], [sys.executable])

    def test_context_menu_only_save_does_not_disconnect_and_failed_save_rolls_back(self):
        window = self.window
        original = window.settings
        window.bridge_running = window.relay_running = window.paused = True
        window.active_tunnel_url = "wss://test.trycloudflare.com"
        window.runtime.commands.clear()
        updated = replace(original, context_menu=True)
        for saved in (False, True):
            with self.subTest(saved=saved), patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
                patch("crd_bridge.live.confirm_action") as confirm, \
                patch.object(window, "_persist_settings", return_value=saved) as persist, \
                patch("crd_bridge.services.set_context_menu", return_value=["PCManFM-Qt"]) as context:
                dialog.return_value.exec.return_value = True
                dialog.return_value.settings = updated
                window._settings()
                confirm.assert_not_called()
                persist.assert_called_once_with(updated)
                self.assertEqual([call.args[0] for call in context.call_args_list], [True] if saved else [True, False])
                self.assertIs(window.settings, updated if saved else original)
                self.assertTrue(window.bridge_running and window.relay_running and window.paused)
                self.assertEqual(window.active_tunnel_url, "wss://test.trycloudflare.com")
                self.assertEqual(window.runtime.commands, [])
                self.assertEqual("Restart PCManFM-Qt" in window.log_view.toPlainText(), saved)

    def test_failed_connection_settings_save_does_not_configure(self):
        window = self.window
        original = window.settings
        window.bridge_running = True
        window.runtime.commands.clear()
        with patch("crd_bridge.settings_dialog.SettingsDialog") as dialog, \
            patch("crd_bridge.live.confirm_action", return_value=True), \
            patch.object(window, "_persist_settings", return_value=False):
            dialog.return_value.exec.return_value = True
            dialog.return_value.settings = replace(original, relay_port=8766)
            window._settings()
        self.assertIs(window.settings, original)
        self.assertTrue(window.bridge_running)
        self.assertEqual(window.runtime.commands, [])

    def test_header_theme_change_does_not_reconfigure_active_services(self):
        window = self.window
        window.bridge_running = window.relay_running = window.paused = True
        window.active_tunnel_url = "wss://test.trycloudflare.com"
        window.runtime.commands.clear()
        with patch.object(window, "_persist_settings", return_value=True), patch("crd_bridge.live.confirm_action") as confirm:
            window._change_theme("dark")
        confirm.assert_not_called()
        self.assertEqual(window.settings.theme, "dark")
        self.assertTrue(window.bridge_running and window.relay_running and window.paused)
        self.assertEqual(window.active_tunnel_url, "wss://test.trycloudflare.com")
        self.assertEqual(window.runtime.commands, [])

    def test_real_progress_and_failure_do_not_claim_success(self):
        window = self.window
        window.device_id = "a" * 32
        base = dict(kind="transfer", id="c" * 32, name="Folder", source_id="a" * 32,
                    source_name="Test host", target_id="b" * 32, target_name="Peer", total=1000,
                    done=500, speed=100, state="Transferring", error="")
        window._runtime_event(base)
        self.assertEqual(window.state.transfers[0].progress, 50)
        window._runtime_event(dict(base, state="Failed", error="Checksum mismatch"))
        self.assertEqual(len(window.state.transfers), 1)
        self.assertEqual(window.state.transfers[0].state, "Failed")
        window._render_transfers()
        self.assertEqual(window.table.item(0, 6).text(), "Failed")
        self.assertIn("Checksum mismatch", window.log_view.toPlainText())
        window._runtime_event(dict(base, source_id="b" * 32, source_name="Test host", target_id="a" * 32))
        window._render_transfers()
        self.assertEqual(window.table.item(0, 0).text(), "Receiving")

    def test_delete_transfer_requests_cleanup_and_removes_only_its_row(self):
        window = self.window
        window.device_id = "a" * 32
        event = dict(kind="transfer", id="c" * 32, name="Delivered.zip", source_id="b" * 32,
                     source_name="Peer", target_id="a" * 32, target_name="Test host", total=100,
                     done=100, speed=0, state="Completed", error="")
        window._runtime_event(event)
        with patch("crd_bridge.live.confirm_action", return_value=True):
            window._transfer_action(event["id"], "delete")
        self.assertEqual(window.runtime.commands[-1], ("delete", (event["id"],)))
        window._runtime_event({"kind": "transfer_deleted", "id": event["id"], "name": event["name"]})
        self.assertEqual(window.state.transfers, [])
        self.assertEqual(window.table.rowCount(), 0)

    def test_invitation_roundtrip_validation_and_auto_join(self):
        settings = BridgeSettings(device_name="Server", session="room", pairing_key="k" * 32)
        invite = connection_invite("peer.secret", settings, "wss://relay.example")
        self.assertEqual(parse_invite(invite)["code"], "peer.secret")
        for value in ("SMC1.invalid", "SMC1.e30=", "x" * 17000):
            with self.assertRaises(ValueError):
                parse_invite(value)
        with patch("crd_bridge.live.confirm_action", return_value=True), patch.object(self.window, "_persist_settings", return_value=True):
            self.window._join_invite(invite)
        operation, args = self.window.runtime.commands[-1]
        self.assertEqual(operation, "join")
        self.assertFalse(args[0].is_server)
        self.assertEqual(args[0].relay_url, "wss://relay.example")
        self.assertNotIn(settings.pairing_key, self.window.log_view.toPlainText())

    def test_server_generates_access_key_but_does_not_claim_connected(self):
        with patch.object(self.window, "_persist_settings", return_value=True):
            self.window._start_bridge()
        self.assertGreaterEqual(len(self.window.settings.pairing_key), 32)
        self.assertFalse(self.window.bridge_running)
        self.assertEqual(self.window.runtime.commands[-1][0], "start")
        self.window._runtime_event({"kind": "error", "operation": "start", "message": "Address in use"})
        self.assertFalse(self.window.bridge_running)

    def test_server_does_not_replace_a_missing_key_when_paired_devices_exist(self):
        self.window._runtime_event({"kind": "peers", "peers": [
            {"id": "a" * 32, "name": "Saved device", "platform": "Windows", "paired": True, "online": False},
        ]})
        self.window.settings = replace(self.window.settings, pairing_key="")
        self.window.runtime.commands.clear()
        with patch("crd_bridge.live.show_message_dialog") as warning, patch.object(self.window, "_persist_settings") as persist:
            self.window._start_bridge()
        warning.assert_called_once()
        persist.assert_not_called()
        self.assertEqual(self.window.runtime.commands, [])


class LiveEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_until(self, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            QTest.qWait(20)
        self.fail("Timed out waiting for the real bridge event")

    def test_two_real_windows_pair_and_transfer_nested_folder(self):
        windows = []
        with tempfile.TemporaryDirectory() as directory, patch("crd_bridge.live.confirm_action", return_value=True):
            root = Path(directory)
            try:
                server_settings = BridgeSettings(device_name="Same name", relay_port=0, pairing_key="k" * 32, download_folder=str(root / "server-in"))
                with patch("crd_bridge.desktop.load_settings", return_value=server_settings):
                    server = LiveBridge(root / "server", Runtime)
                windows.append(server)
                self.assertTrue(server.runtime.command("start").result(5))
                client_settings = BridgeSettings(device_name="Same name", is_server=False, relay_url=f"ws://127.0.0.1:{server.runtime.relay.port}", pairing_key="k" * 32, download_folder=str(root / "client-in"))
                with patch("crd_bridge.desktop.load_settings", return_value=client_settings):
                    client = LiveBridge(root / "client", Runtime)
                windows.append(client)
                self.assertTrue(client.runtime.command("start").result(5))
                self.wait_until(lambda: server.bridge_running and client.bridge_running and len(server.state.devices) == 1)
                invites = []
                server.runtime.event.connect(lambda event: invites.append(event["code"]) if event.get("kind") == "invite" else None)
                server._command("invite")
                self.wait_until(lambda: invites)
                client._command("pair", invites[0])
                self.wait_until(lambda: server.state.devices[0].paired and client.state.devices[0].paired)
                source = root / "Assets"
                (source / "nested").mkdir(parents=True)
                (source / "empty").mkdir()
                payload = bytes(range(256)) * 4097
                (source / "nested" / "data.bin").write_bytes(payload)
                server.selected.add(client.device_id)
                server._add_files([str(source)])
                server._send()
                self.wait_until(lambda: len(server.state.transfers) == 1 and server.state.transfers[0].state == "Completed", 30)
                self.wait_until(lambda: len(client.state.transfers) == 1 and client.state.transfers[0].state == "Completed")
                self.assertEqual((root / "client-in" / "Assets" / "nested" / "data.bin").read_bytes(), payload)
                self.assertTrue((root / "client-in" / "Assets" / "empty").is_dir())
                client._render_transfers()
                self.assertEqual(client.table.item(0, 0).text(), "Receiving")
                self.assertEqual(client.table.item(0, 6).text(), "Completed")
            finally:
                for window in reversed(windows):
                    window.close()
                    window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
