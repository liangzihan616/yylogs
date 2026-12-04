# SPDX-License-Identifier: GPL-3.0-or-later
"""Paint helpers that keep sample breaks and state edges explicit."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen


def grid_pen(p):
    pen = QPen(QColor(p['grid']), 1)
    pen.setDashPattern([2, 4])
    return pen


def curve_pen(color):
    return QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def ticks(width):
    count = min(6, max(2, int(width // 68)))
    return (i / count for i in range(count + 1))


def tick_text(painter, x, y, text, width):
    size = painter.fontMetrics().horizontalAdvance(text) + 4
    left = max(0, min(width - size, x - size / 2))
    painter.drawText(QRectF(left, y, size, 19), Qt.AlignCenter, text)


def outline(rect, radius=4):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def square_outline(rect):
    path = QPainterPath()
    path.addRect(rect)
    return path


def joined_interval_outline(rect, join_left=False, join_right=False, radius=4):
    """Round only the outside ends of adjacent interval segments."""
    radius = min(radius, rect.width() / 2, rect.height() / 2)
    left_radius = 0 if join_left else radius
    right_radius = 0 if join_right else radius
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(left + left_radius, top)
    path.lineTo(right - right_radius, top)
    if right_radius:
        path.quadTo(right, top, right, top + right_radius)
    else:
        path.lineTo(right, top)
    path.lineTo(right, bottom - right_radius)
    if right_radius:
        path.quadTo(right, bottom, right - right_radius, bottom)
    else:
        path.lineTo(right, bottom)
    path.lineTo(left + left_radius, bottom)
    if left_radius:
        path.quadTo(left, bottom, left, bottom - left_radius)
    else:
        path.lineTo(left, bottom)
    path.lineTo(left, top + left_radius)
    if left_radius:
        path.quadTo(left, top, left + left_radius, top)
    else:
        path.lineTo(left, top)
    path.closeSubpath()
    return path


def mix(color, background, opacity):
    a, b = QColor(color), QColor(background)
    return QColor.fromRgbF(*(back+(front-back)*opacity for front, back in
                              zip(a.getRgbF()[:3], b.getRgbF()[:3])))


def _tangent(a, b):
    if a is None or b is None:
        return b if a is None else a
    if a * b <= 0:
        return 0
    return 2 * a * b / (a + b)


class SeriesPath:
    def __init__(self, baseline, *, round_steps=False):
        self.baseline = baseline
        self.round_steps = round_steps
        self.stroke = QPainterPath()
        self.fill = QPainterPath()
        self.pending = []

    def add(self, point, *, connect=True, smooth=False):
        if not connect:
            self.split()
        self.pending.append((point, smooth))

    def split(self):
        rows = self.pending
        if not rows:
            return
        path = QPainterPath(rows[0][0])
        if self.round_steps:
            _round_step_corners(path, [point for point, _ in rows])
        else:
            self._sampled_edges(path, rows)
        self.stroke.addPath(path)
        last = rows[-1][0]
        if len(rows) > 1 and last.x() > rows[0][0].x():
            path.lineTo(last.x(), self.baseline)
            path.lineTo(rows[0][0].x(), self.baseline)
            path.closeSubpath()
            self.fill.addPath(path)
        self.pending = []

    @staticmethod
    def _sampled_edges(path, rows):
        # Only sampled, continuous edges are smoothed; the limiting slopes
        # keep each segment between its two observed values.
        slopes = [None]
        for (a, _), (b, smooth) in zip(rows, rows[1:]):
            dx = b.x() - a.x()
            slopes.append((b.y()-a.y())/dx if smooth and dx > 0 else None)
        slopes.append(None)
        previous = rows[0][0]
        for i, (point, _) in enumerate(rows[1:], 1):
            slope = slopes[i]
            if slope is None or len(rows) < 3:
                path.lineTo(point)
            else:
                third = (point.x()-previous.x()) / 3
                path.cubicTo(QPointF(previous.x()+third, previous.y()+third*_tangent(slopes[i-1], slope)),
                             QPointF(point.x()-third, point.y()-third*_tangent(slope, slopes[i+1])), point)
            previous = point


def _round_step_corners(path, points):
    """Soften the stroke only; keep the plateaus and the exact bin boundary."""
    distinct = []
    for point in points:
        if not distinct or point != distinct[-1]:
            distinct.append(point)
    for a, b, c in zip(distinct, distinct[1:], distinct[2:]):
        incoming, outgoing = b - a, c - b
        if (incoming.x() == 0) == (outgoing.x() == 0):
            path.lineTo(b)
            continue
        before, after = incoming.manhattanLength(), outgoing.manhattanLength()
        radius = min(5, before / 4, after / 4)
        path.lineTo(b - incoming * (radius / before))
        path.quadTo(b, b + outgoing * (radius / after))
    if distinct:
        path.lineTo(distinct[-1])


def paint_series(painter, series, color, top, bottom, markers=(), *, area=True, radius=1.8):
    series.split()
    if area and not series.fill.isEmpty():
        gradient = QLinearGradient(0, top, 0, bottom)
        high, low = QColor(color), QColor(color)
        high.setAlpha(37)
        low.setAlpha(3)
        gradient.setColorAt(0, high)
        gradient.setColorAt(1, low)
        painter.fillPath(series.fill, gradient)
    painter.setPen(curve_pen(color))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(series.stroke)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    for point in markers:
        painter.drawEllipse(point, radius, radius)
    painter.setBrush(Qt.NoBrush)
