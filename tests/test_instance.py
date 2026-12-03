# SMCstylus CRD Bridge – tests for instance.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import tempfile
import unittest
import socket
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from crd_bridge.instance import Instance, _process_is_alive


class InstanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_windows_liveness_probe_never_calls_os_kill(self):
        # On Windows os.kill(pid, 0) terminates the process and raises SystemError.
        with patch("crd_bridge.instance.os.name", "nt"), \
                patch("crd_bridge.instance._windows_process_is_alive", return_value=True) as probe, \
                patch("crd_bridge.instance.os.kill", side_effect=AssertionError("os.kill must not be used on Windows")):
            self.assertTrue(_process_is_alive(1234))
        probe.assert_called_once_with(1234)

    def test_context_action_forwards_paths_to_one_profile_window(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Instance(Path(directory))
            second = Instance(Path(directory))
            received = []
            first.uploads.connect(received.append)
            try:
                self.assertTrue(first.primary)
                self.assertFalse(second.primary)
                paths = ["/tmp/a folder", '/tmp/file "quotes".txt']
                second.forward(paths)
                QTest.qWait(40)
                self.assertEqual(received, [paths])
                second.forward([])
                QTest.qWait(40)
                self.assertEqual(received[-1], [])
                socket = QLocalSocket()
                socket.connectToServer(first.name)
                self.assertTrue(socket.waitForConnected(500))
                socket.write(b'{"invalid":true}\n')
                socket.waitForBytesWritten(500)
                QTest.qWait(40)
                self.assertEqual(len(received), 2)
                socket.abort()
            finally:
                first.close()
                second.close()
                first.deleteLater()
                second.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()

    def test_dead_local_instance_lock_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            lock = profile / "application.lock"
            lock.write_text(f"999999\npython\n{socket.gethostname()}\nrandom\nunique\n", encoding="utf-8")
            with patch("crd_bridge.instance.os.kill", side_effect=ProcessLookupError):
                instance = Instance(profile)
            try:
                self.assertTrue(instance.primary)
            finally:
                instance.close()
