# SMCstylus CRD Bridge – tests for drive.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import json
import tempfile
import unittest
from pathlib import Path

from crd_bridge.drive import DriveError, DriveGateway


class DriveGatewayTest(unittest.TestCase):
    def test_imports_only_a_valid_desktop_oauth_json_into_the_local_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "oauth.json"
            source.write_text(json.dumps({"installed": {
                "client_id": "client.apps.googleusercontent.com", "client_secret": "not-secret-on-desktop",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
            }}), encoding="utf-8")
            drive = DriveGateway(root / "profile")
            drive.configure(source)
            self.assertTrue(drive.configured)
            self.assertFalse(drive.connected)
            self.assertNotEqual(drive.client_path, source)
            self.assertEqual(json.loads(drive.client_path.read_text(encoding="utf-8"))["installed"]["client_id"], "client.apps.googleusercontent.com")

    def test_rejects_invalid_oauth_json(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.json"
            source.write_text("{}", encoding="utf-8")
            with self.assertRaises(DriveError):
                DriveGateway(Path(directory) / "profile").configure(source)

    def test_create_folder_rejects_unsafe_names_before_contacting_google(self):
        drive = DriveGateway(Path("/nonexistent-profile"))
        for name in ("", " ", "folder/name", "folder\\name", "line\nbreak", "x" * 129):
            with self.subTest(name=name), self.assertRaises(DriveError):
                drive.create_folder(name, "a" * 32)
