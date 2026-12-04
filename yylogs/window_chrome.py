# SPDX-License-Identifier: GPL-3.0-or-later
"""Window controls for the workbench's integrated desktop toolbar."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QFrame, QWidget

from yylogs.icons import icon
from yylogs.ui_theme import widget_theme


class WindowToolbar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self._press = None
        self._move_offset = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.childAt(event.position().toPoint()) is None:
            self._press = event.globalPosition().toPoint()
            self._move_offset = None
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None or not (event.buttons() & Qt.LeftButton):
            super().mouseMoveEvent(event)
            return
        cursor = event.globalPosition().toPoint()
        if self._move_offset is None:
            if (cursor - self._press).manhattanLength() < QApplication.startDragDistance():
                event.accept()
                return
            window = self.window()
            frame = window.frameGeometry()
            if window.isMaximized():
                # Restore under the same horizontal point of the drag area.
                x_ratio = (self._press.x() - frame.left()) / max(frame.width(), 1)
                y = self._press.y() - frame.top()
                window.showNormal()
                window.move(cursor - QPoint(round(window.width() * x_ratio), y))
                frame = window.frameGeometry()
                self._press = cursor
            handle = window.windowHandle()
            if handle is not None and handle.startSystemMove():
                self._press = None
                event.accept()
                return
            self._move_offset = self._press - frame.topLeft()
        self.window().move(cursor - self._move_offset)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press is not None:
            self._press = self._move_offset = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.childAt(event.position().toPoint()) is None:
            self._press = self._move_offset = None
            toggle_maximized(self.window())
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


def toggle_maximized(window):
    if window.isMaximized():
        window.showNormal()
    else:
        window.showMaximized()


def update_maximize_button(window):
    button = window.maximize_button
    name, label = ('copy', '还原') if window.isMaximized() else ('square', '最大化')
    button.setProperty('uiIcon', name)
    button.setAccessibleName(label)
    button.setToolTip(label)
    button.setIcon(icon(name, widget_theme(window)['muted'],
                        button.iconSize().width(), button.devicePixelRatioF()))


class ResizeHandle(QWidget):
    """An invisible edge target that delegates interactive sizing to Qt."""
    def __init__(self, parent, edges, cursor):
        super().__init__(parent)
        self.edges = edges
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.LeftButton and handle is not None and handle.startSystemResize(self.edges):
            event.accept()
        else:
            super().mousePressEvent(event)


def make_resize_handles(parent):
    left, top, right, bottom = Qt.LeftEdge, Qt.TopEdge, Qt.RightEdge, Qt.BottomEdge
    return tuple(ResizeHandle(parent, edges, cursor) for edges, cursor in (
        (left, Qt.SizeHorCursor), (right, Qt.SizeHorCursor),
        (top, Qt.SizeVerCursor), (bottom, Qt.SizeVerCursor),
        (left | top, Qt.SizeFDiagCursor), (right | bottom, Qt.SizeFDiagCursor),
        (right | top, Qt.SizeBDiagCursor), (left | bottom, Qt.SizeBDiagCursor),
    ))


def layout_resize_handles(window):
    width, height = window.width(), window.height()
    grip = 6
    corner = 12
    for handle in window.resize_handles:
        if window.isMaximized() or window.isFullScreen():
            handle.hide()
            continue
        edges = handle.edges
        left, right = bool(edges & Qt.LeftEdge), bool(edges & Qt.RightEdge)
        top, bottom = bool(edges & Qt.TopEdge), bool(edges & Qt.BottomEdge)
        # Corners occupy only the edge band, so the controls near the top
        # right never share a hit target with the resize handles.
        if left or right:
            x = 0 if left else width - grip
            y = 0 if top else height - corner if bottom else corner
            handle.setGeometry(x, y, grip, corner if top or bottom else height - 2 * corner)
        else:
            handle.setGeometry(grip, 0 if top else height - grip, width - 2 * grip, grip)
        handle.show()
