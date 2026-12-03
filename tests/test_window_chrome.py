# SMCstylus CRD Bridge – tests for window chrome.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QToolButton, QVBoxLayout, QWidget

from crd_bridge.window_chrome import attach_window_chrome


class WindowChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.window.setMinimumSize(300, 200)
        self.window.resize(600, 400)
        root = QWidget()
        self.window.setCentralWidget(root)
        page = QVBoxLayout(root)
        self.header = QFrame()
        self.header.setFixedHeight(58)
        row = QHBoxLayout(self.header)
        self.title = QLabel("Application")
        row.addWidget(self.title)
        row.addStretch()
        self.theme = QToolButton()
        self.theme.setText("Theme")
        row.addWidget(self.theme)
        self.chrome = attach_window_chrome(self.window, self.header, row)
        page.addWidget(self.header)
        page.addStretch()
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def mouse_event(self, target, kind, global_position, button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton) -> None:
        event = QMouseEvent(kind, QPointF(target.mapFromGlobal(global_position)), QPointF(global_position), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(target, event)

    def test_buttons_are_compact_keyboard_accessible_and_change_window_state(self) -> None:
        for button in self.chrome.buttons.values():
            self.assertEqual(button.width(), 28)
            self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.StrongFocus)
            self.assertTrue(button.accessibleName())
        maximize = self.chrome.buttons["Maximize"]
        maximize.setFocus()
        QTest.keyClick(maximize, Qt.Key.Key_Space)
        self.assertTrue(self.window.isMaximized())
        self.assertEqual(maximize.accessibleName(), "Restore window")
        self.assertTrue(all(not handle.isVisible() for handle in self.chrome.handles))
        QTest.keyClick(maximize, Qt.Key.Key_Space)
        self.assertFalse(self.window.isMaximized())
        self.assertEqual(maximize.accessibleName(), "Maximize window")
        self.chrome.buttons["Minimize"].click()
        self.assertTrue(self.window.isMinimized())
        self.window.showNormal()
        self.chrome.buttons["Close"].click()
        self.assertFalse(self.window.isVisible())

    def test_header_and_label_drag_request_native_move_but_controls_do_not(self) -> None:
        native = Mock()
        native.startSystemMove.return_value = True
        with patch.object(self.window, "windowHandle", return_value=native):
            QTest.mouseClick(self.header, Qt.MouseButton.LeftButton, pos=QPoint(200, 20))
            QTest.mouseClick(self.title, Qt.MouseButton.LeftButton)
            native.startSystemMove.assert_not_called()
            for target in (self.header, self.title):
                start = target.mapToGlobal(QPoint(10, 10))
                self.mouse_event(target, QEvent.Type.MouseButtonPress, start)
                self.mouse_event(target, QEvent.Type.MouseMove, start + QPoint(QApplication.startDragDistance() + 1, 0), Qt.MouseButton.NoButton)
                self.mouse_event(target, QEvent.Type.MouseButtonRelease, start, buttons=Qt.MouseButton.NoButton)
            self.assertEqual(native.startSystemMove.call_count, 2)
            QTest.mouseClick(self.theme, Qt.MouseButton.LeftButton)
            self.assertEqual(native.startSystemMove.call_count, 2)
        QTest.mouseDClick(self.title, Qt.MouseButton.LeftButton)
        self.assertTrue(self.window.isMaximized())
        QTest.mouseDClick(self.header, Qt.MouseButton.LeftButton, pos=QPoint(200, 20))
        self.assertFalse(self.window.isMaximized())

    def test_small_movement_does_not_grab_mouse_or_prevent_double_click(self) -> None:
        native = Mock()
        native.startSystemMove.return_value = True
        start = self.title.mapToGlobal(QPoint(10, 10))
        position = self.window.pos()
        with patch.object(self.window, "windowHandle", return_value=native):
            self.mouse_event(self.title, QEvent.Type.MouseButtonPress, start)
            self.mouse_event(self.title, QEvent.Type.MouseMove, start + QPoint(QApplication.startDragDistance() - 1, 0), Qt.MouseButton.NoButton)
            native.startSystemMove.assert_not_called()
            self.assertEqual(self.window.pos(), position)
            self.mouse_event(self.title, QEvent.Type.MouseButtonRelease, start, buttons=Qt.MouseButton.NoButton)
            self.assertIsNone(self.chrome.drag_origin)
            self.assertIsNone(self.chrome.drag_offset)
            self.mouse_event(self.title, QEvent.Type.MouseButtonPress, start)
            self.mouse_event(self.title, QEvent.Type.MouseButtonDblClick, start)
            self.assertTrue(self.window.isMaximized())
            native.startSystemMove.assert_not_called()
            self.assertIsNone(self.chrome.drag_origin)
            self.assertIsNone(self.chrome.drag_offset)

    def test_all_edges_and_corners_request_native_resize_and_follow_geometry(self) -> None:
        native = Mock()
        native.startSystemResize.return_value = True
        with patch.object(self.window, "windowHandle", return_value=native):
            for handle, edges in self.chrome.handles.items():
                with self.subTest(edges=edges):
                    self.assertTrue(handle.isVisible())
                    handle.ensurePolished()
                    self.assertEqual(handle.palette().color(QPalette.ColorRole.Window).alpha(), 1)
                    QTest.mouseClick(handle, Qt.MouseButton.LeftButton)
                    native.startSystemResize.assert_called_with(edges)
        self.assertEqual(native.startSystemResize.call_count, 8)
        self.window.resize(700, 500)
        self.app.processEvents()
        for handle, edges in self.chrome.handles.items():
            self.assertTrue(self.window.rect().contains(handle.geometry()))
            if edges & Qt.Edge.RightEdge:
                self.assertEqual(handle.geometry().right(), 699)
            if edges & Qt.Edge.BottomEdge:
                self.assertEqual(handle.geometry().bottom(), 499)

    def test_move_falls_back_when_system_operation_is_unavailable(self) -> None:
        native = Mock()
        native.startSystemMove.return_value = False
        start = self.title.mapToGlobal(QPoint(10, 10))
        position = self.window.pos()
        with patch.object(self.window, "windowHandle", return_value=native):
            self.mouse_event(self.title, QEvent.Type.MouseButtonPress, start)
            self.mouse_event(self.title, QEvent.Type.MouseMove, start + QPoint(25, 18), Qt.MouseButton.NoButton)
            self.mouse_event(self.title, QEvent.Type.MouseButtonRelease, start + QPoint(25, 18), buttons=Qt.MouseButton.NoButton)
        self.assertEqual(self.window.pos(), position + QPoint(25, 18))
        self.assertIsNone(self.chrome.drag_offset)

    def test_resize_fallback_preserves_opposite_corner_and_minimum_size(self) -> None:
        native = Mock()
        native.startSystemResize.return_value = False
        handle = next(handle for handle, edges in self.chrome.handles.items() if edges == Qt.Edge.TopEdge | Qt.Edge.LeftEdge)
        start = handle.mapToGlobal(QPoint(2, 2))
        opposite = self.window.geometry().bottomRight()
        with patch.object(self.window, "windowHandle", return_value=native):
            self.mouse_event(handle, QEvent.Type.MouseButtonPress, start)
            self.mouse_event(handle, QEvent.Type.MouseMove, start + QPoint(900, 900), Qt.MouseButton.NoButton)
            self.mouse_event(handle, QEvent.Type.MouseButtonRelease, start + QPoint(900, 900), buttons=Qt.MouseButton.NoButton)
        self.assertEqual(self.window.geometry().bottomRight(), opposite)
        self.assertEqual(self.window.size(), self.window.minimumSize())
        self.assertIsNone(self.chrome.resize_origin)

    def test_resize_fallback_respects_maximum_size_from_bottom_right(self) -> None:
        native = Mock()
        native.startSystemResize.return_value = False
        self.window.setMaximumSize(650, 450)
        handle = next(handle for handle, edges in self.chrome.handles.items() if edges == Qt.Edge.BottomEdge | Qt.Edge.RightEdge)
        start = handle.mapToGlobal(QPoint(2, 2))
        position = self.window.pos()
        with patch.object(self.window, "windowHandle", return_value=native):
            self.mouse_event(handle, QEvent.Type.MouseButtonPress, start)
            self.mouse_event(handle, QEvent.Type.MouseMove, start + QPoint(900, 900), Qt.MouseButton.NoButton)
            self.mouse_event(handle, QEvent.Type.MouseButtonRelease, start + QPoint(900, 900), buttons=Qt.MouseButton.NoButton)
        self.assertEqual(self.window.pos(), position)
        self.assertEqual(self.window.size(), self.window.maximumSize())


if __name__ == "__main__":
    unittest.main()


class DialogLifetimeTest(unittest.TestCase):
    def test_closed_dialogs_are_deleted_by_qt_not_left_for_the_garbage_collector(self):
        import gc
        import shiboken6
        from PySide6.QtCore import QTimer
        from crd_bridge.desktop import confirm_action
        from crd_bridge.window_chrome import FramelessDialog

        app = QApplication.instance() or QApplication([])
        owner = QMainWindow()
        QTimer.singleShot(0, lambda: [dialog.reject() for dialog in owner.findChildren(FramelessDialog)])
        confirm_action(owner, "Build public tunnel?", "Expose the relay?", "Build tunnel", destructive=False)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        self.assertEqual(owner.findChildren(FramelessDialog), [])
        # A collector-run C++ delete can happen inside any event dispatch and crash Qt.
        gc.collect()
        gc.set_debug(gc.DEBUG_SAVEALL)
        try:
            gc.collect()
            alive = [item for item in gc.garbage if isinstance(item, shiboken6.Shiboken.Object) and shiboken6.isValid(item)]
        finally:
            gc.set_debug(0)
            gc.garbage.clear()
        self.assertEqual(alive, [])
        owner.deleteLater()
