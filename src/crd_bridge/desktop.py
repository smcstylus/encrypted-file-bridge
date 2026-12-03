# SMCstylus CRD Bridge – main window, widgets, themes and the --demo preview.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import os
import html
import socket
import subprocess
import sys
from dataclasses import replace
from functools import lru_cache
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QCursor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .model import BridgeState, Transfer
from . import __version__
from .configuration import load_settings, save_settings
from .settings_dialog import SettingsDialog
from .themes import THEME_LABELS, theme_color, theme_stylesheet
from .platform_effects import desktop_transparency_available
from .window_chrome import FramelessDialog, attach_window_chrome, show_about_dialog, show_message_dialog


APP_NAME = "SMCstylus CRD Bridge"
def application_root(module_file: str = __file__) -> Path:
    """Resolve bundled assets without changing where source builds look."""
    frozen_root = getattr(sys, "_MEIPASS", "")
    return Path(frozen_root) if frozen_root else Path(module_file).resolve().parents[2]


ROOT = application_root()
ICONS = ROOT / "assets" / "icons"
CONFIG_PATH = Path.home() / ".config" / "smcstylus-crd-bridge" / "settings.json"

BG = "#061421"
SURFACE = "#0b1d2e"
SURFACE_2 = "#0e2336"
SURFACE_3 = "#112b41"
BORDER = "#1b3b54"
TEXT = "#edf5ff"
MUTED = "#9db0c7"
CYAN = "#20a9ff"
GREEN = "#3de38a"
AMBER = "#ffb743"


def current_color(color: str) -> str:
    return theme_color(color, QApplication.instance().property("themeName") or "blue")


def svg_icon(name: str, color: str = "#b9d3ee", size: int = 24) -> QIcon:
    return _render_svg_icon(name, current_color(color), size)


@lru_cache(maxsize=512)
def _render_svg_icon(name: str, color: str, size: int) -> QIcon:
    renderer = QSvgRenderer(str(ICONS / name))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    return QIcon(pixmap)


def set_svg_icon(widget: QObject, name: str, color: str, size: int) -> None:
    widget.setProperty("svgName", name)
    widget.setProperty("svgColor", color)
    widget.setProperty("svgSize", size)
    icon = svg_icon(name, color, size)
    if isinstance(widget, QLabel):
        widget.setPixmap(icon.pixmap(size, size))
    else:
        widget.setIcon(icon)


def plain_tip(text: str) -> str:
    # Tooltips guess rich text; names and file names from peers must stay literal.
    return "<p style='white-space:pre'>" + html.escape(text) + "</p>"


def icon_label(name: str, color: str, size: int) -> QLabel:
    label = QLabel()
    set_svg_icon(label, name, color, size)
    label.setFixedSize(size, size)
    return label


def raw_icon_label(name: str, size: int) -> QLabel:
    label = QLabel()
    label.setPixmap(QIcon(str(ICONS / name)).pixmap(size, size))
    label.setFixedSize(size, size)
    return label


def confirm_action(parent: QWidget, title: str, message: str, action: str, destructive: bool = True) -> bool:
    dialog = FramelessDialog(title, parent)
    dialog.setMinimumWidth(420)
    text = QLabel(message)
    text.setTextFormat(Qt.TextFormat.PlainText)
    text.setWordWrap(True)
    dialog.content_layout.addWidget(text)
    row = QHBoxLayout()
    row.addStretch()
    cancel = QPushButton("Go back")
    cancel.clicked.connect(dialog.reject)
    proceed = QPushButton(action)
    proceed.setObjectName("dangerButton" if destructive else "primaryButton")
    proceed.clicked.connect(dialog.accept)
    row.addWidget(cancel)
    row.addWidget(proceed)
    dialog.content_layout.addLayout(row)
    return dialog.exec() == QMessageBox.DialogCode.Accepted


def platform_icon(platform: str) -> str:
    value = platform.lower()
    for token, icon in (
        ("android", "android-fill.svg"), ("raspberry", "raspberry-pi-board.svg"),
        ("win", "windows-fill.svg"), ("mac", "apple-fill.svg"),
        ("ubuntu", "linux-penguin.svg"), ("linux", "linux-penguin.svg"),
    ):
        if token in value:
            return icon
    return "computer-line.svg"


class DeviceCard(QFrame):
    changed = Signal(str, bool)

    def __init__(self, name: str, platform: str, online: bool = True, selected: bool = True) -> None:
        super().__init__()
        self.name = name
        self.platform = platform
        self.online = online
        self.paired = True
        self.setObjectName("deviceCard")
        self.setProperty("selected", selected)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFixedHeight(72)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(12)
        self.check = QCheckBox()
        self.check.setChecked(selected)
        self.check.setEnabled(online)
        self.check.setAccessibleName(f"Select {name}")
        self.check.toggled.connect(self._selection_changed)
        row.addWidget(self.check)
        shape = "computer-line.svg"
        if "raspberry" in platform.lower():
            shape = "raspberry-pi-board.svg"
        elif "android" in platform.lower():
            shape = "tablet-line.svg" if "tablet" in name.lower() else "smartphone-line.svg"
        elif "laptop" in name.lower():
            shape = "macbook-line.svg"
        elif "node" in name.lower():
            shape = "server-line.svg"
        self.glyph_name = shape
        self.glyph_color = "#b6d4f3" if online else "#587088"
        self.device_icon = icon_label(shape, self.glyph_color, 36)
        self.device_icon.setObjectName("deviceGlyph")
        self.device_icon.setFixedSize(44, 44)
        self.device_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.device_icon.setToolTip(plain_tip(f"{name} · {platform}"))
        row.addWidget(self.device_icon)
        labels = QVBoxLayout()
        labels.setSpacing(1)
        title = QLabel(name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setObjectName("deviceName")
        subtitle = self.subtitle = QLabel()
        self.refresh_status()
        subtitle.setObjectName("muted")
        labels.addWidget(title)
        labels.addWidget(subtitle)
        row.addLayout(labels, 1)
        self.os_icon = icon_label(platform_icon(platform), "#b6d4f3" if online else "#587088", 26)
        self.os_icon.setToolTip(plain_tip(platform))
        self.os_icon.setAccessibleName(platform)
        row.addWidget(self.os_icon)

    def refresh_status(self) -> None:
        color = current_color(GREEN if self.online else MUTED)
        state = ('Online' if self.online else 'Offline') if self.paired else 'Pair required'
        self.subtitle.setText(f"<span style='color:{color}'>●</span>  {state} · {html.escape(self.platform)}")

    def _selection_changed(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)
        self.changed.emit(self.name, selected)

    def enterEvent(self, event) -> None:
        set_svg_icon(self.device_icon, self.glyph_name, "#8edbff", 40)
        self.device_icon.setProperty("hovered", True)
        self.device_icon.style().unpolish(self.device_icon)
        self.device_icon.style().polish(self.device_icon)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        set_svg_icon(self.device_icon, self.glyph_name, self.glyph_color, 36)
        self.device_icon.setProperty("hovered", False)
        self.device_icon.style().unpolish(self.device_icon)
        self.device_icon.style().polish(self.device_icon)
        super().leaveEvent(event)


class TopologyCard(QFrame):
    def __init__(self, icon: str, title: str, subtitle: str, width: int, height: int) -> None:
        super().__init__()
        self.setObjectName("topologyCard")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFixedSize(width, height)
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 6, 14, 6)
        column.setSpacing(1)
        self.icon_name = icon
        self.card_icon = icon_label(icon, "#55bfff", 26)
        column.addWidget(self.card_icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        title_label = self.title = QLabel(title)
        title_label.setObjectName("deviceName")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(title_label)
        subtitle_label = self.subtitle = QLabel(subtitle)
        subtitle_label.setObjectName("muted")
        subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(subtitle_label)
        status = self.status = QLabel(f"<span style='color:{current_color(GREEN)}'>●</span>  Online")
        status.setObjectName("muted")
        status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(status)
        self.relay_glow = QGraphicsDropShadowEffect(self)
        self.relay_glow.setBlurRadius(28)
        self.relay_glow.setOffset(0, 0)
        self.relay_glow.setEnabled(False)
        self.setGraphicsEffect(self.relay_glow)

    def set_relay_online(self, online: bool) -> None:
        color = current_color(GREEN if online else MUTED)
        self.status.setText(f"<span style='color:{color}'>●</span>  {'RELAY ONLINE' if online else 'Relay offline'}")
        self.subtitle.setText("Encrypted routing" if online else "Server + Client")
        set_svg_icon(self.card_icon, self.icon_name, color, 32 if online else 26)
        self.relay_glow.setColor(QColor(color))
        self.relay_glow.setEnabled(online)
        self.setProperty("relayOnline", online)
        self.setStyleSheet(f"QFrame#topologyCard {{ border: 2px solid {color}; }}")
        self.style().unpolish(self)
        self.style().polish(self)


class TopologyWidget(QWidget):
    selection_changed = Signal(str, bool)

    def __init__(self, state: BridgeState, selected_names: set[str]) -> None:
        super().__init__()
        self.setFixedHeight(236)
        self.local = TopologyCard("computer-line.svg", "This device", state.device_name, 210, 114)
        self.local.setParent(self)
        self.relay = TopologyCard("server-line.svg", "Studio Relay", "Server + Client", 170, 104)
        self.relay.setParent(self)
        self.device_scroll = QScrollArea(self)
        self.device_scroll.setObjectName("deviceScroll")
        self.device_scroll.setWidgetResizable(True)
        self.device_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.device_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.device_scroll.viewport().setAutoFillBackground(False)
        device_list = QWidget()
        device_list.setObjectName("deviceList")
        device_column = self.device_column = QVBoxLayout(device_list)
        device_column.setContentsMargins(0, 0, 0, 0)
        device_column.setSpacing(10)
        self.cards: list[DeviceCard] = []
        self.set_devices(state.devices, selected_names)
        self.device_scroll.setWidget(device_list)
        self.device_scroll.verticalScrollBar().valueChanged.connect(lambda _value: self.update())

    def set_devices(self, devices, selected_names: set[str]) -> None:
        position = self.device_scroll.verticalScrollBar().value()
        while self.device_column.count():
            widget = self.device_column.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.cards = []
        for device in devices:
            key = device.device_id or device.name
            card = DeviceCard(device.name, device.platform, device.online, key in selected_names)
            card.paired = device.paired
            card.refresh_status()
            card.check.setEnabled(device.online and device.paired)
            card.setToolTip(f"Device ID: {key}" + (" · Pair this device before sending" if not device.paired else ""))
            card.changed.connect(lambda _name, selected, target=key: self.selection_changed.emit(target, selected))
            self.device_column.addWidget(card)
            self.cards.append(card)
        if not devices:
            empty = QLabel("No connected devices. Start the bridge and pair another device.")
            empty.setWordWrap(True)
            empty.setObjectName("muted")
            self.device_column.addWidget(empty)
        self.device_scroll.verticalScrollBar().setValue(position)
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        width = self.width()
        height = self.height()
        right_width = max(360, min(500, int(width * 0.48)))
        self.local.move(16, (height - self.local.height()) // 2)
        self.relay.move(max(250, int(width * 0.29)), (height - self.relay.height()) // 2)
        right_x = width - right_width - 10
        self.device_scroll.setGeometry(right_x, 0, right_width, height)
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: ANN001
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(current_color(CYAN)), 2))
        left_start = self.local.geometry().center()
        relay_center = self.relay.geometry().center()
        painter.drawLine(self.local.geometry().right(), left_start.y(), self.relay.geometry().left(), relay_center.y())
        branch_x = self.relay.geometry().right() + 38
        painter.drawLine(self.relay.geometry().right(), relay_center.y(), branch_x, relay_center.y())
        visible_targets = []
        for card in self.cards:
            target_y = card.mapTo(self, card.rect().center()).y()
            if 0 <= target_y < self.height():
                visible_targets.append(target_y)
        if visible_targets:
            painter.drawLine(branch_x, min(relay_center.y(), min(visible_targets)), branch_x, max(relay_center.y(), max(visible_targets)))
            for target_y in visible_targets:
                painter.drawLine(branch_x, target_y, self.device_scroll.geometry().left(), target_y)
        painter.end()
        super().paintEvent(event)


class DropZone(QFrame):
    files_selected = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("dropZone")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        column = QVBoxLayout(self)
        column.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        column.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.setSpacing(12)
        column.addWidget(icon_label("file-line.svg", "#adc9e8", 36), alignment=Qt.AlignmentFlag.AlignCenter)
        labels = QVBoxLayout()
        labels.setSpacing(3)
        title = QLabel("Drag files or folders here")
        title.setObjectName("deviceName")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        labels.addWidget(title)
        browse = QLabel("or click to browse")
        browse.setObjectName("link")
        browse.setAlignment(Qt.AlignmentFlag.AlignCenter)
        labels.addWidget(browse)
        column.addLayout(labels)
        folder = QPushButton("Choose folder…")
        folder.setObjectName("linkButton")
        folder.clicked.connect(self.choose_folder)
        column.addWidget(folder, alignment=Qt.AlignmentFlag.AlignCenter)

    def choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose folder to send", options=QFileDialog.Option.DontUseNativeDialog)
        if path:
            self.files_selected.emit([path])

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Choose files to send",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if paths:
            self.files_selected.emit(paths)
        super().mousePressEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: ANN001
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: ANN001
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.files_selected.emit(paths)
        event.acceptProposedAction()


class FileList(QListWidget):
    changed = Signal()  # list content or any check box changed
    CHECKED = Qt.ItemDataRole.UserRole + 1
    FIRST_BATCH = 25  # rows built at once; the rest follow on the event loop so 1000 files do not freeze the window
    BATCH = 25

    def __init__(self) -> None:
        super().__init__()
        self._bulk = False
        self._unbuilt: list[QListWidgetItem] = []
        self._builder = QTimer(self)
        self._builder.setSingleShot(True)
        self._builder.timeout.connect(self._build_batch)
        self.model().rowsRemoved.connect(lambda *_: None if self._bulk else self.changed.emit())
        self.setObjectName("fileList")
        self.setMouseTracking(True)
        self.setMinimumHeight(90)
        self.setIconSize(QSize(22, 22))
        self.add_paths([
            "Project_Footage.zip",
            "References.pdf",
            "Brand_Assets.zip",
            "Client_Preview_v8.mp4",
            "Audio_Stems.wav",
            "Project_Fonts.zip",
            "Storyboard_Final.pdf",
            "Color_LUTs.zip",
            "Contracts_2026.pdf",
            "Thumbnails_Web.zip",
        ])

    def add_paths(self, paths: list[str]) -> None:
        known = set(self.paths())
        self._bulk = True
        self.setUpdatesEnabled(False)
        try:
            for path in paths:
                if path in known:
                    continue
                known.add(path)
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setData(self.CHECKED, True)
                item.setToolTip(path)
                item.setSizeHint(QSize(0, 48))
                self.addItem(item)
                self._unbuilt.append(item)
            self._build_batch(self.FIRST_BATCH)
        finally:
            self.setUpdatesEnabled(True)
            self._bulk = False
            self.changed.emit()

    def _build_batch(self, size: int = 0) -> None:
        todo, self._unbuilt = self._unbuilt[:size or self.BATCH], self._unbuilt[size or self.BATCH:]
        for item in todo:
            if item.listWidget() is self:
                self._build_row(item)
        if self._unbuilt:
            self._builder.start(0)

    def _build_row(self, item: QListWidgetItem) -> None:
        path = str(item.data(Qt.ItemDataRole.UserRole))
        name = Path(path).name
        row = QWidget()
        row.setObjectName("fileRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row.setAttribute(Qt.WidgetAttribute.WA_Hover)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 4, 8, 4)
        layout.setSpacing(10)
        row.check = QCheckBox()
        row.check.setChecked(bool(item.data(self.CHECKED)))
        row.check.setAccessibleName(f"Send {name}")
        row.check.toggled.connect(lambda checked, target=item: self._toggled(target, checked))
        layout.addWidget(row.check)
        directory = Path(path).is_dir()
        layout.addWidget(icon_label("folder-open-line.svg" if directory else "file-line.svg", "#b9d4ef", 22))
        file_name = QLabel(name)
        file_name.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(file_name)
        layout.addStretch()
        size = Path(path).stat().st_size if Path(path).is_file() else {
            "Project_Footage.zip": 892_000_000,
            "References.pdf": 358_000_000,
            "Brand_Assets.zip": 1_300_000_000,
            "Client_Preview_v8.mp4": 740_000_000,
            "Audio_Stems.wav": 2_100_000_000,
            "Project_Fonts.zip": 84_000_000,
            "Storyboard_Final.pdf": 126_000_000,
            "Color_LUTs.zip": 512_000_000,
            "Contracts_2026.pdf": 48_000_000,
            "Thumbnails_Web.zip": 316_000_000,
        }.get(name, 0)
        size_label = QLabel("Folder" if directory else self._format_size(size))
        size_label.setObjectName("muted")
        layout.addWidget(size_label)
        remove = QToolButton()
        set_svg_icon(remove, "close-line.svg", MUTED, 18)
        remove.setObjectName("removeButton")
        remove.setToolTip(f"Remove {name} from ready files")
        remove.setAccessibleName(f"Remove {name} from ready files")
        remove.clicked.connect(lambda _checked=False, target=item: self._remove_file(target))
        layout.addWidget(remove)
        self.setItemWidget(item, row)

    def _toggled(self, item: QListWidgetItem, checked: bool) -> None:
        item.setData(self.CHECKED, checked)
        if not self._bulk:
            self.changed.emit()

    def checked_paths(self) -> list[str]:
        return [str(self.item(index).data(Qt.ItemDataRole.UserRole)) for index in range(self.count()) if self.item(index).data(self.CHECKED)]

    def set_all_checked(self, checked: bool) -> None:
        self._bulk = True
        try:
            for index in range(self.count()):
                item = self.item(index)
                item.setData(self.CHECKED, checked)
                row = self.itemWidget(item)
                if row is not None:
                    row.check.setChecked(checked)
        finally:
            self._bulk = False
            self.changed.emit()

    def remove_paths(self, paths: set[str]) -> None:
        self._bulk = True
        try:
            for index in reversed(range(self.count())):
                if self.item(index).data(Qt.ItemDataRole.UserRole) in paths:
                    self.takeItem(index)
        finally:
            self._bulk = False
            self.changed.emit()

    def _remove_file(self, item: QListWidgetItem) -> None:
        name = Path(str(item.data(Qt.ItemDataRole.UserRole))).name
        if confirm_action(self, "Remove ready file?", f"Remove {name} from the ready list?\nThe file on disk will not be deleted.", "Remove file"):
            self.takeItem(self.row(item))

    @staticmethod
    def _format_size(size: int) -> str:
        if size >= 1_000_000_000:
            return f"{size / 1_000_000_000:.1f} GB"
        if size >= 1_000_000:
            return f"{size / 1_000_000:.0f} MB"
        return f"{size / 1_000:.0f} KB" if size else "—"

    def paths(self) -> list[str]:
        return [str(self.item(index).data(Qt.ItemDataRole.UserRole)) for index in range(self.count())]


class TransferProgress(QProgressBar):
    def paintEvent(self, event) -> None:
        if QApplication.instance().property("themeName") != "dark":
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(bounds, 4, 4)
        painter.setClipPath(clip)
        painter.fillRect(bounds, QColor("#282828"))
        painter.setPen(QPen(QColor("#686868"), 1.4))
        for x in range(-self.height(), self.width(), 5):
            painter.drawLine(x, 0, x + self.height(), self.height())
        fraction = (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())
        painter.setClipRect(QRectF(0, 0, max(0, fraction) * self.width(), self.height()), Qt.ClipOperation.IntersectClip)
        painter.fillRect(bounds, QColor("#1b1b1b"))
        color = QColor(current_color(GREEN if self.property("receiving") else CYAN))
        for x in range(0, self.width(), 5):
            painter.fillRect(QRectF(x, 0, 3, self.height()), color)
        painter.end()


class TransferHoverDelegate(QStyledItemDelegate):
    DARK_STATUS_COLORS = {
        "Transferring": ("#ffe6b8", "#714a12"),
        "Completed": ("#b7f5e7", "#145a47"),
        "Queued": ("#dedede", "#444444"),
        "Paused": ("#e1d6ff", "#513982"),
        "Cancelled": ("#ffd5dd", "#8b2540"),
    }

    def paint(self, painter, option, index) -> None:
        option = QStyleOptionViewItem(option)
        if index.row() == self.parent().hovered_row:
            option.state |= QStyle.StateFlag.State_MouseOver
        else:
            option.state &= ~QStyle.StateFlag.State_MouseOver
        if index.column() == 6 and QApplication.instance().property("themeName") == "dark":
            self.initStyleOption(option, index)
            label, option.text = option.text, ""
            self.parent().style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, self.parent())
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            font = option.font
            font.setPixelSize(11)
            painter.setFont(font)
            width = min(option.rect.width() - 10, painter.fontMetrics().horizontalAdvance(label) + 24)
            badge = QRectF(0, 0, width, 22)
            badge.moveCenter(QRectF(option.rect).center())
            background, foreground = self.DARK_STATUS_COLORS.get(label, self.DARK_STATUS_COLORS["Queued"])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(badge, 11, 11)
            painter.setBrush(QColor(foreground))
            painter.drawEllipse(QRectF(badge.left() + 7, badge.center().y() - 2, 4, 4))
            painter.setPen(QColor(foreground))
            painter.drawText(badge.adjusted(13, 0, -4, 0), Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()
            return
        super().paint(painter, option, index)


class TransferTable(QTableWidget):
    BATCH = 25
    action_requested = Signal(str, str)
    selection_changed = Signal()

    def __init__(self, state: BridgeState) -> None:
        super().__init__(0, 8)
        self.state = state
        self.checked: set[str] = set()
        self._shown: list[tuple | None] = []
        self._ids: list[str] = []
        self._filter = "All transfers"
        self._continuing = False
        self._building = False
        self.itemChanged.connect(self._item_changed)
        self.hovered_row = -1
        self.setItemDelegate(TransferHoverDelegate(self))
        self.setObjectName("transferTable")
        self.setHorizontalHeaderLabels(("Direction", "File name", "Recipients / From", "Progress", "Speed", "ETA", "Status", "Actions"))
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.cellEntered.connect(lambda row, _column: self._hover_row(row))
        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        widths = (150, 180, 210, 140, 90, 90, 112, 120)
        for index, width in enumerate(widths):
            self.setColumnWidth(index, width)
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.horizontalHeaderItem(6).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.horizontalHeaderItem(7).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(260)
        self.refresh("All transfers")

    def invalidate(self) -> None:
        """Forget what is drawn so the next refresh rebuilds every row (theme change)."""
        self._shown = []

    def refresh(self, filter_name: str) -> None:
        # Only rows whose transfer changed are rebuilt (a full rebuild of 1000 rows takes seconds), and at most
        # BATCH of them per pass; the rest follow on the event loop so the window never freezes.
        self._filter = filter_name
        scroll_position = self.verticalScrollBar().value()
        self._hover_row(-1)
        transfers = list(self.state.visible_transfers(filter_name))
        self._ids = [transfer.transfer_id for transfer in transfers]
        wanted = [(transfer, self.state.effective_state(transfer), self.state.paused, self.state.device_name) for transfer in transfers]
        drawn: list = []
        built = 0
        self._building = True
        self.setUpdatesEnabled(False)
        try:
            self.setRowCount(len(transfers))
            for row, transfer in enumerate(transfers):
                if row < len(self._shown) and self._shown[row] == wanted[row]:
                    drawn.append(wanted[row])
                elif built < self.BATCH:
                    self._fill_row(row, transfer)
                    built += 1
                    drawn.append(wanted[row])
                else:
                    drawn.append(None)
        finally:
            self.setUpdatesEnabled(True)
            self._building = False
        self._shown = drawn
        if built >= self.BATCH and None in drawn and not self._continuing:
            self._continuing = True
            QTimer.singleShot(0, self, self._continue_refresh)
        self.checked.intersection_update(transfer.transfer_id for transfer in self.state.transfers)
        self.verticalScrollBar().setValue(scroll_position)
        self.selection_changed.emit()

    def _continue_refresh(self) -> None:
        self._continuing = False
        self.refresh(self._filter)

    def visible_ids(self) -> list[str]:
        return list(self._ids)

    def checked_ids(self) -> list[str]:
        return [transfer.transfer_id for transfer in self.state.transfers if transfer.transfer_id in self.checked]

    def set_all_checked(self, checked: bool) -> None:
        ids = self.visible_ids()
        self.checked.update(ids) if checked else self.checked.difference_update(ids)
        self._building = True
        try:
            for row in range(self.rowCount()):
                item = self.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        finally:
            self._building = False
        self.selection_changed.emit()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if self._building or item.column() != 0:
            return
        transfer_id = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.checked.add(transfer_id)
        else:
            self.checked.discard(transfer_id)
        self.selection_changed.emit()

    def _fill_row(self, row: int, transfer: Transfer) -> None:
        state = self.state.effective_state(transfer)
        receiving = transfer.receiving if transfer.receiving is not None else transfer.source != self.state.device_name
        direction = QTableWidgetItem("Receiving" if receiving else "Sending")
        direction.setIcon(svg_icon("arrow-down-line.svg" if receiving else "arrow-up-line.svg", GREEN if receiving else CYAN, 20))
        direction.setForeground(QColor(current_color(GREEN if receiving else CYAN)))
        direction.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        direction.setCheckState(Qt.CheckState.Checked if transfer.transfer_id in self.checked else Qt.CheckState.Unchecked)
        direction.setData(Qt.ItemDataRole.UserRole, transfer.transfer_id)
        self.setItem(row, 0, direction)
        file_item = QTableWidgetItem(f"{transfer.file_name}\n{transfer.size}")
        file_item.setIcon(svg_icon("folder-open-line.svg" if transfer.kind == "directory" else "file-line.svg", "#b9d4ef", 22))
        file_item.setToolTip(plain_tip(transfer.file_name))
        file_item.setData(Qt.ItemDataRole.UserRole, transfer.transfer_id)
        self.setItem(row, 1, file_item)
        peer = transfer.source if receiving else transfer.destination_label.replace(", ", "\n")
        peer_item = QTableWidgetItem(peer)
        peer_item.setToolTip(plain_tip(f"From: {transfer.source}\nTo: {transfer.destination_label}"))
        self.setItem(row, 2, peer_item)
        progress_cell = QWidget()
        progress_cell.setObjectName("transferCell")
        progress_cell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        progress_cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        progress_row = QHBoxLayout(progress_cell)
        progress_row.setContentsMargins(8, 0, 8, 0)
        progress_row.setSpacing(9)
        progress = TransferProgress()
        progress.setObjectName("thinProgress")
        progress.setTextVisible(False)
        progress.setFixedHeight(14 if QApplication.instance().property("themeName") == "dark" else 9)
        progress.setValue(transfer.progress)
        progress.setProperty("receiving", receiving)
        progress_row.addWidget(progress, 1)
        progress_row.addWidget(QLabel(f"{transfer.progress}%"))
        self.setItem(row, 3, QTableWidgetItem())
        self.setCellWidget(row, 3, progress_cell)
        self.setItem(row, 4, QTableWidgetItem("—" if state in {"Paused", "Cancelled"} else transfer.speed))
        self.setItem(row, 5, QTableWidgetItem("—" if state in {"Paused", "Cancelled"} else transfer.eta))
        status = QTableWidgetItem(state)
        status.setForeground(QColor(current_color(GREEN if state == "Completed" else MUTED if state == "Cancelled" else AMBER)))
        if self.state.paused and transfer.state == "Transferring":
            status.setToolTip("Paused by the global transfer control")
        status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setItem(row, 6, status)
        actions = QWidget()
        actions.setObjectName("transferCell")
        actions.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        actions.setProperty("transferRow", row)
        actions.installEventFilter(self)
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if state not in {"Completed", "Cancelled"}:
            action = "start" if state in {"Queued", "Failed"} else "resume" if state == "Paused" else "pause"
            for command, icon in ((action, "pause-line.svg" if action == "pause" else "play-fill.svg"), ("cancel", "close-line.svg")):
                button = QToolButton()
                button.setObjectName("transferAction")
                button.setProperty("command", command)
                button.setProperty("transferId", transfer.transfer_id)
                button.setProperty("transferRow", row)
                button.setIcon(svg_icon(icon, "#ffaaa4" if command == "cancel" else "#8dd6ff", 18))
                button.setIconSize(QSize(18, 18))
                button.setFixedSize(30, 30)
                button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                button.setAccessibleName(f"{command.capitalize()} {transfer.file_name}")
                button.setToolTip(plain_tip(f"{command.capitalize()} transfer · {transfer.file_name}"))
                if self.state.paused and command in {"start", "resume"}:
                    button.setEnabled(False)
                    button.setToolTip("Resume all transfers in the sidebar first")
                button.clicked.connect(lambda _checked=False, transfer_id=transfer.transfer_id, requested=command: self.action_requested.emit(transfer_id, requested))
                button.installEventFilter(self)
                layout.addWidget(button)
        delete = QToolButton()
        delete.setObjectName("transferAction")
        delete.setProperty("command", "delete")
        delete.setProperty("transferId", transfer.transfer_id)
        delete.setProperty("transferRow", row)
        delete.setIcon(svg_icon("delete-bin-5-line.svg", "#ffaaa4", 18))
        delete.setIconSize(QSize(18, 18))
        delete.setFixedSize(30, 30)
        delete.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        delete.setAccessibleName(f"Delete {transfer.file_name}")
        delete.setToolTip(plain_tip(f"Delete transfer history · {transfer.file_name}"))
        delete.clicked.connect(lambda _checked=False, transfer_id=transfer.transfer_id: self.action_requested.emit(transfer_id, "delete"))
        delete.installEventFilter(self)
        layout.addWidget(delete)
        self.setItem(row, 7, QTableWidgetItem())
        self.setCellWidget(row, 7, actions)
        self.setRowHeight(row, 76)

    def _hover_row(self, row: int) -> None:
        if row == self.hovered_row:
            return
        self.hovered_row = row
        self.viewport().update()

    def eventFilter(self, watched, event) -> bool:
        row = watched.property("transferRow")
        if row is not None:
            if event.type() in (QEvent.Type.Enter, QEvent.Type.FocusIn):
                self._hover_row(row)
            elif event.type() == QEvent.Type.Leave:
                self._hover_row(self.indexAt(self.viewport().mapFromGlobal(QCursor.pos())).row())
        return super().eventFilter(watched, event)

    def leaveEvent(self, event) -> None:
        self._hover_row(-1)
        super().leaveEvent(event)


class BridgeApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.settings = load_settings(CONFIG_PATH, socket.gethostname())
        if QApplication.instance().property("themeName") != self.settings.theme:
            apply_theme(QApplication.instance(), self.settings.theme)
        self.state = BridgeState(device_name=self.settings.device_name, is_server=self.settings.is_server)
        self.selected = {"Design Laptop", "Ubuntu Studio"}
        # shortcut: process controls are a UI preview until multi-device transport is implemented.
        self.bridge_running = False
        self.relay_running = False
        self.cloudflared_ready = False
        self.active_tunnel_url = ""
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(ICONS / "smcstylus-crd-bridge.svg")))
        self.resize(1488, 1058)
        self.setMinimumSize(1180, 820)
        self._build()
        self._refresh_controls()
        self._log("UI preview ready: 20 sample devices, 10 ready files, 20 sample transfers.")
        self._log("Start, Stop, Install and Tunnel actions are simulated; no services are launched.")

    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(16, 0, 16, 18)
        page.setSpacing(14)
        page.addWidget(self._header())

        body = QHBoxLayout()
        body.setSpacing(14)
        main_content = QWidget()
        main_content.setObjectName("scrollContent")
        main_content.setMinimumWidth(1000)
        main_column = QVBoxLayout(main_content)
        main_column.setContentsMargins(0, 0, 0, 0)
        main_column.setSpacing(14)
        send_panel = self._send_panel()
        send_panel.ensurePolished()
        send_panel.setMinimumHeight(max(560, send_panel.minimumSizeHint().height()))
        main_column.addWidget(send_panel, 3)
        transfer_panel = self._transfer_panel()
        transfer_panel.setMinimumHeight(360)
        main_column.addWidget(transfer_panel, 2)
        self.main_scroll = QScrollArea()
        self.main_scroll.setObjectName("contentScroll")
        self.main_scroll.setWidgetResizable(True)
        self.main_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.main_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.main_scroll.viewport().setAutoFillBackground(False)
        self.main_scroll.setWidget(main_content)
        body.addWidget(self.main_scroll, 1)

        sidebar = self._sidebar()
        sidebar.setMinimumHeight(1080)
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("contentScroll")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.viewport().setAutoFillBackground(False)
        self.sidebar_scroll.setFixedWidth(520)
        self.sidebar_scroll.setWidget(sidebar)
        body.addWidget(self.sidebar_scroll)
        page.addLayout(body, 1)

    def _toggle_sidebar(self) -> None:
        visible = not self.sidebar_scroll.isVisible()
        self.sidebar_scroll.setVisible(visible)
        self.sidebar_toggle.setText("Sidebar" if visible else "Show sidebar")
        self.sidebar_toggle.setToolTip("Hide sidebar" if visible else "Show sidebar")

    def _header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(58)
        row = QHBoxLayout(header)
        row.setContentsMargins(8, 0, 8, 0)
        row.setSpacing(14)
        row.addWidget(raw_icon_label("smcstylus-crd-bridge.svg", 38))
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        row.addWidget(title)
        demo = self.mode_badge = QLabel("UI DEMO")
        demo.setObjectName("demoBadge")
        demo.setToolTip("Sample data and simulated service controls. File selection and settings are real.")
        row.addWidget(demo, alignment=Qt.AlignmentFlag.AlignVCenter)
        row.addStretch()
        self.role = QLabel()
        self.role.setObjectName("roleStatus")
        row.addWidget(self.role)
        self.identity = QLabel()
        self.identity.setObjectName("muted")
        self.identity.setMinimumWidth(70)
        self.identity.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        row.addWidget(self.identity)
        self.theme_button = QToolButton()
        self.theme_button.setObjectName("themeSwitch")
        self.theme_button.setText(f"Theme: {THEME_LABELS[self.settings.theme]}")
        self.theme_button.setToolTip("Switch appearance · saved automatically")
        self.theme_button.setAccessibleName("Switch theme")
        self.theme_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        theme_menu = QMenu(self.theme_button)
        group = QActionGroup(theme_menu)
        group.setExclusive(True)
        self.theme_actions = {}
        for name, label in THEME_LABELS.items():
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(name == self.settings.theme)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, chosen=name: self._change_theme(chosen))
            self.theme_actions[name] = action
        self.theme_button.setMenu(theme_menu)
        row.addWidget(self.theme_button)
        self.sidebar_toggle = QToolButton()
        self.sidebar_toggle.setObjectName("sideToggle")
        self.sidebar_toggle.setText("Sidebar")
        self.sidebar_toggle.setToolTip("Hide sidebar")
        self.sidebar_toggle.setAccessibleName("Show or hide sidebar")
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        row.addWidget(self.sidebar_toggle)
        self.window_chrome = attach_window_chrome(self, header, row)
        return header

    def _send_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        column = QVBoxLayout(panel)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(8)
        title = QLabel("Choose recipients")
        title.setObjectName("sectionTitle")
        column.addWidget(title)
        subtitle = self.recipient_hint = QLabel("20 devices · Select recipients to send files through the Studio Relay.")
        subtitle.setObjectName("muted")
        column.addWidget(subtitle)
        self.topology = TopologyWidget(self.state, self.selected)
        self.topology.selection_changed.connect(self._select_device)
        column.addWidget(self.topology)
        self.files_divider = QFrame()
        self.files_divider.setObjectName("divider")
        self.files_divider.setFixedHeight(1)
        column.addWidget(self.files_divider)
        files_title_row = QHBoxLayout()
        files_title = QLabel("Files to send")
        files_title.setObjectName("sectionTitleSmall")
        files_title_row.addWidget(files_title)
        files_title_row.addStretch()
        column.addLayout(files_title_row)
        files = QHBoxLayout()
        files.setSpacing(12)
        composer = QVBoxLayout()
        composer.setSpacing(10)
        self.drop_zone = DropZone()
        self.drop_zone.files_selected.connect(self._add_files)
        composer.addWidget(self.drop_zone, 1)
        self.send_button = QPushButton()
        self.send_button.setObjectName("sendButton")
        set_svg_icon(self.send_button, "send-plane-fill.svg", "#041522", 24)
        self.send_button.setIconSize(QSize(24, 24))
        self.send_button.setFixedHeight(46)
        self.send_button.clicked.connect(self._send)
        composer.addWidget(self.send_button)
        files.addLayout(composer, 3)

        ready = QVBoxLayout()
        ready.setSpacing(8)
        ready_head = QHBoxLayout()
        ready_head.setSpacing(8)
        self.ready_all = QCheckBox()
        self.ready_all.setAccessibleName("Select all ready files")
        self.ready_all.setToolTip("Select all / none")
        self.ready_all.clicked.connect(lambda checked: self.file_list.set_all_checked(checked))
        ready_head.addWidget(self.ready_all)
        self.file_count = QLabel()
        self.file_count.setObjectName("sectionTitleSmall")
        ready_head.addWidget(self.file_count)
        ready_head.addStretch()
        self.ready_remove = QToolButton()
        set_svg_icon(self.ready_remove, "delete-bin-5-line.svg", "#ffaaa4", 18)
        self.ready_remove.setObjectName("removeButton")
        self.ready_remove.setToolTip("Remove selected files from the ready list")
        self.ready_remove.setAccessibleName("Remove selected files from the ready list")
        self.ready_remove.clicked.connect(self._remove_checked_files)
        ready_head.addWidget(self.ready_remove)
        ready.addLayout(ready_head)
        self.file_list = FileList()
        self.file_list.changed.connect(self._refresh_file_count)
        ready.addWidget(self.file_list, 1)
        files.addLayout(ready, 2)
        column.addLayout(files)
        self._refresh_file_count()
        self._refresh_send_button()
        return panel

    def _sidebar(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        column = QVBoxLayout(panel)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(10)
        bridge_header = QHBoxLayout()
        title = QLabel("Bridge")
        title.setObjectName("sectionTitle")
        bridge_header.addWidget(title)
        bridge_header.addStretch()
        self.bridge_status = QLabel()
        bridge_header.addWidget(self.bridge_status)
        column.addLayout(bridge_header)
        bridge_actions = QHBoxLayout()
        self.start_button = QPushButton("Start bridge")
        self.start_button.setObjectName("primaryButton")
        self.start_button.clicked.connect(self._start_bridge)
        self.stop_button = QPushButton("Stop bridge")
        self.stop_button.clicked.connect(self._stop_bridge)
        bridge_actions.addWidget(self.start_button)
        bridge_actions.addWidget(self.stop_button)
        column.addLayout(bridge_actions)
        note = self.service_note = QLabel("Service controls are simulated in this preview.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        column.addWidget(note)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        column.addWidget(divider)
        title = QLabel("Receiving folder")
        title.setObjectName("sectionTitle")
        column.addWidget(title)
        folder_row = QHBoxLayout()
        self.download_path = QLineEdit(self.settings.download_folder)
        self.download_path.setReadOnly(True)
        self.download_path.setCursorPosition(0)
        self.download_path.setToolTip(self.settings.download_folder)
        folder_icon = self.download_path.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        set_svg_icon(folder_icon, "folder-open-line.svg", "#b8d3ef", 22)
        folder_row.addWidget(self.download_path)
        choose = QToolButton()
        set_svg_icon(choose, "folder-open-line.svg", "#b8d3ef", 22)
        choose.setToolTip("Choose receiving folder")
        choose.clicked.connect(self._choose_downloads)
        folder_row.addWidget(choose)
        column.addLayout(folder_row)
        hint = QLabel("Incoming files from any client will be saved here.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.pause = QPushButton("Pause transfers")
        set_svg_icon(self.pause, "pause-line.svg", "#d7e8fa", 24)
        self.pause.clicked.connect(self._toggle_pause)
        column.addWidget(self.pause)
        open_downloads = QPushButton("Open downloads")
        set_svg_icon(open_downloads, "folder-open-line.svg", "#d7e8fa", 24)
        open_downloads.clicked.connect(self._open_downloads)
        column.addWidget(open_downloads)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        column.addWidget(divider)
        relay_header = QHBoxLayout()
        title = QLabel("Relay & tunnel")
        title.setObjectName("sectionTitle")
        relay_header.addWidget(title)
        relay_header.addStretch()
        column.addLayout(relay_header)
        self.relay_status = QLabel()
        self.relay_status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.relay_status.setWordWrap(True)
        self.relay_status.setObjectName("muted")
        column.addWidget(self.relay_status)
        self.relay_details = QLabel()
        self.relay_details.setObjectName("muted")
        self.relay_details.setWordWrap(True)
        column.addWidget(self.relay_details)
        self.tunnel_url = QLineEdit()
        self.tunnel_url.setReadOnly(True)
        self.tunnel_url.setPlaceholderText("Build a tunnel to get its URL")
        self.tunnel_url.setAccessibleName("Public tunnel URL")
        column.addWidget(self.tunnel_url)
        relay_actions = QGridLayout()
        relay_actions.setHorizontalSpacing(8)
        relay_actions.setVerticalSpacing(8)
        self.build_button = QPushButton("Build relay / tunnel")
        self.build_button.setObjectName("accentButton")
        self.build_button.clicked.connect(self._build_tunnel)
        self.destroy_button = QPushButton("Destroy tunnel")
        self.destroy_button.setObjectName("dangerButton")
        self.destroy_button.clicked.connect(self._destroy_tunnel)
        self.install_button = QPushButton("Install Cloudflared")
        self.install_button.clicked.connect(self._install_cloudflared)
        self.copy_url_button = QPushButton("Copy tunnel URL")
        self.copy_url_button.clicked.connect(self._copy_tunnel_url)
        relay_actions.addWidget(self.build_button, 0, 0)
        relay_actions.addWidget(self.destroy_button, 0, 1)
        relay_actions.addWidget(self.install_button, 1, 0)
        relay_actions.addWidget(self.copy_url_button, 1, 1)
        column.addLayout(relay_actions)
        self.cloudflared_status = QLabel()
        self.cloudflared_status.setObjectName("muted")
        self.cloudflared_status.setWordWrap(True)
        column.addWidget(self.cloudflared_status)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        column.addWidget(divider)
        event_row = QHBoxLayout()
        events_title = QLabel("Recent events")
        events_title.setObjectName("sectionTitle")
        event_row.addWidget(events_title)
        event_row.addStretch()
        clear = self.clear_events_button = QPushButton("Clear all")
        clear.setObjectName("linkButton")
        clear.clicked.connect(self._clear_events)
        event_row.addWidget(clear)
        column.addLayout(event_row)
        self.events = QListWidget()
        self.events.setObjectName("eventList")
        self.events.setMinimumHeight(100)
        self.events.setMaximumHeight(180)
        for text, color in (
            ("14:27    Sending Project_Footage.zip\n             to 2 devices", AMBER),
            ("14:24    Receiving Scene_VFX_v12.mov\n             from Ubuntu Studio", AMBER),
            ("14:23    Design Laptop connected", GREEN),
            ("14:22    Office PC connected", GREEN),
            ("14:21    File received: Logo_Final.png", GREEN),
            ("14:18    Studio Relay online", GREEN),
        ):
            item = QListWidgetItem(f"●   {text}")
            item.setToolTip(text.strip())
            item.setData(Qt.ItemDataRole.UserRole, color)
            item.setForeground(QColor(current_color(color)))
            item.setSizeHint(QSize(0, 44))
            self.events.addItem(item)
        column.addWidget(self.events, 1)
        footer = QHBoxLayout()
        self.settings_button = QPushButton("Connection settings")
        self.settings_button.setObjectName("sideButton")
        set_svg_icon(self.settings_button, "settings-line.svg", CYAN, 24)
        self.settings_button.clicked.connect(self._settings)
        footer.addWidget(self.settings_button, 1)
        self.help_button = QPushButton("Help")
        self.help_button.setObjectName("sideButton")
        self.help_button.clicked.connect(lambda: getattr(self, "_show_help", self._about)())
        footer.addWidget(self.help_button)
        self.about_button = QPushButton("About")
        self.about_button.setObjectName("linkButton")
        self.about_button.clicked.connect(self._about)
        footer.addWidget(self.about_button)
        column.addLayout(footer)
        return panel

    def _transfer_panel(self) -> QWidget:
        self.activity_tabs = QTabWidget()
        self.activity_tabs.setObjectName("activityTabs")
        panel = QFrame()
        panel.setObjectName("panel")
        column = QVBoxLayout(panel)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(10)
        header = QHBoxLayout()
        self.transfer_title = QLabel()
        self.transfer_title.setObjectName("sectionTitle")
        header.addWidget(self.transfer_title)
        header.addStretch()
        self.transfer_select_all = QCheckBox("Select all")
        self.transfer_select_all.setAccessibleName("Select all listed transfers")
        header.addWidget(self.transfer_select_all)
        self.delete_selected_button = QPushButton("Delete selected")
        self.delete_selected_button.setObjectName("linkButton")
        set_svg_icon(self.delete_selected_button, "delete-bin-5-line.svg", "#ffaaa4", 18)
        self.delete_selected_button.clicked.connect(self._delete_selected_transfers)
        header.addWidget(self.delete_selected_button)
        self.delete_completed_button = QPushButton("Delete completed")
        self.delete_completed_button.setObjectName("linkButton")
        set_svg_icon(self.delete_completed_button, "delete-bin-5-line.svg", "#ffaaa4", 18)
        self.delete_completed_button.clicked.connect(self._delete_completed_transfers)
        header.addWidget(self.delete_completed_button)
        self.transfer_filter = QComboBox()
        self.transfer_filter.addItems(("All transfers", "Queued", "Transferring", "Paused", "Completed", "Cancelled"))
        combo_popup = self.transfer_filter.view().window()
        combo_popup.setObjectName("comboPopup")
        self.transfer_filter.currentTextChanged.connect(lambda value: self.table.refresh(value))
        header.addWidget(self.transfer_filter)
        column.addLayout(header)
        self.table = TransferTable(self.state)
        self.table.action_requested.connect(self._transfer_action)
        self.table.selection_changed.connect(self._refresh_transfer_selection)
        self.transfer_select_all.clicked.connect(self.table.set_all_checked)
        column.addWidget(self.table)
        self._refresh_transfer_selection()
        self.activity_tabs.addTab(panel, "Transfers")
        log_panel = QFrame()
        log_panel.setObjectName("panel")
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(20, 16, 20, 16)
        log_header = QHBoxLayout()
        log_title = QLabel("Bridge log")
        log_title.setObjectName("sectionTitle")
        log_header.addWidget(log_title)
        log_header.addStretch()
        self.copy_log_button = QPushButton("Copy screen log")
        self.copy_log_button.setObjectName("linkButton")
        set_svg_icon(self.copy_log_button, "file-copy-line.svg", CYAN, 18)
        self.copy_log_button.clicked.connect(lambda: QApplication.clipboard().setText(self.log_view.toPlainText()))
        log_header.addWidget(self.copy_log_button)
        self.clear_log_button = QPushButton("Clear screen log")
        self.clear_log_button.setObjectName("linkButton")
        self.clear_log_button.clicked.connect(self._clear_log)
        log_header.addWidget(self.clear_log_button)
        log_layout.addLayout(log_header)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("bridgeLog")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        self.log_view.setPlaceholderText("Log cleared. New bridge and relay events will appear here.")
        log_layout.addWidget(self.log_view, 1)
        self.activity_tabs.addTab(log_panel, "Bridge log")
        self._refresh_transfer_title()
        return self.activity_tabs

    def _change_theme(self, name: str) -> None:
        if name == self.settings.theme:
            return
        updated = replace(self.settings, theme=name)
        saved = self._persist_settings(updated)
        if not saved:
            self.theme_actions[self.settings.theme].setChecked(True)
            return
        self.settings = updated
        apply_theme(QApplication.instance(), name)
        self.theme_button.setText(f"Theme: {THEME_LABELS[name]}")
        self.theme_actions[name].setChecked(True)
        for widget in self.findChildren(QObject):
            icon_name = widget.property("svgName")
            if icon_name:
                set_svg_icon(widget, icon_name, widget.property("svgColor"), widget.property("svgSize"))
        for card in self.topology.cards:
            card.refresh_status()
        for row in range(self.events.count()):
            item = self.events.item(row)
            color = item.data(Qt.ItemDataRole.UserRole)
            if color:
                item.setForeground(QColor(current_color(color)))
        self.table.invalidate()
        self._refresh_controls()
        self.topology.update()

    def _select_device(self, name: str, selected: bool) -> None:
        if selected:
            self.selected.add(name)
        else:
            self.selected.discard(name)
        self._refresh_send_button()

    def _add_files(self, paths: list[str]) -> None:
        self.file_list.add_paths(paths)
        self._refresh_file_count()

    def _refresh_file_count(self) -> None:
        count, checked = self.file_list.count(), len(self.file_list.checked_paths())
        noun = f"file{'s' if count != 1 else ''}"
        self.file_count.setText(f"{count} {noun} ready" if checked == count else f"{checked} of {count} {noun} selected")
        self.ready_all.setEnabled(count > 0)
        self.ready_all.setChecked(count > 0 and checked == count)
        self.ready_remove.setEnabled(checked > 0)
        self._refresh_send_button()

    def _remove_checked_files(self) -> None:
        checked = self.file_list.checked_paths()
        if checked and confirm_action(self, "Remove selected files?", f"Remove {len(checked)} selected file{'s' if len(checked) != 1 else ''} from the ready list?\nThe files on disk will not be deleted.", "Remove files"):
            self.file_list.remove_paths(set(checked))

    def _refresh_transfer_selection(self) -> None:
        shown, checked = self.table.visible_ids(), self.table.checked
        selected = sum(transfer_id in checked for transfer_id in shown)
        self.transfer_select_all.setEnabled(bool(shown))
        self.transfer_select_all.setChecked(bool(shown) and selected == len(shown))
        self.delete_selected_button.setEnabled(bool(checked))
        self.delete_selected_button.setText(f"Delete selected ({len(checked)})" if checked else "Delete selected")
        self.delete_completed_button.setEnabled(any(transfer.state == "Completed" for transfer in self.state.transfers))

    def _delete_selected_transfers(self) -> None:
        ids = self.table.checked_ids()
        if ids and confirm_action(self, "Delete selected transfers?", f"Remove {len(ids)} transfer{'s' if len(ids) != 1 else ''} from history?\nUnfinished ones are cancelled and their partial received data is deleted. Source files and finished files are not deleted.", "Delete transfers"):
            self._delete_transfers(ids)

    def _delete_completed_transfers(self) -> None:
        ids = [transfer.transfer_id for transfer in self.state.transfers if transfer.state == "Completed"]
        if ids and confirm_action(self, "Delete completed transfers?", f"Remove {len(ids)} completed transfer{'s' if len(ids) != 1 else ''} from history?\nThe received and source files are not deleted.", "Delete completed"):
            self._delete_transfers(ids)

    def _delete_transfers(self, ids: list[str]) -> None:
        gone = set(ids)
        self.state.transfers = [transfer for transfer in self.state.transfers if transfer.transfer_id not in gone]
        self._log(f"Removed {len(gone)} transfers from history (demo).")
        self.table.refresh(self.transfer_filter.currentText())
        self._refresh_transfer_title()

    def _refresh_transfer_title(self) -> None:
        count = len(self.state.transfers)
        self.transfer_title.setText(f"Transfers ({count})")
        self.activity_tabs.setTabText(0, f"Transfers ({count})")

    def _refresh_send_button(self) -> None:
        count, files = len(self.selected), len(self.file_list.checked_paths())
        self.send_button.setText(f"Send {files} file{'s' if files != 1 else ''} to {count} device{'s' if count != 1 else ''}" if files else f"Send to {count} device{'s' if count != 1 else ''}")
        self.send_button.setEnabled(count > 0 and files > 0)

    def _send(self) -> None:
        paths = self.file_list.checked_paths()
        if not paths:
            return
        try:
            queued = self.state.queue_files(paths, self.selected)
        except ValueError as error:
            show_message_dialog(self, APP_NAME, str(error))
            return
        self.file_list.remove_paths(set(paths))
        self.table.refresh(self.transfer_filter.currentText())
        self._refresh_transfer_title()
        self.events.insertItem(0, f"●   Queued {len(queued)} file(s)\n             to {len(self.selected)} devices")
        self._log(f"Queued {len(queued)} file(s) for {len(self.selected)} recipients in the preview.")

    def _toggle_pause(self) -> None:
        self.paused = not self.paused
        self._log("Transfers paused (demo)." if self.paused else "Transfers resumed (demo).")
        self._refresh_controls()

    @property
    def paused(self) -> bool:
        return self.state.paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self.state.paused = value

    def _transfer_action(self, transfer_id: str, action: str) -> None:
        transfer = next((item for item in self.state.transfers if item.transfer_id == transfer_id), None)
        if transfer is None:
            return
        if action == "delete":
            if not confirm_action(self, "Delete transfer?", f"Remove {transfer.file_name} from transfer history?\nCompleted files and sources are kept.\n\nThis is a simulated transfer.", "Delete transfer"):
                return
            self.state.transfers.remove(transfer)
            self._log(f"{transfer.file_name}: removed from history (demo).")
            self.table.refresh(self.transfer_filter.currentText())
            self._refresh_transfer_title()
            return
        if action == "cancel" and not confirm_action(
            self, "Cancel transfer?",
            f"Cancel {transfer.file_name}?\nThe transfer will remain in history as Cancelled. Source files will not be deleted.\n\nThis is a simulated transfer.",
            "Cancel transfer",
        ):
            return
        try:
            updated = self.state.transition_transfer(transfer_id, action)
        except ValueError as error:
            show_message_dialog(self, APP_NAME, str(error))
            return
        self._log(f"{updated.file_name}: {updated.state} (demo).")
        self.table.refresh(self.transfer_filter.currentText())

    def _clear_log(self) -> None:
        if self.log_view.toPlainText() and confirm_action(
            self, "Clear screen log?", "Clear the visible log? This cannot be undone.\nUse Copy screen log first if you want to keep it.\nFiles and transfer history will not change.", "Clear log",
        ):
            self.log_view.clear()

    def _clear_events(self) -> None:
        if self.events.count() and confirm_action(
            self, "Clear recent events?", "Remove the visible recent events?\nTransfers and the Bridge log will not change.", "Clear events",
        ):
            self.events.clear()

    def _choose_downloads(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Receiving folder", self.download_path.text(),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontUseNativeDialog,
        )
        if path:
            updated = replace(self.settings, download_folder=path)
            if not self._persist_settings(updated):
                return
            self.settings = updated
            self.download_path.setText(path)
            self.download_path.setCursorPosition(0)
            self.download_path.setToolTip(path)
            self._log("Receiving folder updated.")

    def _open_downloads(self) -> None:
        path = Path(self.download_path.text())
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _log(self, message: str) -> None:
        self.log_view.appendPlainText(f"{datetime.now():%H:%M:%S}  {message}")

    def _start_bridge(self) -> None:
        if self.bridge_running:
            return
        if self.state.is_server and not self.relay_running:
            self._build_tunnel()
            if not self.relay_running:
                return
        if not self.state.is_server and not self.settings.relay_url:
            self._log("Enter the public relay URL in Connection settings before starting a client.")
            self.activity_tabs.setCurrentIndex(1)
            return
        self.bridge_running = True
        self.paused = False
        self._log("Bridge started (demo).")
        self._refresh_controls()

    def _stop_bridge(self) -> None:
        if not self.bridge_running or not confirm_action(
            self, "Stop bridge?", "Stop this device's bridge?\nThe relay and tunnel will remain available.\nService controls are simulated in this preview.", "Stop bridge",
        ):
            return
        self.bridge_running = False
        self.paused = True
        self._log("Bridge stopped (demo). Transfers paused; relay and tunnel remain available.")
        self._refresh_controls()

    def _install_cloudflared(self) -> None:
        if not confirm_action(
            self, "Install Cloudflared?", "Preview Cloudflared installation?\nThis demo only marks it as ready. No software will be downloaded or installed.", "Install (demo)", destructive=False,
        ):
            return
        self.cloudflared_ready = True
        self._log("Cloudflared marked ready for this demo. No binary was downloaded or installed.")
        self._refresh_controls()

    def _build_tunnel(self) -> None:
        if not self.cloudflared_ready:
            self._log("Cloudflared is needed. Use Install Cloudflared to preview installation first.")
            self.activity_tabs.setCurrentIndex(1)
            return
        if not confirm_action(
            self, "Build relay / tunnel?", "Build the demo relay and tunnel?\nNo public endpoint will be opened; the URL is an example.", "Build (demo)", destructive=False,
        ):
            return
        self.relay_running = True
        self.active_tunnel_url = "wss://studio-relay.example.invalid"
        self._log("Relay and tunnel built (demo). The .invalid URL is an example, not a live endpoint.")
        self._refresh_controls()

    def _destroy_tunnel(self) -> None:
        if not self.relay_running or not confirm_action(
            self, "Destroy relay / tunnel?", "Stop the relay and tunnel and disconnect the bridge?\nThe URL will be cleared. Queued files will be retained.\nService controls are simulated in this preview.", "Destroy tunnel",
        ):
            return
        self.relay_running = False
        self.bridge_running = False
        self.paused = True
        self.active_tunnel_url = ""
        self._log("Relay and tunnel destroyed (demo). Bridge disconnected; queued files are retained.")
        self._refresh_controls()

    def _copy_tunnel_url(self) -> None:
        if self.tunnel_url.text():
            QApplication.clipboard().setText(self.tunnel_url.text())
            self._log("Relay URL copied.")

    def _about(self) -> None:
        show_about_dialog(
            self, f"{APP_NAME} — About",
            f"{APP_NAME}\nVersion {__version__}\n\nMihai Calin SIMION · www.smcstylus.com\n\n"
            "Linux / Windows encrypted file and folder bridge.\n"
            "Pair devices before sending; use Help for setup and recovery.",
        )

    def _settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if not dialog.exec():
            return
        from .services import set_start_at_login
        updated = dialog.settings
        startup_changed = updated.start_at_login != self.settings.start_at_login
        if startup_changed:
            try:
                command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "crd_bridge"]
                set_start_at_login(updated.start_at_login, command)
            except (OSError, ValueError, RuntimeError) as error:
                show_message_dialog(self, APP_NAME, str(error))
                return
        saved = self._persist_settings(updated)
        if not saved:
            if startup_changed:
                try:
                    set_start_at_login(self.settings.start_at_login, command)
                except (OSError, ValueError, RuntimeError):
                    pass
            return
        if saved:
            previous_name = self.state.device_name
            endpoint_changed = any(
                getattr(self.settings, key) != getattr(updated, key)
                for key in ("is_server", "listen_ip", "relay_port", "session", "relay_url", "pairing_key")
            )
            if endpoint_changed:
                self.relay_running = False
                self.active_tunnel_url = ""
            self.settings = updated
            self.state.device_name = self.settings.device_name
            self.state.is_server = self.settings.is_server
            self.state.transfers = [
                replace(
                    transfer,
                    source=self.state.device_name if transfer.source == previous_name else transfer.source,
                    recipients=tuple(self.state.device_name if name == previous_name else name for name in transfer.recipients),
                )
                for transfer in self.state.transfers
            ]
            self.bridge_running = False
            self.paused = True
            self.download_path.setText(self.settings.download_folder)
            self.download_path.setCursorPosition(0)
            self.download_path.setToolTip(self.settings.download_folder)
            self.topology.local.subtitle.setText(self.state.device_name)
            self.table.refresh(self.transfer_filter.currentText())
            self._log(
                "Settings saved. Bridge stopped; rebuild the demo tunnel for the new connection settings."
                if endpoint_changed else "Settings saved. Bridge stopped; relay state retained."
            )
            self._refresh_controls()

    def _refresh_controls(self) -> None:
        bridge_state = "Paused" if self.bridge_running and self.paused else "Running" if self.bridge_running else "Stopped"
        bridge_color = AMBER if self.bridge_running and self.paused else GREEN if self.bridge_running else MUTED
        self.bridge_status.setText(f"●  {bridge_state}")
        self.bridge_status.setStyleSheet(f"color: {current_color(bridge_color)}; font-weight: 600;")
        relay_online = self.relay_running if self.state.is_server else self.bridge_running
        self.relay_status.setText("●  Online" if relay_online else "●  Offline")
        self.relay_status.setStyleSheet(f"color: {current_color(GREEN if relay_online else MUTED)};")
        self.role.setText("Server + Client · Demo" if self.state.is_server else "Client · Demo")
        self.identity.setText(f"This device: {self.state.device_name}")
        self.identity.setToolTip(self.identity.text())
        self.topology.local.status.setText(f"<span style='color:{current_color(bridge_color)}'>●</span>  {bridge_state}")
        relay_state = "Online" if relay_online else "Offline"
        relay_color = GREEN if relay_online else MUTED
        self.topology.relay.set_relay_online(relay_online)
        self.start_button.setEnabled(not self.bridge_running)
        self.stop_button.setEnabled(self.bridge_running)
        self.build_button.setEnabled(self.state.is_server and not self.relay_running)
        self.destroy_button.setEnabled(self.state.is_server and self.relay_running)
        self.install_button.setEnabled(self.state.is_server and not self.cloudflared_ready)
        url = self.active_tunnel_url if self.state.is_server else self.settings.relay_url
        self.copy_url_button.setEnabled(bool(url))
        self.tunnel_url.setText(url)
        self.tunnel_url.setPlaceholderText("Build a tunnel to get its URL" if self.state.is_server else "Set the public relay URL in settings")
        self.tunnel_url.setCursorPosition(0)
        self.tunnel_url.setToolTip(url or "No relay URL")
        self.relay_details.setText(
            f"Listen {self.settings.listen_ip}:{self.settings.relay_port}  ·  Session {self.settings.session}"
            if self.state.is_server else f"Remote relay · Session {self.settings.session}"
        )
        self.cloudflared_status.setText(
            ("Cloudflared: ready (demo)" if self.cloudflared_ready else "Cloudflared: not installed (demo)")
            if self.state.is_server else "Tunnel management is available on the server."
        )
        self.pause.setText("Resume transfers" if self.paused else "Pause transfers")
        set_svg_icon(self.pause, "refresh-line.svg" if self.paused else "pause-line.svg", "#d7e8fa", 24)
        self.table.refresh(self.transfer_filter.currentText())

    def _persist_settings(self, settings) -> bool:
        try:
            save_settings(CONFIG_PATH, settings)
        except (OSError, ValueError):
            show_message_dialog(self, APP_NAME, "Settings could not be saved. Check the values and configuration folder permissions.")
            return False
        return True


STYLESHEET = f"""
* {{ font-family: 'Inter', 'Segoe UI', 'Noto Sans', sans-serif; font-size: 14px; color: {TEXT}; }}
#root, QMainWindow {{ background: {BG}; }}
#scrollContent, #contentScroll {{ background: transparent; }}
#deviceScroll, #deviceList, #deviceScroll > QWidget > QWidget {{ background: transparent; border: 0; }}
#header {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
#themeSwitch {{ padding: 8px 20px 8px 10px; }}
#themeSwitch::menu-indicator {{ image: url({ICONS / 'arrow-down-s-line.svg'}); width: 16px; height: 16px; subcontrol-origin: padding; subcontrol-position: right center; }}
#windowControls QToolButton {{ background: transparent; border: 0; border-radius: 4px; }}
#windowControls QToolButton:hover {{ background: {SURFACE_3}; }}
#windowControls #windowClose:hover {{ background: #493140; color: #ffaaa4; }}
#appTitle {{ font-size: 25px; font-weight: 700; }}
#roleStatus {{ color: {GREEN}; font-weight: 700; padding: 6px 10px; }}
#demoBadge {{ color: {CYAN}; background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 4px; padding: 4px 8px; font-size: 11px; font-weight: 700; }}
#panel {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
#sectionTitle {{ font-size: 18px; font-weight: 700; }}
#sectionTitleSmall {{ font-size: 16px; font-weight: 700; }}
#muted {{ color: {MUTED}; }}
#link {{ color: {CYAN}; }}
#divider {{ background: {BORDER}; border: 0; }}
#topologyCard, #deviceCard {{ background: {SURFACE_2}; border: 1px solid #28516e; border-radius: 8px; }}
#topologyCard {{ border-color: {CYAN}; }}
#deviceCard[selected='true'] {{ border-color: #3689b7; background: #102b40; }}
#deviceCard:hover, #deviceCard[selected='true']:hover, #topologyCard:hover {{ border-color: #71d5ff; background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1c405b, stop:0.5 #15334b, stop:1 #10283c); }}
#deviceGlyph {{ border: 1px solid #2a4b64; border-radius: 8px; background: #122c42; }}
#deviceGlyph[hovered='true'] {{ border-color: #71d5ff; background: #234d68; }}
#deviceName {{ font-weight: 700; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border: 1px solid #607d98; border-radius: 3px; background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {CYAN}; border-color: {CYAN}; image: url({ICONS / 'checkbox-circle-fill.svg'}); }}
QCheckBox::indicator:disabled {{ background: #0a1926; border-color: #2a4155; }}
QTableWidget::indicator {{ width: 18px; height: 18px; border: 1px solid #607d98; border-radius: 3px; background: {SURFACE_2}; }}
QTableWidget::indicator:checked {{ background: {CYAN}; border-color: {CYAN}; image: url({ICONS / 'checkbox-circle-fill.svg'}); }}
#dropZone {{ background: #0a1a29; border: 1px dashed {CYAN}; border-radius: 8px; }}
#dropZone:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #173950, stop:1 #0d2538); border-color: #8edbff; }}
#fileList, #eventList {{ background: transparent; border: 0; outline: 0; }}
#fileList::item {{ background: {SURFACE_2}; border-bottom: 1px solid {BORDER}; padding: 7px 10px; }}
#removeButton {{ background: transparent; border: 0; padding: 2px; }}
#removeButton:hover, #removeButton:focus {{ background: #3c3444; border-radius: 4px; }}
#fileRow:hover, #eventList::item:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1c405b, stop:1 #112b41); }}
#transferCell {{ background: transparent; }}
#eventList::item {{ border: 0; padding: 5px 2px; }}
QPushButton, QToolButton {{ background: {SURFACE_2}; border: 1px solid #33536e; border-radius: 6px; padding: 10px 14px; text-align: left; }}
QPushButton:hover, QToolButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #234761, stop:1 #122c42); border-color: #71d5ff; }}
QPushButton:focus, QToolButton:focus {{ border-color: #8edbff; }}
QPushButton:pressed, QToolButton:pressed {{ background: #214866; border-color: #b6eaff; }}
QPushButton:disabled {{ color: #567087; background: #0a1926; }}
#sendButton {{ min-height: 42px; background: {CYAN}; color: #041522; border: 0; font-size: 17px; font-weight: 800; text-align: center; }}
#sendButton:hover {{ background: #58c1ff; }}
#sideButton {{ min-height: 34px; font-size: 16px; font-weight: 600; }}
#footerButton {{ min-height: 34px; color: {CYAN}; border: 0; border-top: 1px solid {BORDER}; border-radius: 0; font-weight: 700; }}
#linkButton {{ color: {CYAN}; border: 0; background: transparent; padding: 4px; }}
#linkButton:hover, #linkButton:focus {{ color: #a1e4ff; background: #173950; }}
#transferAction {{ padding: 0; border: 1px solid #33536e; border-radius: 6px; background: #10283c; }}
#transferAction:hover, #transferAction:focus {{ border-color: #71d5ff; background: #234d68; }}
#transferAction[command='cancel']:hover {{ border-color: #ffaaa4; background: #493140; }}
#transferAction:disabled {{ background: #0a1926; border-color: {BORDER}; }}
QLineEdit, QComboBox, QSpinBox {{ background: {SURFACE_2}; border: 1px solid #33536e; border-radius: 6px; padding: 9px 10px; selection-background-color: {CYAN}; selection-color: #041522; }}
QAbstractItemView {{ background: {SURFACE_2}; color: {TEXT}; alternate-background-color: {SURFACE}; selection-background-color: {CYAN}; selection-color: #041522; }}
QAbstractItemView::item:selected {{ background: {CYAN}; color: #041522; }}
QFileDialog QTreeView, QFileDialog QListView {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
QFileDialog QTreeView::item, QFileDialog QListView::item {{ min-height: 26px; }}
QFileDialog QHeaderView {{ background: {SURFACE_2}; }}
QMenu {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
QMenu::item {{ padding: 9px 24px; }}
QMenu::item:selected {{ background: {CYAN}; color: #041522; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
QComboBox {{ min-width: 160px; }}
QComboBox::drop-down {{ border: 0; width: 26px; }}
QComboBox::down-arrow {{ image: url({ICONS / 'arrow-down-s-line.svg'}); width: 16px; height: 16px; }}
QSpinBox {{ padding-right: 28px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 24px; background: {SURFACE_3}; border-left: 1px solid {BORDER}; }}
QSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QSpinBox::up-arrow {{ image: url({ICONS / 'arrow-up-s-line.svg'}); width: 16px; height: 16px; }}
QSpinBox::down-arrow {{ image: url({ICONS / 'arrow-down-s-line.svg'}); width: 16px; height: 16px; }}
#comboPopup {{ background: {SURFACE_2}; border: 1px solid #33536e; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; color: {TEXT}; border: 0; outline: 0; selection-background-color: {CYAN}; selection-color: #041522; }}
QComboBox QAbstractItemView::item {{ min-height: 32px; padding: 5px 10px; }}
QTableWidget {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 6px; outline: 0; }}
QHeaderView::section {{ background: {SURFACE_2}; color: {MUTED}; border: 0; border-bottom: 1px solid {BORDER}; padding: 10px 8px; font-weight: 700; }}
QTableWidget::item {{ border-bottom: 1px solid {BORDER}; padding: 8px; }}
QTableWidget::item:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1c405b, stop:1 #112b41); }}
QProgressBar {{ background: #33485b; border: 0; border-radius: 4px; }}
QProgressBar::chunk {{ background: {CYAN}; border-radius: 5px; }}
QProgressBar[receiving='true']::chunk {{ background: {GREEN}; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #31506a; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {{ background: #5dcaff; border: 1px solid #a3e5ff; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: {BG}; height: 8px; }}
QScrollBar::handle:horizontal {{ background: #31506a; border-radius: 4px; min-width: 32px; }}
QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {{ background: #5dcaff; border: 1px solid #a3e5ff; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QDialog {{ background: {SURFACE}; }}
#framelessDialog {{ background: transparent; }}
#dialogShell {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
#dialogContent {{ background: transparent; }}
#dialogTitle {{ font-size: 16px; font-weight: 700; }}
#primaryButton {{ background: {CYAN}; color: #041522; font-weight: 700; }}
#primaryButton:disabled {{ background: {SURFACE_2}; color: #718aa1; }}
#accentButton {{ color: {CYAN}; border-color: #286994; }}
#accentButton:disabled, #dangerButton:disabled {{ color: #718aa1; border-color: {BORDER}; }}
#dangerButton {{ color: #ffaaa4; }}
#bridgeLog {{ background: {BG}; color: #b9d3ee; border: 1px solid {BORDER}; border-radius: 6px; padding: 10px; font-family: 'DejaVu Sans Mono', 'Consolas', monospace; font-size: 12px; }}
#chatDevices, #chatHistory {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 6px; }}
#chatDevices::item {{ padding: 10px; border-bottom: 1px solid {BORDER}; }}
#chatDevices::item:hover {{ background: #173950; }}
#chatOutgoing, #chatIncoming {{ border-radius: 10px; padding: 9px 12px; }}
#chatOutgoing {{ background: {CYAN}; color: #041522; }}
#chatIncoming {{ background: {SURFACE_2}; border: 1px solid {BORDER}; }}
QTabWidget::pane {{ border: 0; }}
QTabBar::tab {{ background: {BG}; color: {MUTED}; border: 1px solid {BORDER}; border-bottom: 0; padding: 10px 20px; margin-right: 5px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar::tab:selected {{ background: {SURFACE}; color: {CYAN}; border-top: 2px solid {CYAN}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
"""


# Alpha belongs to surfaces only; text and controls retain their full opacity.
GLASS_STYLES = {
    "blue_light": """
        QMainWindow { background: transparent; }
        #root { background: rgba(230,242,248,64); }
        #header { background: rgba(239,248,253,230); }
        #panel { background: rgba(245,249,252,185); border-color: rgba(255,255,255,230); border-radius: 14px; }
        #deviceCard, #topologyCard { background: #ffffff; border-radius: 12px; }
        #deviceCard[selected='true'] { background: rgba(214,234,255,200); }
        #deviceGlyph { background: rgba(225,238,249,180); }
        #dropZone { background: rgba(245,251,255,145); }
        #fileList::item { background: #ffffff; }
        QTableWidget { background: rgba(250,253,255,150); }
        QHeaderView::section { background: rgba(220,235,247,220); }
        #bridgeLog { background: rgba(248,253,255,165); }
        QLineEdit, QComboBox, QSpinBox { background: rgba(255,255,255,210); }
        #sendButton, #primaryButton:enabled { background: #2671e5; }
        #sendButton:hover, #primaryButton:enabled:hover { background: #2167d5; }
        QProgressBar::chunk { background: #2671e5; }
    """,
    "dark_matte": """
        #root { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #212429, stop:0.32 #292934, stop:0.55 #46384e, stop:0.78 #325563, stop:1 #4a4142); }
        #header { background: rgba(33,36,41,185); }
        #panel { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(61,62,68,180), stop:1 rgba(41,41,49,180)); border-color: rgba(143,140,158,50); border-radius: 14px; }
        #deviceCard, #topologyCard { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(72,71,82,150), stop:1 rgba(37,40,46,190)); border-radius: 12px; }
        #deviceCard[selected='true'] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(78,65,103,130), stop:1 rgba(42,67,76,180)); }
        #deviceGlyph { background: rgba(107,94,151,65); border-color: rgba(173,165,205,65); }
        #dropZone { background: rgba(37,39,46,110); border-radius: 12px; }
        #fileList::item { background: rgba(52,55,62,140); }
        QTableWidget { background: rgba(37,39,46,140); }
        QHeaderView::section { background: rgba(58,58,67,180); }
        #bridgeLog { background: rgba(29,29,36,155); }
        QLineEdit, QComboBox, QSpinBox { background: rgba(49,49,59,180); }
        #sendButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #00b9ef, stop:1 #24c9d8); }
        #sendButton:hover { background: #56d4ee; }
        QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00b9ef, stop:1 #65cddd); }
    """,
    "dark": """
        #root { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #111111, stop:0.6 #161616, stop:1 #25201c); }
        #header { background: rgba(17,17,17,230); }
        #panel { background: rgba(27,27,27,240); border-radius: 14px; }
        #deviceCard, #topologyCard { background: rgba(35,35,35,235); border-radius: 12px; }
        #fileList::item { background: rgba(35,35,35,235); }
        QTableWidget { background: rgba(27,27,27,235); }
    """,
}


def apply_theme(app: QApplication, name: str = "blue") -> None:
    stylesheet = theme_stylesheet(STYLESHEET, name)
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    app.setProperty("themeName", name)
    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, SURFACE),
        (QPalette.ColorRole.WindowText, TEXT),
        (QPalette.ColorRole.Base, SURFACE_2),
        (QPalette.ColorRole.AlternateBase, SURFACE),
        (QPalette.ColorRole.Text, TEXT),
        (QPalette.ColorRole.Button, SURFACE_2),
        (QPalette.ColorRole.ButtonText, TEXT),
        (QPalette.ColorRole.Highlight, CYAN),
        (QPalette.ColorRole.HighlightedText, "#041522"),
        (QPalette.ColorRole.ToolTipBase, SURFACE_2),
        (QPalette.ColorRole.ToolTipText, TEXT),
        (QPalette.ColorRole.PlaceholderText, MUTED),
        (QPalette.ColorRole.Link, CYAN),
        (QPalette.ColorRole.Light, BORDER),
        (QPalette.ColorRole.Mid, BORDER),
        (QPalette.ColorRole.Dark, BG),
    ):
        palette.setColor(role, QColor(theme_color(color, name)))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(theme_color("#718aa1", name)))
    app.setPalette(palette)
    stylesheet += GLASS_STYLES.get(name, "")
    available = desktop_transparency_available(app.platformName())
    app.setProperty("desktopTransparency", available)
    if name == "blue_light" and not available:
        stylesheet += "#root { background: #dceaf0; }"
    app.setStyleSheet(stylesheet)


def main() -> None:
    import argparse
    from .live import LiveBridge
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo", action="store_true", help="Show sample data without network services")
    parser.add_argument("--profile", type=Path, help="Separate configuration and device identity directory")
    parser.add_argument("--upload", nargs="+", default=[], help="Stage files or folders to send")
    args = parser.parse_args()
    global CONFIG_PATH
    if args.profile is not None:
        CONFIG_PATH = args.profile.expanduser().absolute() / "settings.json"
    # A native Qt crash otherwise leaves no Python traceback at all.
    import faulthandler
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    crash_log = (CONFIG_PATH.parent / "crash.log").open("a", encoding="utf-8")
    # Current thread only: dumping idle worker threads can fault again and lose the stack.
    faulthandler.enable(crash_log, all_threads=False)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(ICONS / "smcstylus-crd-bridge.svg")))
    apply_theme(app)
    instance = None
    if not args.demo:
        from .instance import Instance
        instance = Instance(CONFIG_PATH.parent)
        if not instance.primary:
            instance.forward([str(Path(path).absolute()) for path in args.upload])
            return
    window = BridgeApp() if args.demo else LiveBridge(CONFIG_PATH.parent)
    if instance is not None:
        def receive_uploads(paths):
            if paths:
                window._add_files(paths)
            window.showNormal()
            window.raise_()
            window.activateWindow()
        instance.uploads.connect(receive_uploads)
        app.aboutToQuit.connect(instance.close)
    if args.upload:
        window._add_files(args.upload)
    window.show()
    raise SystemExit(app.exec())
