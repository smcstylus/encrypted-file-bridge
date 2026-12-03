# SMCstylus CRD Bridge – live window wired to the relay, pairing, chat and tray.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import base64
import json
import os
import secrets
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import ClassInfo, QEvent, QObject, QPoint, Property, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QPainter
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget

if sys.platform.startswith("linux"):
    from PySide6.QtDBus import QDBusAbstractAdaptor, QDBusConnection, QDBusMessage, QDBusServiceWatcher

from .configuration import BridgeSettings
from .desktop import APP_NAME, AMBER, CYAN, GREEN, ICONS, MUTED, BridgeApp, FileList, confirm_action, current_color, svg_icon
from .model import Device, Transfer
from .runtime import Runtime
from .window_chrome import FramelessDialog, show_about_dialog, show_message_dialog


HELP_TEXT = """GETTING STARTED

1. Choose a clear Device name and Receiving folder in Connection settings.
2. Start bridge. The server creates a secure Relay access key the first time.
3. Pair each device before sending. A paired device remains trusted until you choose Forget device.

LAN (same router / local network)

1. On the server: Settings → Server + Client, Relay listen IP = 0.0.0.0, then Save and Start bridge.
2. Allow the selected relay port (default 8765) in the server firewall.
3. On the server: Pair devices → Copy LAN access key.
4. On the client: Settings → turn off Server + Client; set Public relay URL to ws://SERVER_LAN_IP:8765; use the same Session; paste the LAN access key; Save and Start bridge.
5. On the server: Pair devices → Generate invitation → Copy invitation.
6. On the client: Pair devices → paste the invitation → Connect and pair. Approve the request on the server.

INTERNET (different networks)

1. On the server, keep Relay listen IP at 127.0.0.1 and Start bridge.
2. Install Cloudflared, then Build relay / tunnel. This creates a public relay URL which is kept after Exit by default.
3. Pair devices → Generate invitation → Copy invitation.
4. On the other device, Pair devices → paste invitation → Connect and pair. The invitation supplies the relay details; approve the request on the server.
5. Destroy relay / tunnel when remote access is no longer needed.
• Cloudflare quick tunnels last only while Cloudflared runs. By default the app keeps its owned tunnel running after Exit and restores the URL after restart; uncheck Keep public tunnel running after Exit to stop it on close. Destroy relay / tunnel always stops it.

PAIRING AND TRUST

• Use only a fresh code copied by Generate invitation. It is secret, one-use and valid for 5 minutes.
• Do not paste the device ID as an invitation. A device-only LAN code works only after both devices are connected to the same relay.
• Forget device / Unpair removes trust and cancels its active transfers. Pair again with a new invitation.

CHAT

• Open chat selects any paired device that is online. Text messages are encrypted through the same paired-device channel as transfers and remain only in the current app session. Save uses UTF-8 text.
• Messages received while another conversation is selected are marked unread in the contact list, Open chat button and system tray; selecting that conversation marks them read.
• Chat is not a Signal/Double-Ratchet implementation and does not replace a secure messenger for sensitive conversations.

GOOGLE DRIVE — SETUP (OPTIONAL, SERVER ONLY)

You need a Google account for this server and a normal web browser. This is your own OAuth configuration: it is not shared with SMCstylus or other bridge users.

1. Open https://console.cloud.google.com/ and sign in with the Google account that will administer this server. Create a project, for example “SMCstylus CRD Bridge — My Server”.
2. Open APIs & Services → Library, search for “Google Drive API”, open it and choose Enable.
3. Open Google Auth Platform / OAuth consent screen. Choose External for a normal Gmail account (Internal only for a Workspace-only server); set an app name and support/developer email. While the app is in testing, add this server owner's Google account under Test users.
4. In Data Access / Scopes, add only https://www.googleapis.com/auth/drive.file. Do not add broad Drive, Drive readonly or metadata scopes.
5. In Clients / Credentials, create a client with Application type “Desktop app”. Name it, for example, “SMC CRD Bridge server”, then download its JSON. Keep this JSON private and outside the app project folder.
6. In this app, run server mode, press Connect Google Drive… and choose that JSON. The system browser opens: sign in to the Drive this server should use, approve access, then return to the app.
7. In Pair devices, explicitly enable Google Drive access for each relay device that may browse it. You may pre-approve a visible device before pairing; access becomes usable only after pairing creates its encrypted channel. It is off by default and the server owner can remove it at any time.

• The app creates/uses its dedicated “SMCstylus CRD Bridge” Drive folder and requests drive.file, not unrestricted Drive access.
• The server may upload files/folders or create folders directly inside that dedicated Drive folder. Clients can only search their explicitly allowed server folder and delete their own uploads.
• The OAuth JSON and refresh token stay only in the local server profile. They are never sent to paired clients, the relay, source control or the Windows executable.
• Disconnect Google Drive removes the local token; it does not delete cloud files. You can revoke this app at https://myaccount.google.com/permissions.
• If the browser cannot return to the app, permit the local loopback address 127.0.0.1. Use a Desktop OAuth client, not a Web client or service account.

SENDING FILES AND FOLDERS

1. Select one or more paired online devices.
2. Drag files/folders into Files ready, or use Add files / Add folder.
3. Untick files you do not want (Files ready starts with all ticked), then press Send. Only ticked files are sent, and they leave the list once the queue is safely stored. The trash button removes the ticked files from the list without touching them on disk.
4. Completed means the receiving device verified the data and published it without overwriting an existing user file.
• Keep source files stable while they are preparing or transferring. Close archive editors, downloads, sync clients and applications that rewrite the source.
• Per-transfer Pause/Resume, Start/Retry and Cancel are available in the transfer row. Cancel keeps the source and removes only this transfer's partial received data.
• Global Pause pauses all transfers without forgetting an individual manual pause.
• Any number of files can be queued: they are sent in order, as many at a time as Simultaneous transfers allows. In Transfers, tick rows (or Select all, which follows the current filter) and use Delete selected; Delete completed clears everything already delivered.

SERVER AND RELAY CONTROLS

• Start bridge connects this device. Stop bridge disconnects this device; a server relay/tunnel may continue for other devices.
• Build relay / tunnel exposes only the authenticated relay, not a file share. File names and contents remain encrypted between paired devices.
• Destroy relay / tunnel stops this application's own relay and Cloudflared process; connected devices disconnect and unfinished jobs remain queued.
• Copy tunnel URL copies the current public relay URL. Copy log copies the screen log; Clear screen log does not remove transfers.

SETTINGS

• Changing relay, session, key, device mode, transfer limit or receiving folder while connected asks to disconnect safely. Start again afterwards; rebuild a public tunnel if needed. Test port only checks the current moment; Start bridge reserves it.
• The relay access key and invitation are secrets. Share them privately, never in public chat or screenshots.
• The four themes alter appearance only. Start SMCstylus CRD Bridge when I sign in creates/removes only this user's startup entry. Minimize or close sends the app to the system tray when the desktop supports it; use tray Exit to close the app fully.

TROUBLESHOOTING

• Invalid pairing invitation: copy the whole latest invitation, generate another if it is older than 5 minutes, and make sure both devices are connected to the same relay for a LAN-only code.
• Cannot connect: check server IP/URL, port, Session, relay access key and server firewall. Do not use 127.0.0.1 as the client URL; it means the client itself.
• Port already in use: stop the old relay or select another free relay port, then update LAN clients.
• File changed while opening/reading: close the program, antivirus/sync task or download still touching it, then add the file again and resend.
• Recipient offline: leave the transfer queued or start/retry it after the paired device reconnects.
• Cloudflared failed: install it from the relay controls, then build the tunnel again. A local LAN relay works without Cloudflared.

LIMITS AND SAFETY

• Pairing is not global discovery like RustDesk: every device must reach the same LAN relay or public tunnel.
• The server's Pair devices list remembers devices seen through its relay. Ban disconnects that device ID and rejects it on reconnect; keep the relay key private because a new device profile receives a new ID.
• Up to 128 connected devices and 1–10 simultaneous transfers. The send queue holds up to 10,000 unfinished transfers (finished ones do not count) and a device accepts up to 256 incoming transfers at once.
• A folder has at most 10,000 entries and transfer metadata must fit 508 KiB. Send very large folder trees as smaller subfolders.
• A forced crash while a folder is being finally published can require manual recovery of its partial data. Do not delete partial data while a transfer is active.
"""


def _launch_command() -> list[str]:
    return [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "crd_bridge"]


STATUS_NOTIFIER_WATCHER = "org.kde.StatusNotifierWatcher"

if sys.platform.startswith("linux"):
    @ClassInfo(**{"D-Bus Interface": "org.kde.StatusNotifierItem"})
    class _StatusNotifierAdaptor(QDBusAbstractAdaptor):
        """Use LXQt/KDE's modern tray protocol when XEmbed is not available."""

        NewTitle = Signal()
        NewStatus = Signal(str)
        NewIcon = Signal()

        def __init__(self, notifier) -> None:  # noqa: ANN001
            super().__init__(notifier)
            self.notifier = notifier

        @Property(str)
        def Category(self) -> str:
            return "ApplicationStatus"

        @Property(str)
        def Id(self) -> str:
            return "smcstylus-crd-bridge"

        @Property(str)
        def Title(self) -> str:
            return self.notifier.title

        @Property(str)
        def Status(self) -> str:
            return "Active"

        @Property(str)
        def IconName(self) -> str:
            return "smcstylus-crd-bridge"

        @Property(str)
        def IconThemePath(self) -> str:
            return str(self.notifier.icon_dir)

        @Property(bool)
        def ItemIsMenu(self) -> bool:
            return False

        @Slot(int, int)
        def Activate(self, _x: int, _y: int) -> None:
            self.notifier.owner._show_from_tray()

        @Slot(int, int)
        def SecondaryActivate(self, _x: int, _y: int) -> None:
            self.notifier.owner._show_from_tray()

        @Slot(int, int)
        def ContextMenu(self, x: int, y: int) -> None:
            self.notifier.menu.popup(QPoint(x, y))


    class _LinuxStatusNotifier(QObject):
        """Small StatusNotifierItem bridge for panels that no longer expose XEmbed."""

        def __init__(self, owner, menu: QMenu) -> None:  # noqa: ANN001
            super().__init__()
            self.owner = owner
            self.menu = menu
            self.title = APP_NAME
            self.icon_dir = ICONS
            self.registered = False
            self.bus = QDBusConnection.sessionBus()
            self.service = f"org.smcstylus.CRDBridge.p{os.getpid()}"
            self.adaptor = _StatusNotifierAdaptor(self)
            if not self.bus.registerService(self.service) or not self.bus.registerObject(
                "/StatusNotifierItem", self, QDBusConnection.RegisterOption.ExportAdaptors
            ):
                self._remove()
                raise RuntimeError("StatusNotifier registration failed")
            if not self._register():
                self._remove()
                raise RuntimeError("StatusNotifier watcher is unavailable")
            # The panel owns the watcher: when it restarts, the new watcher knows no items and our icon
            # vanishes while the hidden window keeps running, so register again whenever it reappears.
            self._watcher = QDBusServiceWatcher(
                STATUS_NOTIFIER_WATCHER, self.bus, QDBusServiceWatcher.WatchModeFlag.WatchForOwnerChange, self)
            self._watcher.serviceOwnerChanged.connect(self._watcher_changed)

        def _register(self) -> bool:
            message = QDBusMessage.createMethodCall(
                STATUS_NOTIFIER_WATCHER, "/StatusNotifierWatcher", STATUS_NOTIFIER_WATCHER, "RegisterStatusNotifierItem",
            )
            message << "/StatusNotifierItem"
            self.registered = self.bus.call(message).type() != QDBusMessage.MessageType.ErrorMessage
            return self.registered

        def _watcher_changed(self, _service: str, _old_owner: str, new_owner: str) -> None:
            self.registered = False
            if new_owner:
                self._register_soon(5)

        def _register_soon(self, attempts: int) -> None:
            # The new owner may not export its interface for a moment after taking the name.
            if not self._register() and attempts > 1:
                QTimer.singleShot(1000, self, lambda: self._register_soon(attempts - 1))

        def setToolTip(self, title: str) -> None:
            self.title = title
            self.adaptor.NewTitle.emit()

        def hide(self) -> None:
            self._remove()

        def _remove(self) -> None:
            self.bus.unregisterObject("/StatusNotifierItem")
            self.bus.unregisterService(self.service)


def connection_invite(code: str, settings: BridgeSettings, url: str) -> str:
    data = {"url": url, "session": settings.session, "key": settings.pairing_key, "code": code}
    return "SMC1." + base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()


def parse_invite(value: str) -> dict | None:
    if len(value) > 16384:
        raise ValueError("The invitation is too long.")
    if not value.startswith("SMC1."):
        return None
    try:
        data = json.loads(base64.b64decode(value[5:], altchars=b"-_", validate=True))
        if not isinstance(data, dict) or set(data) != {"url", "session", "key", "code"}:
            raise ValueError
        if not all(isinstance(item, str) and 0 < len(item) <= 4096 for item in data.values()):
            raise ValueError
        BridgeSettings(device_name="Validation", relay_url=data["url"], session=data["session"], pairing_key=data["key"]).validate()
        return data
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("Invalid connection invitation.") from None


class LiveBridge(BridgeApp):
    """Use the accepted screen with live services; fixtures remain in --demo."""

    def __init__(self, data_dir: Path, runtime_factory=Runtime) -> None:
        self.live_ready = False
        self.runtime = None
        self.device_id = ""
        self.pending_operations: set[str] = set()
        self.pair_dialog = None
        self.chat_dialog = None
        self.chat_messages: list[tuple[str, str, str, bool]] = []
        self.chat_unread: dict[str, int] = {}
        self.drive_configured = False
        self.drive_connected = False
        self.drive_servers: dict[str, bool] = {}
        self.drive_dialog = None
        self.drive_items: list[dict] = []
        self.closing = False
        self.tray = None
        self.tray_toggle: QAction | None = None
        self.tray_menu: QMenu | None = None
        self.tray_exit_requested = False
        super().__init__()
        self.state.devices.clear()
        self.state.transfers.clear()
        self.selected.clear()
        self.file_list.clear()
        self.events.clear()
        self.log_view.clear()
        self.topology.set_devices([], set())
        self.mode_badge.setText("ENCRYPTED")
        self.mode_badge.setToolTip("End-to-end encrypted transfers between paired devices")
        self.service_note.setText("Pair a device before sending. Only trusted devices may deliver files.")
        self.recipient_hint.setText("Start the bridge, then pair devices to send files and folders.")
        self.transfer_filter.addItem("Failed")
        pair_button = QPushButton("Pair devices…")
        pair_button.setObjectName("accentButton")
        pair_button.clicked.connect(self._pair_devices)
        self.service_note.parentWidget().layout().insertWidget(3, pair_button)
        self.chat_button = QPushButton("Open chat")
        self.chat_button.setObjectName("sideButton")
        self.chat_button.setIcon(svg_icon("chat-3-line.svg", "#b9d3ee", 20))
        self.chat_button.clicked.connect(self._show_chat)
        self.service_note.parentWidget().layout().insertWidget(4, self.chat_button)
        self.drive_button = QPushButton("Connect Google Drive…")
        self.drive_button.setObjectName("sideButton")
        self.drive_button.clicked.connect(self._connect_drive)
        self.service_note.parentWidget().layout().insertWidget(5, self.drive_button)
        self.drive_note = QLabel("Google Drive · not configured on this server")
        self.drive_note.setObjectName("muted")
        self.drive_note.setWordWrap(True)
        self.service_note.parentWidget().layout().insertWidget(6, self.drive_note)
        self.drive_browser_button = QPushButton("Browse Google Drive")
        self.drive_browser_button.setObjectName("sideButton")
        self.drive_browser_button.setIcon(svg_icon("folder-open-line.svg", "#b9d3ee", 20))
        self.drive_browser_button.clicked.connect(self._show_drive_browser)
        self.service_note.parentWidget().layout().insertWidget(7, self.drive_browser_button)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(150)
        self.refresh_timer.timeout.connect(self._render_transfers)
        self.live_ready = True
        self.runtime = runtime_factory(self.settings, data_dir)
        self.runtime.event.connect(self._runtime_event)
        self._install_tray()
        # Signals emitted during worker startup must still reach the new window.
        self.runtime.command("initialize")
        self._refresh_controls()
        self._refresh_file_count()
        self._render_transfers()
        self._log("Ready. Real file/folder transfers require a connected, paired device.")

    def _install_tray(self) -> None:
        menu = self._create_tray_menu()
        if self._install_linux_status_notifier(menu):
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._retry_tray_when_panel_appears()
            return
        tray = self.tray = QSystemTrayIcon(self.windowIcon(), self)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: self._show_from_tray() if reason in {
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick,
        } else None)
        tray.show()
        self._update_chat_notifications()
        QApplication.instance().setQuitOnLastWindowClosed(False)

    def _create_tray_menu(self) -> QMenu:
        menu = QMenu(self)
        open_action = menu.addAction("Open")
        open_action.triggered.connect(self._show_from_tray)
        self.tray_chat_action = menu.addAction("Open chat")
        self.tray_chat_action.triggered.connect(self._show_chat)
        upload_action = menu.addAction("Add files…")
        upload_action.triggered.connect(self._add_files_from_tray)
        self.tray_toggle = menu.addAction("Start bridge")
        self.tray_toggle.triggered.connect(self._toggle_bridge_from_tray)
        menu.addSeparator()
        exit_action = menu.addAction("Exit")
        exit_action.triggered.connect(self._exit_from_tray)
        self.tray_menu = menu
        return menu

    def _unread_chat_count(self) -> int:
        return sum(self.chat_unread.values())

    def _tray_icon(self, unread: int) -> QIcon:
        icon = self.windowIcon()
        if not unread:
            return icon
        pixmap = icon.pixmap(32, 32)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#ffffff"))
        painter.setBrush(QColor("#ff5b62"))
        painter.drawEllipse(20, 20, 11, 11)
        painter.end()
        return QIcon(pixmap)

    def _update_chat_notifications(self, notify: bool = False, name: str = "") -> None:
        unread = self._unread_chat_count()
        suffix = f" · {unread} unread chat message{'s' if unread != 1 else ''}" if unread else ""
        self.chat_button.setText("Open chat" + (f" · {unread}" if unread else ""))
        self.chat_button.setToolTip("Open encrypted chat" + suffix)
        if hasattr(self, "tray_chat_action"):
            self.tray_chat_action.setText("Open chat" + (f" ({unread} unread)" if unread else ""))
        if self.tray is not None:
            self.tray.setToolTip(APP_NAME + suffix)
            if hasattr(self.tray, "showMessage"):
                self.tray.setIcon(self._tray_icon(unread))
                if notify and unread:
                    self.tray.showMessage(APP_NAME, f"New message from {name or 'paired device'}", QSystemTrayIcon.MessageIcon.Information, 5000)

    def _mark_chat_read(self, peer_id: str | None) -> None:
        if peer_id and self.chat_unread.pop(peer_id, None) is not None:
            self._update_chat_notifications()
            self._refresh_chat_devices()

    def _retry_tray_when_panel_appears(self) -> None:
        # At sign-in the app can start before the panel; without this it would never get an icon.
        if not sys.platform.startswith("linux") or QGuiApplication.platformName() != "xcb":
            return
        self._panel_watcher = QDBusServiceWatcher(
            STATUS_NOTIFIER_WATCHER, QDBusConnection.sessionBus(), QDBusServiceWatcher.WatchModeFlag.WatchForRegistration, self)
        self._panel_watcher.serviceRegistered.connect(self._panel_appeared)

    def _panel_appeared(self, _service: str) -> None:
        if self.tray is None and not self.closing:
            QTimer.singleShot(1000, self, lambda: self.tray is None and self._install_linux_status_notifier(self.tray_menu))

    def _tray_usable(self) -> bool:
        """Hide-to-tray only while an icon is really shown, else the running app becomes invisible."""
        return self.tray is not None and getattr(self.tray, "registered", True)

    def _install_linux_status_notifier(self, menu: QMenu) -> bool:
        if not sys.platform.startswith("linux") or QGuiApplication.platformName() != "xcb":
            return False
        try:
            self.tray = _LinuxStatusNotifier(self, menu)
        except RuntimeError:
            return False
        self._update_chat_notifications()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        return True

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _add_files_from_tray(self) -> None:
        self._show_from_tray()
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose files to send", options=QFileDialog.Option.DontUseNativeDialog)
        if paths:
            self._add_files(paths)

    def _toggle_bridge_from_tray(self) -> None:
        self._stop_bridge() if self.bridge_running else self._start_bridge()

    def _exit_from_tray(self) -> None:
        self.tray_exit_requested = True
        self.close()
        if self.closing:
            QApplication.instance().quit()

    def _command(self, operation: str, *args) -> None:
        if self.runtime is None:
            return
        self.pending_operations.add(operation)
        self.runtime.command(operation, *args)
        self._refresh_controls()

    def _runtime_event(self, event: dict) -> None:
        if self.closing:
            return
        kind = event.get("kind")
        if kind == "identity":
            self.device_id = event["id"]
        elif kind == "status":
            self.bridge_running = bool(event.get("connected"))
        elif kind == "paused":
            self.paused = bool(event["paused"])
            self._render_transfers()
        elif kind == "relay":
            self.relay_running = bool(event.get("running"))
        elif kind == "installed":
            self.cloudflared_ready = bool(event.get("available"))
        elif kind == "tunnel":
            self.active_tunnel_url = event.get("url", "")
            # A server's saved relay URL mirrors its own tunnel, so Settings never shows a stale one.
            if self.state.is_server and self.settings.relay_url != self.active_tunnel_url:
                updated = replace(self.settings, relay_url=self.active_tunnel_url)
                if self._persist_settings(updated):
                    self.settings = self.runtime.settings = updated
        elif kind == "drive":
            self.drive_configured = bool(event.get("configured"))
            self.drive_connected = bool(event.get("connected"))
        elif kind == "drive_access":
            self.drive_servers[event["peer_id"]] = bool(event["allowed"])
        elif kind == "drive_results":
            self.drive_items = event["items"]
            self._render_drive_items()
        elif kind == "drive_deleted":
            self.drive_items = [item for item in self.drive_items if item["id"] != event["id"]]
            self._render_drive_items()
        elif kind == "drive_uploaded":
            self.drive_items.insert(0, event["item"])
            self._render_drive_items()
        elif kind == "peers":
            peers = event.get("peers", [])
            self.state.devices = [Device(p["name"], p["platform"], p.get("online", True), p["id"], p.get("paired", False), p.get("drive_access", False), p.get("blocked", False)) for p in peers]
            allowed = {d.device_id for d in self.state.devices if d.online and d.paired}
            self.selected.intersection_update(allowed)
            self.topology.set_devices(self.state.devices, self.selected)
            self.recipient_hint.setText(f"{len(peers)} devices · Only paired devices can exchange files and folders.")
            self._refresh_chat_devices()
            self._refresh_pair_devices()
        elif kind == "chat":
            self.chat_messages.append((event["peer_id"], event["name"], event["text"], bool(event.get("outgoing"))))
            del self.chat_messages[:-200]
            peer_id = event["peer_id"]
            visible_peer = self._chat_peer_id() if self.chat_dialog is not None and self.chat_dialog.isVisible() else None
            if not event.get("outgoing") and peer_id != visible_peer:
                self.chat_unread[peer_id] = self.chat_unread.get(peer_id, 0) + 1
                self._update_chat_notifications(notify=True, name=event["name"])
                self._refresh_chat_devices()
            self._render_chat()
        elif kind == "pair_request":
            accepted = confirm_action(self, "Pair this device?",
                f"{event.get('name', 'Device')} wants to pair.\nDevice ID: {event['peer_id']}\n\n"
                "Allow this device to send files into your receiving folder? Only approve a device you recognize.",
                "Pair device", destructive=False)
            self._command("approve", event["request_id"], accepted)
        elif kind == "invite":
            if self.pair_dialog is not None:
                url = self.active_tunnel_url if self.state.is_server else self.settings.relay_url
                code = connection_invite(event["code"], self.settings, url) if url else event["code"]
                self.invite_text.setText(code)
                self.invite_text.setCursorPosition(0)
        elif kind == "transfer":
            total, done = max(0, event.get("total", 0)), max(0, event.get("done", 0))
            speed = max(0, event.get("speed", 0))
            state = event["state"]
            progress = 100 if state == "Completed" else min(99, int(done * 100 / total)) if total else 0
            source = self.state.device_name if event["source_id"] == self.device_id else event.get("source_name", event["source_id"])
            target = self.state.device_name if event["target_id"] == self.device_id else event.get("target_name", event["target_id"])
            seconds = int((total - min(done, total)) / speed) if speed else 0
            transfer = Transfer(event["name"], source, (target,), state, progress, FileList._format_size(total),
                                FileList._format_size(int(speed)) + "/s" if speed else "—",
                                f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}" if speed else "—", event["id"],
                                receiving=event["source_id"] != self.device_id, kind=event.get("item_kind", "file"))
            previous = next((i for i, item in enumerate(self.state.transfers) if item.transfer_id == transfer.transfer_id), None)
            old = self.state.transfers[previous] if previous is not None else None
            if previous is None:
                self.state.transfers.append(transfer)
            else:
                self.state.transfers[previous] = transfer
            if old is None or old.state != state:
                self._log(f"{transfer.file_name}: {state}" + (f" · {event['error']}" if event.get("error") else ""))
                if state in {"Completed", "Failed", "Cancelled"}:
                    self.events.insertItem(0, f"{state}: {transfer.file_name}")
                    while self.events.count() > 100:
                        self.events.takeItem(self.events.count() - 1)
            if not self.refresh_timer.isActive():
                self.refresh_timer.start()
            return
        elif kind == "transfers_deleted":
            gone = set(event["ids"])
            self.state.transfers = [transfer for transfer in self.state.transfers if transfer.transfer_id not in gone]
            self._render_transfers()
            self._log(f"Removed {len(gone)} transfers from transfer history.")
        elif kind == "transfer_deleted":
            self.state.transfers = [transfer for transfer in self.state.transfers if transfer.transfer_id != event["id"]]
            self._render_transfers()
            self._log(f"{event['name']}: removed from transfer history.")
        elif kind == "log":
            self._log(event["message"])
        elif kind == "error":
            self._log(f"{event['operation']}: {event['message']}")
            self.activity_tabs.setCurrentIndex(1)
        elif kind == "operation_done":
            self.pending_operations.discard(event["operation"])
        elif kind == "queued":
            self.file_list.remove_paths(set(event["paths"]))
        elif kind in {"paired", "revoked"}:
            self._log("Device pairing saved." if kind == "paired" else "Device pairing removed.")
        self._refresh_controls()

    def _show_chat(self) -> None:
        if self.chat_dialog is not None:
            self.chat_dialog.showNormal()
            self.chat_dialog.raise_()
            self.chat_dialog.activateWindow()
            return
        dialog = self.chat_dialog = FramelessDialog(f"{APP_NAME} — Chat", self)
        dialog.resize(820, 540)
        layout = dialog.content_layout
        layout.setContentsMargins(14, 14, 14, 16)
        layout = QHBoxLayout()
        dialog.content_layout.addLayout(layout)
        contacts = QVBoxLayout()
        contacts.addWidget(QLabel("Chats"))
        self.chat_devices = QListWidget()
        self.chat_devices.setObjectName("chatDevices")
        self.chat_devices.setAccessibleName("Paired devices")
        self.chat_devices.setMinimumWidth(240)
        self.chat_devices.setMaximumWidth(280)
        self.chat_devices.currentItemChanged.connect(lambda *_args: self._chat_selection_changed())
        contacts.addWidget(self.chat_devices, 1)
        layout.addLayout(contacts)
        conversation = QVBoxLayout()
        title_row = QHBoxLayout()
        self.chat_title = QLabel("Select a paired device")
        self.chat_title.setObjectName("subsectionTitle")
        self.chat_title.setTextFormat(Qt.TextFormat.PlainText)
        title_row.addWidget(self.chat_title)
        title_row.addStretch()
        save = QToolButton()
        save.setObjectName("transferAction")
        save.setIcon(svg_icon("save-3-line.svg", "#b9d3ee", 18))
        save.setToolTip("Save this chat as UTF-8 text")
        save.setAccessibleName("Save chat")
        save.setFixedSize(34, 34)
        save.clicked.connect(self._save_chat)
        title_row.addWidget(save)
        conversation.addLayout(title_row)
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("chatHistory")
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_feed = QWidget()
        self.chat_feed_layout = QVBoxLayout(self.chat_feed)
        self.chat_feed_layout.setContentsMargins(12, 12, 12, 12)
        self.chat_feed_layout.setSpacing(8)
        self.chat_feed_layout.addStretch()
        self.chat_scroll.setWidget(self.chat_feed)
        conversation.addWidget(self.chat_scroll, 1)
        compose = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setMaxLength(4096)
        self.chat_input.setPlaceholderText("Write a message…")
        self.chat_input.returnPressed.connect(self._send_chat)
        compose.addWidget(self.chat_input, 1)
        self.chat_send = QPushButton("Send")
        self.chat_send.setObjectName("primaryButton")
        self.chat_send.clicked.connect(self._send_chat)
        compose.addWidget(self.chat_send)
        conversation.addLayout(compose)
        layout.addLayout(conversation, 1)
        dialog.finished.connect(lambda _result: setattr(self, "chat_dialog", None))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._refresh_chat_devices()
        self._mark_chat_read(self._chat_peer_id())
        self._render_chat()
        dialog.show()

    def _chat_selection_changed(self) -> None:
        self._mark_chat_read(self._chat_peer_id())
        self._refresh_chat_send()
        self._render_chat()

    def _connect_drive(self) -> None:
        if not self.settings.is_server:
            return
        if self.drive_connected:
            if confirm_action(self, "Disconnect Google Drive?", "Disconnect this server's local Google Drive token? Drive files are not deleted.", "Disconnect"):
                self._command("drive_disconnect")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose OAuth Desktop JSON", "", "JSON files (*.json)")
        if path:
            self._command("drive_connect", path)

    def _show_drive_browser(self) -> None:
        if self.drive_dialog is not None:
            self.drive_dialog.showNormal()
            self.drive_dialog.raise_()
            return
        dialog = self.drive_dialog = FramelessDialog(f"{APP_NAME} — Google Drive", self)
        dialog.resize(760, 540)
        layout = dialog.content_layout
        self.drive_target = QComboBox()
        if self.settings.is_server and self.drive_connected:
            self.drive_target.addItem("This server's Google Drive", "")
        for peer_id, allowed in self.drive_servers.items():
            if allowed:
                device = next((item for item in self.state.devices if item.device_id == peer_id), None)
                self.drive_target.addItem(f"{device.name if device else peer_id} · server Drive", peer_id)
        self.drive_target.currentIndexChanged.connect(lambda _index: self._search_drive())
        layout.addWidget(self.drive_target)
        query_row = QHBoxLayout()
        self.drive_query = QLineEdit()
        self.drive_query.setPlaceholderText("Search only in the Bridge Google Drive folder")
        self.drive_query.returnPressed.connect(self._search_drive)
        query_row.addWidget(self.drive_query, 1)
        search = QPushButton("Search")
        search.setObjectName("primaryButton")
        search.clicked.connect(self._search_drive)
        query_row.addWidget(search)
        layout.addLayout(query_row)
        self.drive_results = QListWidget()
        self.drive_results.setObjectName("fileList")
        layout.addWidget(self.drive_results, 1)
        actions = QHBoxLayout()
        if self.settings.is_server:
            upload_file = QPushButton("Upload file…")
            upload_file.setIcon(svg_icon("upload-cloud-line.svg", "#b9d3ee", 18))
            upload_file.clicked.connect(self._upload_drive_file)
            actions.addWidget(upload_file)
            upload_folder = QPushButton("Upload folder…")
            upload_folder.setIcon(svg_icon("folder-open-line.svg", "#b9d3ee", 18))
            upload_folder.clicked.connect(self._upload_drive_folder)
            actions.addWidget(upload_folder)
            self.drive_folder_name = QLineEdit()
            self.drive_folder_name.setMaxLength(128)
            self.drive_folder_name.setPlaceholderText("New folder name")
            self.drive_folder_name.returnPressed.connect(self._create_drive_folder)
            actions.addWidget(self.drive_folder_name, 1)
            create_folder = QPushButton("Create folder")
            create_folder.setIcon(svg_icon("folder-add-line.svg", "#b9d3ee", 18))
            create_folder.clicked.connect(self._create_drive_folder)
            actions.addWidget(create_folder)
        delete = QPushButton("Delete selected")
        delete.setObjectName("dangerButton")
        delete.clicked.connect(self._delete_drive_item)
        actions.addWidget(delete)
        layout.addLayout(actions)
        dialog.finished.connect(lambda _result: setattr(self, "drive_dialog", None))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        self._search_drive()

    def _search_drive(self) -> None:
        if self.drive_dialog is not None and self.drive_target.currentData() is not None:
            self._command("drive_search", self.drive_target.currentData(), self.drive_query.text())

    def _render_drive_items(self) -> None:
        if self.drive_dialog is None:
            return
        self.drive_results.clear()
        for item in self.drive_items:
            kind = "Folder" if item.get("folder") else FileList._format_size(item.get("size", 0))
            row = QListWidgetItem(f"{'▣' if item.get('folder') else '□'}  {item['name']}\n    {kind} · owner {item.get('owner', 'server')[:12]}")
            row.setData(Qt.ItemDataRole.UserRole, item)
            self.drive_results.addItem(row)

    def _upload_drive_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose file to upload to Google Drive")
        if path:
            self._command("drive_upload", path)

    def _upload_drive_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose folder to upload to Google Drive")
        if path:
            self._command("drive_upload", path)

    def _create_drive_folder(self) -> None:
        name = self.drive_folder_name.text().strip() if self.drive_dialog is not None else ""
        if name:
            self.drive_folder_name.clear()
            self._command("drive_create_folder", name)

    def _delete_drive_item(self) -> None:
        item = self.drive_results.currentItem() if self.drive_dialog is not None else None
        if item is None:
            return
        record = item.data(Qt.ItemDataRole.UserRole)
        if confirm_action(self, "Delete Drive item?", "Delete the selected item from the Bridge Google Drive folder? A client can delete only its own uploads.", "Delete"):
            self._command("drive_delete", self.drive_target.currentData(), record["id"])

    def _refresh_chat_devices(self) -> None:
        if self.chat_dialog is None:
            return
        selected = self._chat_peer_id()
        self.chat_devices.blockSignals(True)
        self.chat_devices.clear()
        for device in self.state.devices:
            if device.paired:
                status = "● Online" if device.online else "○ Offline"
                unread = self.chat_unread.get(device.device_id, 0)
                notice = f" · {unread} new" if unread else ""
                item = QListWidgetItem(f"{device.name}{notice}\n{status} · {device.platform}")
                item.setData(Qt.ItemDataRole.UserRole, device.device_id)
                self.chat_devices.addItem(item)
        for row in range(self.chat_devices.count()):
            if self.chat_devices.item(row).data(Qt.ItemDataRole.UserRole) == selected:
                self.chat_devices.setCurrentRow(row)
                break
        else:
            for row in range(self.chat_devices.count()):
                peer_id = self.chat_devices.item(row).data(Qt.ItemDataRole.UserRole)
                if next((device.online for device in self.state.devices if device.device_id == peer_id), False):
                    self.chat_devices.setCurrentRow(row)
                    break
        self.chat_devices.blockSignals(False)
        self._refresh_chat_send()
        self._render_chat()

    def _chat_peer_id(self) -> str | None:
        item = self.chat_devices.currentItem() if self.chat_dialog is not None else None
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _refresh_chat_send(self) -> None:
        if self.chat_dialog is not None:
            peer_id = self._chat_peer_id()
            device = next((device for device in self.state.devices if device.device_id == peer_id), None)
            online = device is not None and device.online
            self.chat_title.setText(f"{device.name} · {'Online' if online else 'Offline'}" if device else "Select a paired device")
            self.chat_input.setEnabled(self.bridge_running and online)
            self.chat_send.setEnabled(self.bridge_running and online)

    def _render_chat(self) -> None:
        if self.chat_dialog is None:
            return
        while self.chat_feed_layout.count() > 1:
            item = self.chat_feed_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        peer_id = self._chat_peer_id()
        for message_peer_id, name, text, outgoing in self.chat_messages:
            if message_peer_id != peer_id:
                continue
            bubble = QLabel(f"{'You' if outgoing else name}\n{text}")
            bubble.setObjectName("chatOutgoing" if outgoing else "chatIncoming")
            # Peer names and messages are untrusted: never let QLabel guess rich text.
            bubble.setTextFormat(Qt.TextFormat.PlainText)
            bubble.setWordWrap(True)
            bubble.setMaximumWidth(390)
            self.chat_feed_layout.insertWidget(self.chat_feed_layout.count() - 1, bubble, 0,
                                               Qt.AlignmentFlag.AlignRight if outgoing else Qt.AlignmentFlag.AlignLeft)
        scrollbar = self.chat_scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _send_chat(self) -> None:
        if self.chat_dialog is None:
            return
        peer_id, text = self._chat_peer_id(), self.chat_input.text()
        if not peer_id or not text.strip():
            return
        self.chat_input.clear()
        self._command("chat", peer_id, text)

    def _save_chat(self) -> None:
        peer_id = self._chat_peer_id()
        messages = [(name, text, outgoing) for message_peer_id, name, text, outgoing in self.chat_messages if message_peer_id == peer_id]
        if not peer_id or not messages:
            show_message_dialog(self, APP_NAME, "There are no messages to save for this device yet.")
            return
        device = next((device for device in self.state.devices if device.device_id == peer_id), None)
        filename = f"SMCstylus chat - {(device.name if device else peer_id)}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "Save chat", filename, "Text files (*.txt)")
        if not path:
            return
        text = f"{APP_NAME} chat export\n\n" + "\n\n".join(
            f"{'You' if outgoing else name}:\n{message}" for name, message, outgoing in messages
        ) + "\n"
        try:
            Path(path).write_text(text, encoding="utf-8")
        except OSError as error:
            show_message_dialog(self, APP_NAME, f"Could not save chat: {error}")

    def _render_transfers(self) -> None:
        self.table.refresh(self.transfer_filter.currentText())
        self._refresh_transfer_title()

    def _add_files(self, paths: list[str]) -> None:
        try:
            valid = [str(Path(path).absolute()) for path in paths if Path(path).is_file() or Path(path).is_dir()]
            if len(valid) != len(paths):
                raise ValueError("Some selected paths do not exist or are not regular files/folders.")
            super()._add_files(valid)
        except (OSError, ValueError) as error:
            show_message_dialog(self, APP_NAME, str(error))

    def _send(self) -> None:
        if not self.bridge_running or not self.selected or not self.file_list.checked_paths():
            return
        self._command("send", self.file_list.checked_paths(), sorted(self.selected))

    def _refresh_send_button(self) -> None:
        super()._refresh_send_button()
        if self.live_ready:
            self.send_button.setEnabled(self.bridge_running and bool(self.selected) and bool(self.file_list.checked_paths()) and "send" not in self.pending_operations)

    def _start_bridge(self) -> None:
        if not self.settings.pairing_key:
            if not self.state.is_server:
                show_message_dialog(self, APP_NAME, "Paste a server invitation in Pair devices, or enter its relay access key in Connection settings.")
                return
            if any(device.paired for device in self.state.devices):
                show_message_dialog(self, APP_NAME, "Saved paired devices were found but this profile has no relay access key. The key was not replaced. Copy the existing LAN access key from the server in Pair devices, paste it in Connection settings, then Start bridge.")
                return
            updated = replace(self.settings, pairing_key=secrets.token_urlsafe(32))
            if not self._persist_settings(updated):
                return
            self.settings = updated
            self.runtime.settings = updated
        self._command("start")

    def _stop_bridge(self) -> None:
        if confirm_action(self, "Stop bridge?", "Disconnect this device and pause its transfers?\nThe local relay and public tunnel remain available to other devices.", "Stop bridge"):
            self._command("stop")

    def _toggle_pause(self) -> None:
        self._command("pause", not self.paused)

    def _delete_transfers(self, ids: list[str]) -> None:
        self._command("delete_many", ids)

    def _transfer_action(self, transfer_id: str, action: str) -> None:
        transfer = next((item for item in self.state.transfers if item.transfer_id == transfer_id), None)
        if action == "delete":
            if transfer is None:
                return
            active = transfer.state not in {"Completed", "Cancelled"}
            message = (
                "Cancel this transfer, delete its partial received data and remove it from history?\n"
                "Source files and already-published destination files are not deleted."
                if active else
                "Remove this transfer from history?\nThe received file/folder and source files are not deleted."
            )
            if confirm_action(self, "Delete transfer?", message, "Delete transfer"):
                self._command("delete", transfer_id)
            return
        if action == "cancel" and not confirm_action(self, "Cancel transfer?", "Cancel this transfer and discard its partial received data?\nCompleted destination files and source files are not deleted.", "Cancel transfer"):
            return
        self._command("action", transfer_id, action)

    def _install_cloudflared(self) -> None:
        if confirm_action(self, "Install Cloudflared?", "Download the pinned official Cloudflared binary, verify its SHA-256 and install it for this user?\nNo administrator password is required.", "Install", destructive=False):
            self._command("install")

    def _build_tunnel(self) -> None:
        if not self.settings.pairing_key:
            self._start_bridge()
        if not self.cloudflared_ready:
            show_message_dialog(self, APP_NAME, "Install Cloudflared first. Local transfers work without a public tunnel.")
            return
        if confirm_action(self, "Build public tunnel?", "Expose the authenticated relay through a temporary Cloudflare URL?\nFile contents and names remain end-to-end encrypted between paired devices.", "Build tunnel", destructive=False):
            self._command("build")

    def _destroy_tunnel(self) -> None:
        if confirm_action(self, "Destroy relay / tunnel?", "Stop this application's relay and Cloudflared process?\nConnected devices will disconnect and unfinished transfers will remain queued.", "Destroy tunnel"):
            self._command("destroy")

    def _choose_downloads(self) -> None:
        previous = self.settings
        if self.bridge_running or self.relay_running:
            show_message_dialog(self, APP_NAME, "Use Connection settings to disconnect safely before changing the receiving folder.")
            return
        super()._choose_downloads()
        if previous != self.settings:
            self._command("configure", self.settings)

    def _settings(self) -> None:
        from .settings_dialog import SettingsDialog
        from .services import remove_legacy_context_menu, set_context_menu, set_start_at_login
        dialog = SettingsDialog(self.settings, self)
        if not dialog.exec():
            return
        updated = dialog.settings
        previous = self.settings
        remove_legacy = getattr(dialog, "remove_legacy_context", False) is True
        if updated == previous and not remove_legacy:
            return
        runtime_changed = replace(updated, context_menu=previous.context_menu, keep_tunnel=previous.keep_tunnel, start_at_login=previous.start_at_login, theme=previous.theme) != previous
        services_active = self.bridge_running or self.relay_running or bool(self.active_tunnel_url)
        connection_pending = self.pending_operations.intersection({"start", "build", "join", "configure"})
        if runtime_changed and (services_active or connection_pending):
            if not confirm_action(self, "Save and disconnect?",
                "Saving these settings will disconnect this device and stop its relay/tunnel.\n"
                "Unfinished transfers remain queued. Start the bridge and rebuild the tunnel when ready.",
                "Save and disconnect"):
                return
        startup_changed = False
        try:
            managers = []
            legacy_managers = remove_legacy_context_menu() if remove_legacy else ()
            if updated.context_menu != previous.context_menu:
                managers = set_context_menu(updated.context_menu, _launch_command())
            if updated.start_at_login != previous.start_at_login:
                set_start_at_login(updated.start_at_login, _launch_command())
                startup_changed = True
            if updated != previous and not self._persist_settings(updated):
                if startup_changed:
                    set_start_at_login(previous.start_at_login, _launch_command())
                if updated.context_menu != previous.context_menu:
                    set_context_menu(previous.context_menu, _launch_command())
                return
        except (OSError, ValueError, RuntimeError) as error:
            if startup_changed:
                try:
                    set_start_at_login(previous.start_at_login, _launch_command())
                except (OSError, ValueError, RuntimeError):
                    pass
            show_message_dialog(self, APP_NAME, str(error))
            return
        if "PCManFM-Qt" in managers:
            self._log("Restart PCManFM-Qt from LXQt Session Settings → Desktop to refresh its context actions.")
        if legacy_managers:
            self._log("Removed old Send to… entries from " + ", ".join(legacy_managers) + ".")
        if startup_changed:
            self._log("Start at sign-in enabled." if updated.start_at_login else "Start at sign-in disabled.")
        if updated == previous:
            return
        self.settings = updated
        self.runtime.settings = updated
        self.state.device_name = updated.device_name
        self.state.is_server = updated.is_server
        self.download_path.setText(updated.download_folder)
        self.topology.local.subtitle.setText(updated.device_name)
        if runtime_changed:
            self._command("configure", updated)

    def _pair_devices(self) -> None:
        if self.pair_dialog is not None:
            self.pair_dialog.raise_()
            return
        dialog = self.pair_dialog = FramelessDialog(f"{APP_NAME} — Pair devices", self)
        dialog.setMinimumWidth(640)
        layout = dialog.content_layout
        identity = QLineEdit(self.device_id)
        identity.setReadOnly(True)
        identity.setAccessibleName("This device ID")
        layout.addWidget(QLabel("This device · stable ID"))
        layout.addWidget(identity)
        hint = QLabel("The invitation is one-use and valid for 5 minutes. After approval, the paired device stays trusted until you choose Forget device.\nFor Internet pairing, build the public tunnel first. Otherwise connect both devices to the same LAN relay.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        generate = QPushButton("Generate invitation")
        generate.setIcon(svg_icon("links-line.svg", "#b9d3ee", 18))
        self.generate_invite = generate
        generate.setEnabled(self.bridge_running)
        generate.clicked.connect(lambda: self._command("invite"))
        row.addWidget(generate)
        copy = QPushButton("Copy invitation")
        copy.setIcon(svg_icon("file-copy-line.svg", "#b9d3ee", 18))
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.invite_text.text()) if self.invite_text.text() else None)
        row.addWidget(copy)
        self.copy_relay_key = QPushButton("Copy LAN access key")
        self.copy_relay_key.setIcon(svg_icon("key-2-line.svg", "#b9d3ee", 18))
        self.copy_relay_key.setToolTip("Secret relay key for the LAN client's Connection settings; share privately")
        self.copy_relay_key.clicked.connect(lambda: QApplication.clipboard().setText(self.settings.pairing_key))
        row.addWidget(self.copy_relay_key)
        layout.addLayout(row)
        self.invite_text = QLineEdit()
        self.invite_text.setReadOnly(True)
        self.invite_text.setPlaceholderText("Start the bridge, then generate an invitation")
        layout.addWidget(self.invite_text)
        peer_code = QLineEdit()
        peer_code.setPlaceholderText("Paste the other device's invitation")
        layout.addWidget(peer_code)
        pair = QPushButton("Connect and pair")
        pair.setObjectName("primaryButton")
        pair.clicked.connect(lambda: self._join_invite(peer_code.text().strip()))
        layout.addWidget(pair)
        layout.addWidget(QLabel("Relay devices"))
        relay_devices = QListWidget()
        relay_devices.setMinimumHeight(160)
        relay_devices.setAccessibleName("Devices seen through this relay")
        self.relay_devices = relay_devices
        layout.addWidget(relay_devices)
        forget = QPushButton("Forget selected device")
        self.forget_device = forget
        forget.clicked.connect(lambda: self._forget(self._selected_relay_device_id()))
        layout.addWidget(forget)
        self.drive_access = QCheckBox("Allow selected device to use this server's Google Drive")
        self.drive_access.setToolTip("You may pre-approve a device seen through the relay. Drive access takes effect only after pairing creates an encrypted channel.")
        self.drive_access.toggled.connect(self._set_drive_access)
        layout.addWidget(self.drive_access)
        block = QPushButton()
        self.block_device = block
        block.clicked.connect(self._toggle_block)
        layout.addWidget(block)
        dialog.finished.connect(lambda _result: setattr(self, "pair_dialog", None))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        relay_devices.currentItemChanged.connect(lambda _current, _previous: self._refresh_device_controls())
        self._refresh_pair_devices()
        dialog.show()

    def _show_help(self) -> None:
        dialog = FramelessDialog(f"{APP_NAME} — Help", self)
        dialog.resize(780, 680)
        layout = dialog.content_layout
        guide = QPlainTextEdit(HELP_TEXT)
        guide.setReadOnly(True)
        guide.setAccessibleName("Bridge setup and troubleshooting guide")
        layout.addWidget(guide)
        dialog.exec()

    def _refresh_pair_devices(self) -> None:
        if self.pair_dialog is None:
            return
        selected = self._selected_relay_device_id()
        self.relay_devices.clear()
        for device in self.state.devices:
            state = "online" if device.online else "offline"
            trust = "paired" if device.paired else "not paired"
            drive = "Drive allowed" if device.drive_access else "Drive off"
            blocked = " · BANNED" if device.blocked else ""
            item = QListWidgetItem(f"{device.name} · {device.platform} · {state} · {trust} · {drive}{blocked}")
            item.setData(Qt.ItemDataRole.UserRole, device.device_id)
            self.relay_devices.addItem(item)
            if device.device_id == selected:
                self.relay_devices.setCurrentItem(item)
        if self.relay_devices.currentItem() is None and self.relay_devices.count():
            self.relay_devices.setCurrentRow(0)
        self.generate_invite.setEnabled(self.bridge_running)
        self.copy_relay_key.setEnabled(bool(self.settings.pairing_key))
        self._refresh_device_controls()

    def _selected_relay_device_id(self) -> str:
        item = self.relay_devices.currentItem() if self.pair_dialog is not None else None
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else ""

    def _refresh_device_controls(self) -> None:
        if self.pair_dialog is None:
            return
        peer_id = self._selected_relay_device_id()
        device = next((device for device in self.state.devices if device.device_id == peer_id), None)
        self.drive_access.blockSignals(True)
        self.drive_access.setChecked(bool(device and device.drive_access))
        self.drive_access.setEnabled(self.settings.is_server and device is not None and not device.blocked)
        self.drive_access.setVisible(self.settings.is_server)
        self.drive_access.blockSignals(False)
        self.forget_device.setEnabled(bool(device and device.paired))
        self.block_device.setVisible(self.settings.is_server)
        self.block_device.setEnabled(self.settings.is_server and device is not None)
        self.block_device.setText("Unban selected device" if device and device.blocked else "Ban selected device")

    def _set_drive_access(self, allowed: bool) -> None:
        peer_id = self._selected_relay_device_id()
        if self.settings.is_server and peer_id:
            self._command("drive_access", peer_id, allowed)

    def _toggle_block(self) -> None:
        peer_id = self._selected_relay_device_id()
        device = next((item for item in self.state.devices if item.device_id == peer_id), None)
        if not self.settings.is_server or device is None:
            return
        if device.blocked:
            if confirm_action(self, "Unban relay device?", f"Allow {device.name} to authenticate to this relay again?", "Unban device", destructive=False):
                self._command("block", peer_id, False)
            return
        if confirm_action(self, "Ban relay device?", f"Disconnect {device.name} now, cancel its active transfers and reject this device ID when it reconnects?", "Ban device"):
            self._command("block", peer_id, True)

    def _join_invite(self, value: str) -> None:
        try:
            data = parse_invite(value)
            if data is None:
                if not self.bridge_running:
                    raise ValueError("For a device-only code, connect to the same relay in Connection settings first.")
                self._command("pair", value)
                return
            if (self.bridge_running and data["url"] in {self.active_tunnel_url, self.settings.relay_url}
                    and data["key"] == self.settings.pairing_key and data["session"] == self.settings.session):
                self._command("pair", data["code"])
                return
            if not confirm_action(self, "Connect to invitation relay?", "Connect this device as a client to the invitation's relay?\nExisting local services will stop. Only use an invitation from someone you trust.", "Connect", destructive=False):
                return
            updated = replace(self.settings, is_server=False, relay_url=data["url"], session=data["session"], pairing_key=data["key"])
            if not self._persist_settings(updated):
                return
            self.settings = updated
            self.state.is_server = False
            self._command("join", updated, data["code"])
        except ValueError as error:
            show_message_dialog(self, APP_NAME, str(error))

    def _forget(self, device_id: str) -> None:
        if device_id and confirm_action(self, "Forget paired device?", "Remove this device's trust key and cancel its active transfers?\nPair again with a new invitation to reconnect.", "Forget device"):
            self._command("unpair", device_id)

    def _refresh_controls(self) -> None:
        if not self.live_ready:
            super()._refresh_controls()
            return
        state = "Paused" if self.bridge_running and self.paused else "Connected" if self.bridge_running else "Stopped"
        self.drive_button.setVisible(self.settings.is_server)
        self.drive_note.setVisible(self.settings.is_server)
        self.drive_browser_button.setVisible(self.drive_connected if self.settings.is_server else any(self.drive_servers.values()))
        if self.settings.is_server:
            self.drive_button.setText("Disconnect Google Drive" if self.drive_connected else "Connect Google Drive…")
            self.drive_button.setEnabled("drive_connect" not in self.pending_operations and "drive_disconnect" not in self.pending_operations)
            self.drive_note.setText("Google Drive · connected to this server" if self.drive_connected else "Google Drive · OAuth client imported; sign in to connect" if self.drive_configured else "Google Drive · import your own OAuth Desktop JSON")
        self.bridge_status.setText(f"●  {state}")
        self.bridge_status.setStyleSheet(f"color: {current_color(GREEN if self.bridge_running else MUTED)}")
        self.role.setText(f"{'Server + Client' if self.state.is_server else 'Client'} · {state}")
        self.identity.setText(f"This device: {self.state.device_name}")
        self.identity.setToolTip(f"{self.state.device_name}\nDevice ID: {self.device_id}")
        online = self.relay_running if self.state.is_server else self.bridge_running
        tunnel_online = bool(self.active_tunnel_url) and online
        tunnel_retained = self.state.is_server and bool(self.active_tunnel_url) and not online
        tunnel_state = "online" if tunnel_online else "retained — start bridge" if tunnel_retained else "off"
        self.relay_status.setText(
            f"●  Relay {'online' if online else 'offline'} · {'●' if tunnel_online else '○'} Tunnel {tunnel_state}"
        )
        self.relay_status.setStyleSheet(f"color: {current_color(GREEN if online else AMBER if tunnel_retained else MUTED)}; font-weight: 600;")
        self.topology.local.status.setText(state)
        self.topology.relay.set_relay_online(online)
        busy = self.pending_operations
        self.start_button.setEnabled(not self.bridge_running and not busy.intersection({"start", "configure", "join"}))
        self.stop_button.setEnabled(self.bridge_running and "stop" not in busy)
        self.build_button.setEnabled(self.state.is_server and not self.active_tunnel_url and "build" not in busy)
        self.destroy_button.setEnabled(self.state.is_server and bool(self.active_tunnel_url or self.relay_running) and "destroy" not in busy)
        self.install_button.setEnabled(self.state.is_server and not self.cloudflared_ready and "install" not in busy)
        url = self.active_tunnel_url if self.state.is_server else self.settings.relay_url
        self.tunnel_url.setText(url)
        self.tunnel_url.setPlaceholderText("No public tunnel — Build relay / tunnel" if self.state.is_server else "Set the public relay URL in Client settings")
        self.tunnel_url.setCursorPosition(0)
        self.copy_url_button.setEnabled(bool(url))
        self.relay_details.setText(
            f"Local relay {self.settings.listen_ip}:{self.settings.relay_port} · Public tunnel {'active' if tunnel_online else 'retained — start bridge' if tunnel_retained else 'not built'} · Session {self.settings.session}"
            if self.state.is_server else f"Remote relay · Session {self.settings.session}"
        )
        self.cloudflared_status.setText(
            "Cloudflared: installed · public tunnel active" if tunnel_online else
            "Cloudflared: installed · tunnel retained; start bridge to serve it" if tunnel_retained else
            "Cloudflared: installed · no public tunnel" if self.cloudflared_ready else
            "Cloudflared: not installed · optional for LAN"
        )
        self.pause.setText("Resume transfers" if self.paused else "Pause transfers")
        self.pause.setEnabled("pause" not in busy)
        if self.tray is not None:
            self.tray.setToolTip(f"{APP_NAME} — {state.lower()}")
            self.tray_toggle.setText("Stop bridge" if self.bridge_running else "Start bridge")
            self.tray_toggle.setEnabled(not busy.intersection({"start", "stop", "configure", "join"}))
        self._refresh_pair_devices()
        self._refresh_send_button()

    def _about(self) -> None:
        from . import __version__
        show_about_dialog(
            self, f"{APP_NAME} — About",
            f"{APP_NAME}\nVersion {__version__}\nMihai Calin SIMION · www.smcstylus.com\n\n"
            "Encrypted file and folder transfers between paired devices.\n"
            "A retained Cloudflare Quick Tunnel keeps its URL while Cloudflared runs; use a managed WSS relay for stable deployment.",
        )

    def changeEvent(self, event) -> None:  # noqa: ANN001
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self._tray_usable():
            QTimer.singleShot(0, self.hide)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        if self._tray_usable() and not self.tray_exit_requested:
            event.ignore()
            self.hide()
            return
        active = any(t.state not in {"Completed", "Cancelled", "Failed"} for t in self.state.transfers)
        if active and not confirm_action(self, "Close bridge?", "Stop this device and local relay?\nThe public tunnel is kept only when enabled in Connection settings. Unfinished transfers remain queued for the next connection.", "Close bridge"):
            self.tray_exit_requested = False
            event.ignore()
            return
        self.closing = True
        try:
            if self.runtime is not None:
                self.runtime.shutdown()
        except (TimeoutError, RuntimeError):
            self.closing = False
            self.tray_exit_requested = False
            show_message_dialog(self, APP_NAME, "The bridge is still stopping. Try closing again shortly.")
            event.ignore()
            return
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
