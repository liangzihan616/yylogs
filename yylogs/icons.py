# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared vector icons, rendered locally at the display's pixel density."""
from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

ROOT = Path(__file__).parent / "resources/icons"


@lru_cache(maxsize=1)
def app_icon():
    return QIcon(str(ROOT / "yylogs.svg"))


class AppMark(QWidget):
    """Request the matching icon frame at the painter's current DPI."""
    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            app_icon().paint(painter, self.rect())


@lru_cache(maxsize=256)
def icon(name, color="#ececec", size=20, dpr=1.0):
    path = ROOT / (name + ".svg")
    raw = path.read_bytes().replace(b"currentColor", color.encode("ascii"))
    renderer = QSvgRenderer(QByteArray(raw))
    if not renderer.isValid():
        raise ValueError("Invalid icon: " + name)
    pixels = max(1, round(size*dpr))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return QIcon(pixmap)


def decorate(button, name, *, icon_only=False, label=None):
    button.setProperty("uiIcon", name)
    text = label or button.text()
    button.setAccessibleName(text)
    if icon_only:
        button.setText("")
        button.setObjectName("iconButton")
        button.setFixedSize(38, 38)
    if not button.toolTip():
        button.setToolTip(text)
    button.setIconSize(QSize(18, 18))
    button.setIcon(icon(name, dpr=button.devicePixelRatioF()))
    return button


def refresh_icons(window, palette):
    from PySide6.QtWidgets import QAbstractButton
    for button in window.findChildren(QAbstractButton):
        name = button.property("uiIcon")
        if name:
            size, dpr = button.iconSize().width(), button.devicePixelRatioF()
            color = (
                palette["primary_text"] if button.objectName() == "primary" else
                palette["text"] if button.objectName() == "softPrimary" else
                palette["danger"] if button.property("variant") == "danger" else palette["muted"]
            )
            base = icon(name, color, size, dpr)
            if button.isCheckable():
                base = QIcon(base)
                checked_color = (palette["text"] if button.property("overlayToggle")
                                 else palette["accent_text"])
                checked = icon(name, checked_color, size, dpr)
                base.addPixmap(checked.pixmap(QSize(size, size), dpr), QIcon.Normal, QIcon.On)
            button.setIcon(base)
