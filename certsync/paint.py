"""Small drawing helpers shared by several views."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen


def draw_ring(p: QPainter, c: QPointF, radius: float, frac: float, color: QColor, width: float = 7):
    """Draw a progress ring centred on `c`, filled clockwise from the top by `frac` (0..1)."""
    rect = QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 28), width))
    p.drawArc(rect, 0, 360 * 16)
    glow = QColor(color)
    glow.setAlpha(60)
    p.setPen(QPen(glow, width + 5, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(rect, 90 * 16, int(-360 * 16 * max(min(frac, 1), 0.001)))
    p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(rect, 90 * 16, int(-360 * 16 * max(min(frac, 1), 0.001)))


def draw_lock(p: QPainter, x: float, y: float, color: QColor, closed: bool):
    """Draw a small padlock at (x, y), shut when `closed`, with the shackle open otherwise."""
    p.setPen(QPen(color, 1.8))
    p.setBrush(Qt.NoBrush)
    if closed:
        p.drawArc(QRectF(x + 2.5, y, 8, 10), 0, 180 * 16)
        p.drawLine(QPointF(x + 2.5, y + 5), QPointF(x + 2.5, y + 8))
        p.drawLine(QPointF(x + 10.5, y + 5), QPointF(x + 10.5, y + 8))
    else:  # shackle swung open
        p.drawArc(QRectF(x + 6, y - 2, 8, 10), 0, 180 * 16)
        p.drawLine(QPointF(x + 14, y + 3), QPointF(x + 14, y + 4))
        p.drawLine(QPointF(x + 6, y + 3), QPointF(x + 6, y + 8))
    p.setBrush(color)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(x, y + 8, 13, 9), 2, 2)
