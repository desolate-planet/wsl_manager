"""The Resolute Raccoon mascot in neon line style, drawn with QPainter so it is sharp at any size.

A dark face outlined in glowing teal, an orange bandit mask and glowing orange eyes. Every shape lives in a
100 x 100 box; the painter is scaled to the size asked for.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient

BADGES = {"synced": "#2ee59d", "outofsync": "#ffb347", "error": "#ff5470", "stopped": None}
TEAL, ORANGE, FACE = "#2ee59d", "#ff7a45", "#0b111a"

EAR = [(14, 40), (18, 6), (40, 28)]
EAR_IN = [(20, 34), (21, 15), (34, 28)]
HEAD = [(50, 24), (68, 25), (84, 34), (94, 52), (88, 66), (72, 80), (58, 90), (50, 92), (42, 90), (28, 80),
        (12, 66), (6, 52), (16, 34), (32, 25)]
MASK = [(50, 48), (40, 40), (24, 40), (10, 52), (20, 62), (36, 62), (46, 56)]
MUZZLE = [(50, 52), (60, 58), (64, 70), (58, 82), (50, 86), (42, 82), (36, 70), (40, 58)]
NOSE = [(44, 66), (56, 66), (50, 73)]
EYES = [(31, 51), (69, 51)]


def _poly(pts, mirrored: bool = False) -> QPolygonF:
    return QPolygonF([QPointF(100 - x if mirrored else x, y) for x, y in pts])


def _neon(p: QPainter, shape, color: str, width: float, fill: QColor | None = None) -> None:
    """Stroke `shape` twice: a wide faint pass for the glow, then the line itself."""
    for w, alpha in ((width * 3.2, 45), (width, 255)):
        c = QColor(color)
        c.setAlpha(alpha)
        p.setPen(QPen(c, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(fill if fill is not None and alpha == 255 else Qt.NoBrush)
        if isinstance(shape, QPolygonF):
            p.drawPolygon(shape)
        else:
            p.drawPath(shape)


def _eye(p: QPainter, c: QPointF, r: float) -> None:
    """A glowing orange eye with a small highlight."""
    halo = QRadialGradient(c, r * 3)
    a = QColor(ORANGE)
    a.setAlpha(120)
    halo.setColorAt(0, a)
    a.setAlpha(0)
    halo.setColorAt(1, a)
    p.setPen(Qt.NoPen)
    p.setBrush(halo)
    p.drawEllipse(c, r * 3, r * 3)
    p.setBrush(QColor(ORANGE))
    p.drawEllipse(c, r, r)
    p.setBrush(QColor("#fff4e0"))
    p.drawEllipse(QPointF(c.x() - r * 0.3, c.y() - r * 0.3), r * 0.35, r * 0.35)


def paint_raccoon(p: QPainter, size: float, badge: str | None = None, bubble: int = 0) -> None:
    """Paint the raccoon into a `size` x `size` square at the painter's origin.

    `badge` adds a status dot (synced, outofsync or error); `bubble` adds a red count.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 100, size / 100)
    w = max(2.0, 130 / size)              # thicker lines at tray sizes, so the outline stays visible
    face = QColor(FACE)

    for mirrored in (False, True):
        _neon(p, _poly(EAR, mirrored), TEAL, w, face)
    _neon(p, _poly(HEAD), TEAL, w, face)
    for mirrored in (False, True):
        _neon(p, _poly(EAR_IN, mirrored), TEAL, w * 0.6)
    for mirrored in (False, True):
        _neon(p, _poly(MASK, mirrored), ORANGE, w * 0.9, QColor(255, 122, 69, 40))
    _neon(p, _poly(MUZZLE), TEAL, w * 0.7)
    mouth = QPainterPath(QPointF(50, 73))
    mouth.lineTo(50, 78)
    mouth.moveTo(44, 80)
    mouth.quadTo(50, 84, 56, 80)
    _neon(p, mouth, TEAL, w * 0.6)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(TEAL))
    p.drawPolygon(_poly(NOSE))
    for x, y in EYES:
        _eye(p, QPointF(x, y), 3.6)

    if badge and BADGES.get(badge):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0b0e14"))
        p.drawEllipse(QRectF(62, 62, 36, 36))
        p.setBrush(QColor(BADGES[badge]))
        p.drawEllipse(QRectF(67, 67, 26, 26))
    if bubble:  # red notification bubble: new certificates detected
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0b0e14"))
        p.drawEllipse(QRectF(54, -2, 48, 48))
        p.setBrush(QColor("#ff3b5c"))
        p.drawEllipse(QRectF(58, 2, 40, 40))
        if size >= 40:
            p.setPen(QColor("white"))
            p.setFont(QFont("Segoe UI", 17, QFont.Bold))
            p.drawText(QRectF(58, 2, 40, 40), Qt.AlignCenter, str(min(bubble, 99)))
    p.restore()


def raccoon_pixmap(size: int, badge: str | None = None, bubble: int = 0) -> QPixmap:
    """The raccoon rendered at one size."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_raccoon(p, size, badge, bubble)
    p.end()
    return pm


def raccoon_icon(badge: str | None = None, bubble: int = 0) -> QIcon:
    """The raccoon as a multi-size icon, for the window, taskbar and tray."""
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(raccoon_pixmap(s, badge, bubble))
    return icon
