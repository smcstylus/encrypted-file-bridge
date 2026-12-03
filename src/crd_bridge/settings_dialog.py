# SMCstylus CRD Bridge – Connection settings dialog.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

from dataclasses import replace
import errno
import ipaddress
import socket

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .configuration import BridgeSettings
from .window_chrome import FramelessDialog, show_message_dialog


def relay_port_status(host: str, port: int) -> tuple[bool, str]:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False, "Enter a numeric IPv4 or IPv6 relay listen IP first."
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    bind_address = (host, port, 0, 0) if family == socket.AF_INET6 else (host, port)
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind(bind_address)
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            return False, f"{host}:{port} is already in use."
        if error.errno == errno.EADDRNOTAVAIL:
            return False, f"{host} is not available on this computer."
        if error.errno in {errno.EACCES, errno.EPERM}:
            return False, f"Permission was denied for {host}:{port}."
        return False, f"Could not test {host}:{port} ({errno.errorcode.get(error.errno, 'OS_ERROR')})."
    return True, f"{host}:{port} is available right now. Start bridge to reserve it."


class SettingsDialog(FramelessDialog):
    def __init__(self, settings: BridgeSettings, parent: QWidget | None = None) -> None:
        super().__init__("Connection settings", parent)
        self.settings = replace(settings)
        self.setModal(True)
        self.setMinimumWidth(600)
        layout = self.content_layout
        layout.setSpacing(12)

        title = QLabel("Connection settings")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        device_form = QFormLayout()
        self.name = QLineEdit(settings.device_name)
        device_form.addRow("Device name", self.name)
        layout.addLayout(device_form)
        self.server = QCheckBox("This device hosts the relay (Server + Client)")
        self.server.setChecked(settings.is_server)
        layout.addWidget(self.server)

        connection_title = QLabel("Relay & pairing")
        connection_title.setObjectName("sectionTitleSmall")
        layout.addWidget(connection_title)
        connection_form = QFormLayout()
        connection_form.setVerticalSpacing(10)
        self.relay_url = QLineEdit(settings.relay_url)
        self.relay_url.setPlaceholderText("wss://your-relay.example")
        self.relay_url.setCursorPosition(0)
        connection_form.addRow("Client relay URL", self.relay_url)
        address_row = QHBoxLayout()
        address_row.setSpacing(12)
        self.listen_ip = QLineEdit(settings.listen_ip)
        self.listen_ip.setCursorPosition(0)
        address_row.addWidget(self.listen_ip, 1)
        port_label = QLabel("Port")
        address_row.addWidget(port_label)
        self.relay_port = QSpinBox()
        self.relay_port.setRange(1, 65535)
        self.relay_port.setValue(settings.relay_port)
        self.relay_port.setFixedWidth(112)
        port_label.setBuddy(self.relay_port)
        address_row.addWidget(self.relay_port)
        self.test_port_button = QPushButton("Test port")
        self.test_port_button.clicked.connect(self._test_port)
        address_row.addWidget(self.test_port_button)
        connection_form.addRow("Relay listen IP", address_row)
        self.session = QLineEdit(settings.session)
        connection_form.addRow("Session", self.session)
        self.pairing_key = QLineEdit(settings.pairing_key)
        self.pairing_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.pairing_key.setPlaceholderText("Relay access key · generated on first server start")
        key_row = QHBoxLayout()
        key_row.addWidget(self.pairing_key, 1)
        self.key_visibility = QPushButton("Show")
        self.key_visibility.setCheckable(True)
        self.key_visibility.toggled.connect(self._toggle_key_visibility)
        key_row.addWidget(self.key_visibility)
        copy_key = QPushButton("Copy")
        copy_key.setToolTip("Copy the relay access key; share it privately")
        copy_key.clicked.connect(lambda: QApplication.clipboard().setText(self.pairing_key.text()))
        key_row.addWidget(copy_key)
        from .desktop import svg_icon
        self.key_visibility.setIcon(svg_icon("links-line.svg", "#b9d3ee", 18))
        copy_key.setIcon(svg_icon("file-copy-line.svg", "#b9d3ee", 18))
        connection_form.addRow("Relay access key (editable)", key_row)
        layout.addLayout(connection_form)
        key_hint = QLabel("Change it here without unpairing: save the new key on the server, then paste the same key on each client and start again. Trusted devices stay paired.")
        key_hint.setObjectName("muted")
        key_hint.setWordWrap(True)
        layout.addWidget(key_hint)
        self.keep_tunnel = QCheckBox("Keep public tunnel running after Exit")
        self.keep_tunnel.setChecked(settings.keep_tunnel)
        self.keep_tunnel.setToolTip("The URL stays available until Destroy relay / tunnel is used.")
        layout.addWidget(self.keep_tunnel)
        self.start_at_login = QCheckBox("Start SMCstylus CRD Bridge when I sign in")
        self.start_at_login.setChecked(settings.start_at_login)
        self.start_at_login.setToolTip("Adds or removes this user's startup entry; no administrator permission is needed.")
        layout.addWidget(self.start_at_login)

        transfers_title = QLabel("Transfers & integration")
        transfers_title.setObjectName("sectionTitleSmall")
        layout.addWidget(transfers_title)
        transfers_form = QFormLayout()
        transfers_form.setVerticalSpacing(10)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(12)
        self.download_folder = QLineEdit(settings.download_folder)
        self.download_folder.setCursorPosition(0)
        self.download_folder.setToolTip(settings.download_folder)
        self.download_folder.textChanged.connect(self.download_folder.setToolTip)
        folder_row.addWidget(self.download_folder, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse)
        transfers_form.addRow("Download folder", folder_row)
        self.simultaneous_transfers = QSpinBox()
        self.simultaneous_transfers.setRange(1, 10)
        self.simultaneous_transfers.setValue(settings.simultaneous_transfers)
        transfers_form.addRow("Simultaneous transfers", self.simultaneous_transfers)
        layout.addLayout(transfers_form)
        self.context_menu = QCheckBox("Show in file manager context menu")
        self.context_menu.setChecked(settings.context_menu)
        layout.addWidget(self.context_menu)
        context_hint = QLabel("Installs a current-user Send to SMCstylus action for files and folders in supported file managers.")
        context_hint.setObjectName("muted")
        context_hint.setWordWrap(True)
        layout.addWidget(context_hint)
        self.remove_legacy_context = False
        self.remove_legacy_button = QPushButton("Remove old Send to… entries")
        self.remove_legacy_button.clicked.connect(self._remove_legacy_entries)
        layout.addWidget(self.remove_legacy_button)

        self.server.toggled.connect(self._refresh_mode)
        self._refresh_mode(self.server.isChecked())

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("Save settings")
        self.save_button.setObjectName("primaryButton")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

    def _refresh_mode(self, is_server: bool) -> None:
        self.relay_url.setEnabled(not is_server)
        self.relay_url.setToolTip(
            "Used only by a Client. A Server gets its public URL from Build relay / tunnel."
            if is_server else "The relay URL supplied by the server invitation."
        )
        self.test_port_button.setEnabled(is_server)
        self.keep_tunnel.setEnabled(is_server)

    def _toggle_key_visibility(self, visible: bool) -> None:
        self.pairing_key.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.key_visibility.setText("Hide" if visible else "Show")

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Receiving folder",
            self.download_folder.text(),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontUseNativeDialog,
        )
        if folder:
            self.download_folder.setText(folder)
            self.download_folder.setCursorPosition(0)

    def _test_port(self) -> None:
        available, message = relay_port_status(self.listen_ip.text().strip(), self.relay_port.value())
        show_message_dialog(self, "Relay port test", message)

    def _remove_legacy_entries(self) -> None:
        from .desktop import confirm_action
        if confirm_action(self, "Remove old entries?", "Remove the known old CRD Bridge Send to… actions when you save? Your unrelated file-manager actions are kept.", "Remove entries"):
            self.remove_legacy_context = True
            self.remove_legacy_button.setText("Old entries will be removed on Save")
            self.remove_legacy_button.setEnabled(False)

    def _save(self) -> None:
        settings = BridgeSettings(
            device_name=self.name.text().strip(),
            is_server=self.server.isChecked(),
            relay_url=self.relay_url.text().strip(),
            listen_ip=self.listen_ip.text().strip(),
            relay_port=self.relay_port.value(),
            session=self.session.text().strip(),
            pairing_key=self.pairing_key.text(),
            download_folder=self.download_folder.text().strip(),
            simultaneous_transfers=self.simultaneous_transfers.value(),
            context_menu=self.context_menu.isChecked(),
            keep_tunnel=self.keep_tunnel.isChecked(),
            start_at_login=self.start_at_login.isChecked(),
            theme=self.settings.theme,
        )
        try:
            settings.validate()
        except ValueError as error:
            show_message_dialog(self, "Connection settings", str(error))
            return
        self.settings = settings
        self.accept()
