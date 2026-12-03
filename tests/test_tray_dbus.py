# SMCstylus CRD Bridge – tests for tray dbus.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

# Runs in a private session bus with a fake StatusNotifierWatcher, so the real panel is never touched.
CHILD = r'''
import sys
from PySide6.QtCore import ClassInfo, QCoreApplication, QEventLoop, QObject, QTimer, Slot
from PySide6.QtDBus import QDBusConnection
from PySide6.QtWidgets import QApplication, QMenu
from crd_bridge.live import _LinuxStatusNotifier

app = QApplication([])
bus = QDBusConnection.sessionBus()
NAME = "org.kde.StatusNotifierWatcher"


@ClassInfo(**{"D-Bus Interface": NAME})
class Watcher(QObject):
    calls = 0

    @Slot(str)
    def RegisterStatusNotifierItem(self, _item):
        Watcher.calls += 1


def pump(ms=300):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


watcher = Watcher()
assert bus.registerObject("/StatusNotifierWatcher", watcher, QDBusConnection.RegisterOption.ExportAllSlots)
assert bus.registerService(NAME)
notifier = _LinuxStatusNotifier(object(), QMenu())
assert notifier.registered and Watcher.calls == 1, (notifier.registered, Watcher.calls)

bus.unregisterService(NAME)  # the panel went away
pump()
assert not notifier.registered
bus.registerService(NAME)  # the panel came back with an empty watcher
pump()
assert notifier.registered and Watcher.calls == 2, (notifier.registered, Watcher.calls)
print("OK")
'''


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("dbus-run-session"), "needs Linux and dbus-run-session")
class TrayDbusTest(unittest.TestCase):
    def test_icon_registers_again_when_the_panel_watcher_restarts(self):
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        result = subprocess.run(["dbus-run-session", "--", sys.executable, "-c", CHILD], env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["OK"], result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
