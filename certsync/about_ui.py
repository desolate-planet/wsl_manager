"""About panel: what the app is, who made it, and the details useful in a support request."""
from __future__ import annotations

import platform
import sys

import PySide6
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import AUTHOR, __version__
from .raccoon import paint_raccoon, raccoon_icon
from .settings import SETTINGS_FILE
from .theme import STYLE

FEATURES = [
    "Detects new Windows root certificates and syncs them into every WSL distro",
    "Health wall with live CPU and memory, disk maps and a TLS check per distro",
    "Finds tools with their own certificate lists (Python, Node, Java) and fixes them",
    "Shows the certificate chain a server presents and which link is missing",
    "Log views that find what the broken distros have in common",
]


class RaccoonBadge(QWidget):
    """The neon raccoon on a soft glow."""

    def __init__(self, size: int = 132):
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        """Draw the glow, then the raccoon."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.width()
        glow = QRadialGradient(QPointF(s / 2, s / 2), s / 2)
        glow.setColorAt(0, QColor(46, 229, 157, 55))
        glow.setColorAt(1, QColor(46, 229, 157, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QRectF(0, 0, s, s))
        p.translate(s * 0.12, s * 0.1)
        paint_raccoon(p, s * 0.76)


def details_text() -> str:
    """Version and environment details, as copied by the Copy details button."""
    return (f"WSL CertSync {__version__}\n"
            f"Windows {platform.release()} ({platform.version()})\n"
            f"Python {platform.python_version()}, PySide6 {PySide6.__version__}\n"
            f"{'Packaged exe' if getattr(sys, 'frozen', False) else 'Running from source'}\n"
            f"Settings: {SETTINGS_FILE}")


class AboutDialog(QDialog):
    """The About panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About WSL CertSync")
        self.setWindowIcon(raccoon_icon())
        self.setStyleSheet(STYLE)
        self.setFixedWidth(560)

        title = QLabel("WSL CertSync")
        title.setObjectName("title")
        tag = QLabel("KEEP EVERY WSL DISTRO TRUSTING WHAT WINDOWS TRUSTS")
        tag.setObjectName("tag")
        version = QLabel(f"Version {__version__}")
        version.setObjectName("sub")
        heading = QVBoxLayout()
        heading.addStretch()
        heading.addWidget(title)
        heading.addWidget(tag)
        heading.addWidget(version)
        heading.addStretch()
        top = QHBoxLayout()
        top.addWidget(RaccoonBadge())
        top.addSpacing(8)
        top.addLayout(heading, 1)

        credit = QLabel(f"Created by <b style='color:white'>{AUTHOR}</b>")
        credit.setTextFormat(Qt.RichText)
        credit.setStyleSheet("font-size:15px; color:#d7dcea;")
        self.credit = credit

        blurb = QLabel("When new company certificates arrive on Windows, WSL distros stop trusting internal "
                       "services until someone copies the certificates across. WSL CertSync spots the change, "
                       "syncs every distro, and shows exactly what is still failing and why.")
        blurb.setWordWrap(True)
        blurb.setStyleSheet("color:#aeb7cc; font-size:12px;")

        features = QLabel("".join(f"<div style='margin:3px 0'><span style='color:#2ee59d'>●</span>&nbsp; {f}</div>"
                                  for f in FEATURES))
        features.setTextFormat(Qt.RichText)
        features.setWordWrap(True)
        features.setStyleSheet("color:#d7dcea; font-size:12px;")

        self.details = QLabel(details_text())
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.details.setStyleSheet("color:#7d869c; font-family:Consolas; font-size:11px;")

        copy = QPushButton("Copy details")
        copy.setObjectName("ghost")
        copy.clicked.connect(lambda: (QGuiApplication.clipboard().setText(details_text()),
                                      copy.setText("Copied")))
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        close.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addWidget(copy)
        buttons.addStretch()
        buttons.addWidget(close)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(12)
        lay.addLayout(top)
        lay.addWidget(credit)
        lay.addWidget(blurb)
        lay.addWidget(features)
        lay.addSpacing(4)
        lay.addWidget(self.details)
        lay.addSpacing(6)
        lay.addLayout(buttons)

    def paintEvent(self, _):
        """Dark gradient backdrop with a thin teal edge, matching the main window."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor("#070a11"))
        g.setColorAt(1, QColor("#131929"))
        p.fillRect(self.rect(), g)
        glow = QRadialGradient(QPointF(self.width() * 0.15, self.height() * 0.1), self.width() * 0.7)
        glow.setColorAt(0, QColor(233, 84, 32, 40))
        glow.setColorAt(1, QColor(233, 84, 32, 0))
        p.fillRect(self.rect(), glow)
        p.setPen(QPen(QColor(46, 229, 157, 70), 1))
        p.drawLine(0, 0, self.width(), 0)
