# SMCstylus CRD Bridge – tests for configuration.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import json
import os
import socket
import stat
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt

from crd_bridge.configuration import BridgeSettings, load_settings, save_settings


class ConfigurationTest(unittest.TestCase):
    def test_roundtrip_and_owner_only_file(self) -> None:
        settings = BridgeSettings(
            device_name="Test workstation",
            is_server=False,
            relay_url="wss://relay.example.test/bridge",
            listen_ip="::1",
            relay_port=9001,
            session="test-session",
            pairing_key="synthetic-test-key",
            download_folder="/test/downloads",
            simultaneous_transfers=8,
            context_menu=True,
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config" / "settings.json"
            save_settings(path, settings)
            self.assertEqual(load_settings(path, "Fallback"), settings)
            self.assertNotIn(settings.pairing_key, repr(settings))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_invalid_config_uses_safe_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            expected = BridgeSettings(device_name="Fallback")
            self.assertEqual(load_settings(path, "Fallback"), expected)
            for payload in ("{broken", "[]", '{"relay_port": true}', '{"is_server": "false"}'):
                with self.subTest(payload=payload):
                    path.write_text(payload)
                    self.assertEqual(load_settings(path, "Fallback"), expected)
            path.write_text(json.dumps({"device_name": "Existing", "is_server": False, "future_field": "ignored"}))
            self.assertEqual(load_settings(path, "Fallback"), BridgeSettings(device_name="Existing", is_server=False))

    def test_each_theme_roundtrips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            for theme in ("dark_matte", "dark", "blue", "blue_light"):
                with self.subTest(theme=theme):
                    settings = BridgeSettings(device_name="Workstation", theme=theme)
                    save_settings(path, settings)
                    self.assertEqual(load_settings(path, "Fallback"), settings)

    def test_missing_or_invalid_theme_preserves_other_valid_settings(self) -> None:
        payload = {"device_name": "Existing", "is_server": False, "relay_url": "wss://relay.example.test", "session": "existing-session"}
        expected = BridgeSettings(**payload, theme="blue")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps(payload))
            self.assertEqual(load_settings(path, "Fallback"), expected)
            for theme in ("unknown", "Blue", "", None, False, 1, [], {}):
                with self.subTest(theme=theme):
                    path.write_text(json.dumps(dict(payload, theme=theme)))
                    self.assertEqual(load_settings(path, "Fallback"), expected)

    def test_invalid_theme_cannot_overwrite_saved_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings = BridgeSettings(device_name="Original", theme="dark_matte")
            save_settings(path, settings)
            original = path.read_bytes()
            for theme in ("unknown", None, False, [], {}):
                with self.subTest(theme=theme), self.assertRaisesRegex(ValueError, "Theme must"):
                    save_settings(path, replace(settings, theme=theme))
                self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_rejects_invalid_values_before_writing(self) -> None:
        defaults = BridgeSettings(device_name="Workstation")
        cases = (
            {"device_name": " "},
            {"device_name": "x" * 129},
            {"device_name": "name\nnew line"},
            {"session": ""},
            {"session": "x" * 129},
            {"pairing_key": "x" * 1025},
            {"download_folder": " "},
            {"relay_url": "https://relay.example.test"},
            {"relay_url": "wss://"},
            {"relay_url": "wss://relay.example.test:99999"},
            {"relay_url": "wss://user:password@relay.example.test"},
            {"listen_ip": "localhost"},
            {"relay_port": 0},
            {"relay_port": 65536},
            {"relay_port": True},
            {"simultaneous_transfers": 0},
            {"simultaneous_transfers": 11},
            {"context_menu": "false"},
            {"keep_tunnel": "true"},
            {"start_at_login": "true"},
        )
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(defaults, **changes).validate()

    def test_failed_save_keeps_original_and_removes_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            save_settings(path, BridgeSettings(device_name="Original"))
            original = path.read_bytes()
            with patch("crd_bridge.configuration.os.replace", side_effect=OSError("Synthetic write failure")):
                with self.assertRaises(OSError):
                    save_settings(path, BridgeSettings(device_name="Replacement"))
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).iterdir()), [path])


@unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
class SettingsDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_cancel_and_save_do_not_mutate_original_settings(self) -> None:
        from PySide6.QtWidgets import QDialog, QLineEdit

        from crd_bridge.settings_dialog import SettingsDialog

        settings = BridgeSettings(device_name="Original", theme="blue_light")
        dialog = SettingsDialog(settings)
        dialog.name.setText("Cancelled name")
        dialog.reject()
        self.assertEqual(settings.device_name, "Original")
        self.assertEqual(dialog.settings.device_name, "Original")
        self.assertEqual(dialog.pairing_key.echoMode(), QLineEdit.EchoMode.Password)
        dialog.key_visibility.click()
        self.assertEqual(dialog.pairing_key.echoMode(), QLineEdit.EchoMode.Normal)
        self.assertEqual(dialog.key_visibility.text(), "Hide")
        dialog.key_visibility.click()
        self.assertEqual(dialog.pairing_key.echoMode(), QLineEdit.EchoMode.Password)
        self.assertEqual(dialog.key_visibility.text(), "Show")
        self.assertTrue(dialog.keep_tunnel.isChecked())
        self.assertFalse(dialog.start_at_login.isChecked())
        self.assertTrue(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertFalse(dialog.relay_url.isEnabled())
        self.assertTrue(dialog.test_port_button.isEnabled())
        dialog.server.setChecked(False)
        self.assertTrue(dialog.relay_url.isEnabled())
        self.assertFalse(dialog.test_port_button.isEnabled())
        dialog.server.setChecked(True)
        dialog.name.setText("Saved name")
        dialog.relay_url.setText("wss://relay.example.test")
        dialog.simultaneous_transfers.setValue(5)
        dialog.context_menu.setChecked(True)
        dialog._save()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.settings.device_name, "Saved name")
        self.assertEqual(dialog.settings.simultaneous_transfers, 5)
        self.assertTrue(dialog.settings.context_menu)
        self.assertTrue(dialog.settings.keep_tunnel)
        self.assertEqual(dialog.settings.theme, "blue_light")
        self.assertEqual(settings.device_name, "Original")
        dialog.deleteLater()
        self.app.processEvents()

    def test_port_test_reports_busy_and_available_without_reserving_it(self) -> None:
        from crd_bridge.settings_dialog import relay_port_status

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
            available, message = relay_port_status("127.0.0.1", port)
            self.assertFalse(available)
            self.assertIn("already in use", message)
        available, message = relay_port_status("127.0.0.1", port)
        self.assertTrue(available)
        self.assertIn("available right now", message)

    def test_invalid_save_stays_open_without_changing_settings(self) -> None:
        from PySide6.QtWidgets import QDialog

        from crd_bridge.settings_dialog import SettingsDialog

        dialog = SettingsDialog(BridgeSettings(device_name="Original"))
        dialog.relay_url.setText("https://relay.example.test")
        with patch("crd_bridge.settings_dialog.show_message_dialog") as warning:
            dialog._save()
        warning.assert_called_once()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(dialog.settings.relay_url, "")
        dialog.deleteLater()
        self.app.processEvents()
