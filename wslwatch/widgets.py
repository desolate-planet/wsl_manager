"""Small widgets shared by the window and the panels."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import COLORS, mix


class Toggle(QWidget):
    """A pill switch with a label."""

    toggled = Signal(bool)

    def __init__(self, text: str, on: bool = False):
        super().__init__()
        self.text, self._on, self._pos = text, on, 1.0 if on else 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(30)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def isChecked(self) -> bool:
        """Whether the switch is on (named like QCheckBox's method)."""
        return self._on

    def set_checked(self, on: bool):
        """Set the state without animating or emitting `toggled`."""
        self._on, self._pos = on, 1.0 if on else 0.0
        self.update()

    def sizeHint(self):
        """Room for the switch and its label."""
        return QSize(60 + self.fontMetrics().horizontalAdvance(self.text) + 20, 30)

    def mousePressEvent(self, _):
        """Flip the switch and emit `toggled`."""
        self._on = not self._on
        self._timer.start(16)
        self.toggled.emit(self._on)

    def _tick(self):
        target = 1.0 if self._on else 0.0
        self._pos += (target - self._pos) * 0.3
        if abs(target - self._pos) < 0.01:
            self._pos = target
            self._timer.stop()
        self.update()

    def paintEvent(self, _):
        """Draw the track, knob and label."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = QRectF(2, 5, 40, 20)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(mix("#3a3f50", COLORS["synced"], self._pos))
        p.drawRoundedRect(track, 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(track.left() + 10 + 20 * self._pos, track.center().y()), 7, 7)
        p.setPen(QColor("#d7dcea"))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(52, 0, self.width() - 52, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
