# SMCstylus CRD Bridge – frameless window header, resizing and dialogs.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget


class WindowChrome(QObject):
    def __init__(self, window: QWidget, header: QWidget, row: QHBoxLayout) -> None:
        super().__init__(window)
        self.window = window
        self.drag_origin: QPoint | None = None
        self.drag_offset: QPoint | None = None
        self.resize_origin: QPoint | None = None
        self.resize_rect = QRect()
        self.resize_edges = Qt.Edge(0)
        self.drag_targets = [header, *header.findChildren(QLabel)]
        for target in self.drag_targets:
            target.installEventFilter(self)

        controls = QWidget(header)
        controls.setObjectName("windowControls")
        buttons = QHBoxLayout(controls)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(0)
        self.buttons = {}
        for name, text, callback in (
            ("Minimize", "−", window.showMinimized),
            ("Maximize", "□", self.toggle_maximized),
            ("Close", "×", window.close),
        ):
            button = QToolButton(controls)
            button.setObjectName(f"window{name}")
            button.setText(text)
            button.setToolTip(f"{name} window")
            button.setAccessibleName(f"{name} window")
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setFixedSize(28, 30)
            button.setStyleSheet("padding: 0; font-size: 17px;")
            button.clicked.connect(callback)
            buttons.addWidget(button)
            self.buttons[name] = button
        controls.setFixedWidth(84)
        row.addWidget(controls)

        self.handles = {}
        left, top, right, bottom = Qt.Edge.LeftEdge, Qt.Edge.TopEdge, Qt.Edge.RightEdge, Qt.Edge.BottomEdge
        for edges, cursor in (
            (left, Qt.CursorShape.SizeHorCursor), (right, Qt.CursorShape.SizeHorCursor),
            (top, Qt.CursorShape.SizeVerCursor), (bottom, Qt.CursorShape.SizeVerCursor),
            (left | top, Qt.CursorShape.SizeFDiagCursor), (right | bottom, Qt.CursorShape.SizeFDiagCursor),
            (right | top, Qt.CursorShape.SizeBDiagCursor), (left | bottom, Qt.CursorShape.SizeBDiagCursor),
        ):
            handle = QWidget(window)
            handle.setObjectName("windowResizeHandle")
            # Alpha zero makes a frameless window's empty edges click-through on Windows.
            handle.setStyleSheet("background: rgba(255,255,255,0.004);")
            handle.setCursor(cursor)
            handle.installEventFilter(self)
            self.handles[handle] = edges
        window.installEventFilter(self)
        self._sync_window_state()

    def toggle_maximized(self) -> None:
        if self.window.isMaximized():
            self.window.showNormal()
        else:
            self.window.showMaximized()

    def _sync_window_state(self) -> None:
        maximized = self.window.isMaximized()
        button = self.buttons["Maximize"]
        button.setText("❐" if maximized else "□")
        label = "Restore window" if maximized else "Maximize window"
        button.setToolTip(label)
        button.setAccessibleName(label)
        width, height, edge = self.window.width(), self.window.height(), 6
        for handle, edges in self.handles.items():
            left = bool(edges & Qt.Edge.LeftEdge)
            right = bool(edges & Qt.Edge.RightEdge)
            top = bool(edges & Qt.Edge.TopEdge)
            bottom = bool(edges & Qt.Edge.BottomEdge)
            x = 0 if left else width - edge if right else edge
            y = 0 if top else height - edge if bottom else edge
            handle.setGeometry(x, y, edge if left or right else width - edge * 2,
                               edge if top or bottom else height - edge * 2)
            handle.setVisible(not maximized and not self.window.isFullScreen())
            handle.raise_()

    def _resize_fallback(self, position: QPoint) -> None:
        delta = position - self.resize_origin
        rect = QRect(self.resize_rect)
        if self.resize_edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            width = rect.width() + (-delta.x() if self.resize_edges & Qt.Edge.LeftEdge else delta.x())
            width = max(self.window.minimumWidth(), min(self.window.maximumWidth(), width))
            if self.resize_edges & Qt.Edge.LeftEdge:
                rect.setLeft(rect.right() - width + 1)
            else:
                rect.setWidth(width)
        if self.resize_edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            height = rect.height() + (-delta.y() if self.resize_edges & Qt.Edge.TopEdge else delta.y())
            height = max(self.window.minimumHeight(), min(self.window.maximumHeight(), height))
            if self.resize_edges & Qt.Edge.TopEdge:
                rect.setTop(rect.bottom() - height + 1)
            else:
                rect.setHeight(height)
        self.window.setGeometry(rect)

    def eventFilter(self, watched, event) -> bool:
        if not hasattr(self, "window"):
            return False
        kind = event.type()
        if watched is self.window and kind in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.WindowStateChange):
            self._sync_window_state()
        if watched in self.drag_targets and kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = self.drag_offset = None
            self.toggle_maximized()
            return True
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            native = self.window.windowHandle()
            if watched in self.handles:
                edges = self.handles[watched]
                if native is None or not native.startSystemResize(edges):
                    self.resize_origin = event.globalPosition().toPoint()
                    self.resize_rect = self.window.geometry()
                    self.resize_edges = edges
                return True
            if watched in self.drag_targets:
                self.drag_origin = event.globalPosition().toPoint()
                self.drag_offset = None if self.window.isMaximized() else self.drag_origin - self.window.pos()
                return True
        if kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            if self.resize_origin is not None:
                self._resize_fallback(event.globalPosition().toPoint())
                return True
            if self.drag_origin is not None:
                # A native move grab on press prevents some window managers from delivering double-clicks.
                if (event.globalPosition().toPoint() - self.drag_origin).manhattanLength() < QApplication.startDragDistance():
                    return True
                self.drag_origin = None
                native = self.window.windowHandle()
                if native is not None and native.startSystemMove():
                    self.drag_offset = None
                    return True
            if self.drag_offset is not None:
                self.window.move(event.globalPosition().toPoint() - self.drag_offset)
                return True
        if kind == QEvent.Type.MouseButtonRelease:
            self.resize_origin = self.drag_origin = self.drag_offset = None
        return super().eventFilter(watched, event)


def attach_window_chrome(window: QWidget, header: QWidget, row: QHBoxLayout) -> WindowChrome:
    return WindowChrome(window, header, row)


def show_about_dialog(parent: QWidget, title: str, text: str) -> None:
    dialog = FramelessDialog(title, parent)
    dialog.setMinimumWidth(460)
    message = QLabel(text)
    message.setWordWrap(True)
    message.setTextFormat(Qt.TextFormat.PlainText)
    dialog.content_layout.addWidget(message)
    dialog.exec()


def show_message_dialog(parent: QWidget, title: str, text: str) -> None:
    dialog = FramelessDialog(title, parent)
    dialog.setMinimumWidth(420)
    message = QLabel(text)
    message.setTextFormat(Qt.TextFormat.PlainText)
    message.setWordWrap(True)
    dialog.content_layout.addWidget(message)
    row = QHBoxLayout()
    row.addStretch()
    confirm = QToolButton()
    confirm.setText("OK")
    confirm.setObjectName("primaryButton")
    confirm.clicked.connect(dialog.accept)
    row.addWidget(confirm)
    dialog.content_layout.addLayout(row)
    dialog.exec()


class FramelessDialog(QDialog):
    """Application-owned dialog with the same movable chrome as the main window."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("framelessDialog")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(title)
        # A closed dialog left alive would be freed by Python's garbage collector
        # (dialog <-> chrome cycle) at an arbitrary point, deleting Qt objects
        # mid-event and crashing; let Qt delete it at a safe point instead.
        self.finished.connect(self.deleteLater)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)
        shell = QFrame()
        shell.setObjectName("dialogShell")
        outer.addWidget(shell)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(52)
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 0, 8, 0)
        row.setSpacing(10)
        icon = QLabel()
        icon.setPixmap((parent.windowIcon() if parent is not None else QApplication.windowIcon()).pixmap(28, 28))
        icon.setFixedSize(28, 28)
        row.addWidget(icon)
        heading = QLabel(title)
        heading.setObjectName("dialogTitle")
        row.addWidget(heading)
        row.addStretch()
        self.window_chrome = attach_window_chrome(self, header, row)
        shell_layout.addWidget(header)
        self.content = QWidget()
        self.content.setObjectName("dialogContent")
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(20, 18, 20, 20)
        self.content_layout.setSpacing(12)
        shell_layout.addWidget(self.content, 1)
