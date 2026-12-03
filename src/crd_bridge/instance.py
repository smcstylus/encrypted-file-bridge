# SMCstylus CRD Bridge – single instance per profile and upload forwarding.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import hashlib
import json
import os
import socket
from pathlib import Path

from PySide6.QtCore import QIODevice, QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def _windows_process_is_alive(pid: int) -> bool:
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return kernel32.GetLastError() == 5  # access denied: it exists; invalid parameter: it does not
    try:
        code = ctypes.c_ulong()
        return not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _process_is_alive(pid: int) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) is not a probe on Windows: it TERMINATES the process and raises SystemError.
        return _windows_process_is_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


class Instance(QObject):
    uploads = Signal(list)

    def __init__(self, profile: Path) -> None:
        super().__init__()
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.name = "smcstylus-" + hashlib.sha256(str(profile.resolve()).encode()).hexdigest()[:24]
        self.lock = QLockFile(str(profile / "application.lock"))
        self.lock.setStaleLockTime(0)
        self.primary = self.lock.tryLock(0)
        if not self.primary:
            pid, host, _application = self.lock.getLockInfo()
            if host == socket.gethostname() and isinstance(pid, int) and pid > 0 and not _process_is_alive(pid):
                self.lock.removeStaleLockFile()
                self.primary = self.lock.tryLock(0)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if self.primary:
            QLocalServer.removeServer(self.name)
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise OSError("Could not create the current-user application channel.")
            self.server.newConnection.connect(self._accept)

    def forward(self, paths: list[str]) -> None:
        data = json.dumps(paths).encode() + b"\n"
        if len(data) > 128 * 1024:
            raise ValueError("Too many selected paths for one upload action.")
        socket = QLocalSocket()
        socket.connectToServer(self.name, QIODevice.OpenModeFlag.WriteOnly)
        if not socket.waitForConnected(2000):
            raise OSError("The existing instance is starting or not responding. Try again shortly.")
        socket.write(data)
        while socket.bytesToWrite():
            if not socket.waitForBytesWritten(2000):
                raise OSError("Could not send the selected paths to the existing window.")
        socket.disconnectFromServer()

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.setReadBufferSize(128 * 1024 + 1)
            buffer = bytearray()

            def read(target=socket, pending=buffer):
                pending.extend(bytes(target.readAll()))
                if len(pending) > 128 * 1024:
                    target.abort()
                    return
                if b"\n" not in pending:
                    return
                try:
                    paths = json.loads(pending.split(b"\n", 1)[0])
                    if not isinstance(paths, list) or len(paths) > 1000 or not all(isinstance(p, str) and "\0" not in p for p in paths):
                        raise ValueError
                    self.uploads.emit(paths)
                except (ValueError, UnicodeError, RecursionError):
                    pass
                target.disconnectFromServer()

            socket.readyRead.connect(read)
            socket.disconnected.connect(socket.deleteLater)
            read()

    def close(self) -> None:
        self.server.close()
        if self.primary:
            self.lock.unlock()
