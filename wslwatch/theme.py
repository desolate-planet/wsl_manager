"""Shared look and feel: status colours, labels and the global stylesheet."""
from __future__ import annotations

from PySide6.QtGui import QColor

COLORS = {"synced": "#2ee59d", "outofsync": "#ffb347", "error": "#ff5470", "stopped": "#5b6478"}
LABELS = {"synced": "In sync", "outofsync": "Out of sync", "error": "Error", "stopped": "Stopped"}


def mix(c1: str | QColor, c2: str | QColor, k: float) -> QColor:
    """Blend two colours (names or QColors): k=0 gives `c1`, k=1 gives `c2`."""
    a, b = QColor(c1), QColor(c2)
    return QColor(int(a.red() + (b.red() - a.red()) * k), int(a.green() + (b.green() - a.green()) * k),
                  int(a.blue() + (b.blue() - a.blue()) * k))


STYLE = """
QLabel { color: #d7dcea; font-family: 'Segoe UI'; }
QLabel#title { font-size: 28px; font-weight: 700; color: white; }
QLabel#sub { color: #7d869c; font-size: 12px; }
QLabel#tag { color: #ff7a45; font-size: 11px; font-weight: 600; }
QFrame#card { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(255,255,255,0.075),
              stop:1 rgba(255,255,255,0.025)); border: 1px solid rgba(255,255,255,0.11); border-radius: 14px; }
QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #ff7a45, stop:1 #e95420); color: white;
              border: none; border-radius: 9px; padding: 9px 20px; font-family: 'Segoe UI'; font-weight: 700; }
QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #ff9566, stop:1 #ff6a37); }
QPushButton:disabled { background: #3a3f50; color: #7d869c; }
QPushButton#danger { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #ff6b84, stop:1 #d93a56); }
QPushButton#danger:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #ff8598, stop:1 #e8506a); }
QPushButton#danger:disabled { background: #3a3f50; color: #7d869c; }
QPushButton#ghost { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.12); font-weight: 600; }
QPushButton#ghost:hover { background: rgba(255,255,255,0.16); }
QPushButton#ghost:disabled { background: rgba(255,255,255,0.03); color: #5b6478; }
QPushButton#seg { background: transparent; color: #8b93a8; border: 1px solid transparent; border-radius: 15px;
                  padding: 5px 18px; font-weight: 600; }
QPushButton#seg:hover { color: white; }
QPushButton#seg:checked { background: rgba(255,255,255,0.10); color: white; border-color: rgba(255,255,255,0.14); }
QPushButton#tab { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                  color: #7d869c; padding: 6px 22px; font-weight: 700; }
QPushButton#tab:hover { color: white; }
QPushButton#tab:checked { color: white; border-bottom: 2px solid #ff7a45; }
QPlainTextEdit { background: rgba(4,6,10,0.85); color: #7dffb8; border: 1px solid rgba(46,229,157,0.25);
                 border-radius: 10px; font-family: Consolas; font-size: 11px; }
"""
