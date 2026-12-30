"""The Health and Logs views: calm, read-only windows into each distro."""
from __future__ import annotations

import html
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .backend import DistroStatus, Sample
from .engine import line_level
from .theme import COLORS

TEAL, AMBER, RED, GREY = COLORS["synced"], COLORS["outofsync"], COLORS["error"], COLORS["stopped"]
CARD_W, CARD_H, GAP = 292, 168, 14
HISTORY = 40                    # readings kept for the CPU line, about two minutes
LEVEL_COLOR = {"info": "#aeb7cc", "warn": AMBER, "error": "#ff7a8a"}
FIELD_STYLE = ("background:rgba(255,255,255,0.06); color:#e6e9f2; border:1px solid rgba(255,255,255,0.12);"
               "border-radius:8px; padding:6px 10px;")
SCROLL_STYLE = ("QScrollArea{background:transparent;} QScrollBar:vertical{width:8px;background:transparent;}"
                "QScrollBar::handle:vertical{background:rgba(255,255,255,0.18);border-radius:4px;}"
                "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
                "QScrollBar::add-page,QScrollBar::sub-page{background:none;}")


def level_color(pct: float) -> str:
    """Teal while there is room, amber when it is getting full, red when it is nearly full."""
    return TEAL if pct < 70 else AMBER if pct < 90 else RED


def uptime_text(seconds: int) -> str:
    """Uptime in the two largest units, such as ``3d 4h`` or ``12m``."""
    d, rem = divmod(int(seconds), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}d {h}h" if d else f"{h}h {m}m" if h else f"{m}m"


# ---------------------------------------------------------------- health

class HealthCard(QWidget):
    """One distro: CPU, memory and disk as slim bars, with a faint line of recent CPU."""

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.running = False
        self.sample: Sample | None = None
        self.history: deque[float] = deque(maxlen=HISTORY)
        self.setFixedSize(CARD_W, CARD_H)

    def update_sample(self, s: Sample | None):
        """Show a new reading and add it to the CPU line."""
        self.sample = s
        if s and not s.error:
            self.history.append(s.cpu)
        self.update()

    def paintEvent(self, _):
        """Draw the card."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0, QColor(255, 255, 255, 18))
        bg.setColorAt(1, QColor(255, 255, 255, 6))
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 14, 14)

        s = self.sample
        live = self.running and s is not None and not s.error
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(TEAL if live else GREY))
        p.drawEllipse(QPointF(r.left() + 20, r.top() + 22), 4, 4)
        p.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        p.setPen(QColor("#e6e9f2" if live else "#7d869c"))
        p.drawText(QRectF(r.left() + 32, r.top() + 12, r.width() - 120, 20), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.name, Qt.ElideRight, int(r.width() - 124)))
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#7d869c"))
        if not self.running:
            p.drawText(r, Qt.AlignCenter, "Asleep")
            return
        if s is None:
            p.drawText(r, Qt.AlignCenter, "Reading…")
            return
        if s.error:
            p.drawText(r.adjusted(16, 30, -16, 0), Qt.AlignCenter | Qt.TextWordWrap, "Couldn't read this distro")
            return
        p.drawText(QRectF(r.right() - 100, r.top() + 12, 84, 20), Qt.AlignVCenter | Qt.AlignRight,
                   f"up {uptime_text(s.uptime)}")

        self._cpu_line(p, QRectF(r.left() + 18, r.top() + 40, r.width() - 36, 30))
        y = r.top() + 84
        for label, pct in (("CPU", s.cpu), ("Memory", s.mem_pct), ("Disk", s.disk_pct)):
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor("#9aa3b8"))
            p.drawText(QRectF(r.left() + 18, y - 7, 60, 14), Qt.AlignVCenter | Qt.AlignLeft, label)
            p.setPen(QColor("#d7dcea"))
            p.drawText(QRectF(r.right() - 60, y - 7, 42, 14), Qt.AlignVCenter | Qt.AlignRight, f"{pct:.0f}%")
            track = QRectF(r.left() + 78, y - 2, r.width() - 146, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 20))
            p.drawRoundedRect(track, 2, 2)
            p.setBrush(QColor(level_color(pct)))
            fill = max(track.width() * min(pct, 100) / 100, 4)
            p.drawRoundedRect(QRectF(track.left(), track.top(), fill, 4), 2, 2)
            y += 24

    def _cpu_line(self, p: QPainter, box: QRectF):
        pts = list(self.history)
        if len(pts) < 2:
            return
        step = box.width() / (HISTORY - 1)
        x0 = box.right() - step * (len(pts) - 1)
        line = QPainterPath()
        for i, v in enumerate(pts):
            pt = QPointF(x0 + i * step, box.bottom() - box.height() * min(v, 100) / 100)
            if i == 0:
                line.moveTo(pt)
            else:
                prev = line.currentPosition()
                line.quadTo(prev, (prev + pt) / 2)
                line.lineTo(pt)
        area = QPainterPath(line)
        area.lineTo(box.right(), box.bottom())
        area.lineTo(x0, box.bottom())
        fill = QLinearGradient(0, box.top(), 0, box.bottom())
        fill.setColorAt(0, QColor(46, 229, 157, 50))
        fill.setColorAt(1, QColor(46, 229, 157, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawPath(area)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(46, 229, 157, 170), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line)


class HealthView(QWidget):
    """Every distro as a card. Readings are taken only while this view is on screen."""

    watching = Signal(bool)

    def __init__(self):
        super().__init__()
        self.cards: dict[str, HealthCard] = {}
        self._cols = 0
        self.note = QLabel("Readings every 3 seconds while this view is open.")
        self.note.setObjectName("sub")
        self.grid = QGridLayout()
        self.grid.setSpacing(GAP)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        host = QWidget()
        host.setLayout(self.grid)
        host.setStyleSheet("background:transparent;")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet(SCROLL_STYLE)
        self.scroll.setWidget(host)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.note)
        lay.addSpacing(6)
        lay.addWidget(self.scroll, 1)

    def showEvent(self, e):
        """Start readings, and lay the cards out for the width the view really has now."""
        super().showEvent(e)
        self._layout(force=True)
        self.scroll.verticalScrollBar().setValue(0)
        self.watching.emit(True)

    def hideEvent(self, e):
        """Stop readings."""
        super().hideEvent(e)
        self.watching.emit(False)

    def resizeEvent(self, e):
        """Reflow the cards for the new width."""
        super().resizeEvent(e)
        self._layout()

    def set_distros(self, statuses: list[DistroStatus]):
        """Keep one card per distro, running ones first."""
        names = {s.name for s in statuses}
        for gone in set(self.cards) - names:
            self.cards.pop(gone).deleteLater()
        for s in statuses:
            card = self.cards.setdefault(s.name, HealthCard(s.name))
            if card.running != s.running:
                card.running = s.running
                card.update_sample(None)
        self._layout(force=True)

    def on_health(self, samples: dict[str, Sample]):
        """Show a round of readings."""
        for name, s in samples.items():
            if name in self.cards:
                self.cards[name].update_sample(s)

    def _layout(self, force: bool = False):
        cols = max(1, (self.scroll.viewport().width() + GAP) // (CARD_W + GAP))
        if cols == self._cols and not force:
            return
        self._cols = cols
        for card in self.cards.values():
            self.grid.removeWidget(card)
        order = sorted(self.cards.values(), key=lambda c: (not c.running, c.name.lower()))
        for i, card in enumerate(order):
            self.grid.addWidget(card, i // cols, i % cols)


# ---------------------------------------------------------------- logs

class LogsView(QWidget):
    """Recent logs of one distro, easy to read: problems tinted, with a Problems-only switch and a search box."""

    fetch = Signal(str)

    def __init__(self):
        super().__init__()
        self.lines: list[tuple[str, str]] = []
        self.loaded: str | None = None
        self.distro = QComboBox()
        self.distro.setMinimumWidth(220)
        self.distro.setStyleSheet(
            f"QComboBox{{{FIELD_STYLE}}} QComboBox::drop-down{{border:none;width:22px;}}"
            "QComboBox QAbstractItemView{background:#10141f;color:#e6e9f2;selection-background-color:#e95420;"
            "border:1px solid rgba(255,255,255,0.15);outline:0;}")
        self.all_btn, self.problems_btn = QPushButton("All"), QPushButton("Problems")
        for b in (self.all_btn, self.problems_btn):
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
        self.all_btn.setChecked(True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setStyleSheet(FIELD_STYLE)
        self.refresh = QPushButton("Refresh")
        self.refresh.setObjectName("ghost")
        self.refresh.setStyleSheet("padding:6px 16px;")
        self.count = QLabel()
        self.count.setObjectName("sub")
        bar = QHBoxLayout()
        bar.addWidget(self.distro)
        bar.addSpacing(8)
        bar.addWidget(self.all_btn)
        bar.addWidget(self.problems_btn)
        bar.addSpacing(8)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.refresh)

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("QTextEdit{background:rgba(4,6,10,0.72); border:1px solid rgba(255,255,255,0.09);"
                                "border-radius:12px; padding:10px; font-family:Consolas; font-size:12px;}"
                                + SCROLL_STYLE.replace("QScrollArea{background:transparent;}", ""))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.count)
        lay.addWidget(self.text, 1)

        self.distro.currentIndexChanged.connect(lambda _: self.request())
        self.refresh.clicked.connect(lambda: self.request(force=True))
        self.all_btn.clicked.connect(lambda: self._set_problems(False))
        self.problems_btn.clicked.connect(lambda: self._set_problems(True))
        self.search.textChanged.connect(lambda _: self.render())

    def showEvent(self, e):
        """Load the selected distro's logs the first time the view is shown."""
        super().showEvent(e)
        self.request()

    def set_distros(self, statuses: list[DistroStatus]):
        """List the running distros, keeping the current choice."""
        current = self.distro.currentText()
        names = sorted((s.name for s in statuses if s.running), key=str.lower)
        if names == [self.distro.itemText(i) for i in range(self.distro.count())]:
            return
        self.distro.blockSignals(True)
        self.distro.clear()
        self.distro.addItems(names)
        if current in names:
            self.distro.setCurrentText(current)
        self.distro.blockSignals(False)
        if not names:
            self.count.setText("No distros running. Logs can be read once a distro is started.")
        elif self.isVisible():
            self.request()

    def request(self, force: bool = False):
        """Ask for the selected distro's logs, unless they are already on screen."""
        name = self.distro.currentText()
        if name and (force or name != self.loaded) and self.isVisible():
            self.loaded = name
            self.count.setText(f"Reading {name}…")
            self.refresh.setEnabled(False)
            self.fetch.emit(name)

    def on_logs(self, name: str, lines, error: str):
        """Show fetched logs if they are for the selected distro."""
        if name != self.distro.currentText():
            return
        self.refresh.setEnabled(True)
        if error:
            self.lines = []
            self.text.clear()
            self.count.setText(f"Couldn't read the logs: {error}")
            return
        self.lines = lines
        self.render()

    def _set_problems(self, on: bool):
        self.all_btn.setChecked(not on)
        self.problems_btn.setChecked(on)
        self.render()

    def visible_lines(self) -> list[tuple[str, str, str]]:
        """The lines that pass the Problems switch and the search, as (source, text, level)."""
        q = self.search.text().strip().lower()
        problems_only = self.problems_btn.isChecked()
        out = []
        for src, text in self.lines:
            level = line_level(text)
            if problems_only and level == "info":
                continue
            if q and q not in text.lower():
                continue
            out.append((src, text, level))
        return out

    def render(self):
        """Redraw the text from the current lines and filters, newest at the bottom."""
        shown = self.visible_lines()
        problems = sum(line_level(t) != "info" for _, t in self.lines)
        rows = []
        for src, text, level in shown:
            mark = f"<span style='color:{LEVEL_COLOR[level]}'>▍</span>" if level != "info" else "&nbsp;"
            tag = src.ljust(8).replace(' ', '&nbsp;')
            rows.append(f"<div style='margin:1px 0'>{mark}<span style='color:#5f6880'>{tag}</span>"
                        f"<span style='color:{LEVEL_COLOR[level]}'>{html.escape(text)}</span></div>")
        self.text.setHtml("".join(rows) or "<div style='color:#7d869c'>Nothing to show.</div>")
        self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())
        self.count.setText(f"{len(self.lines)} lines · {problems} look like problems"
                           + (f" · showing {len(shown)}" if len(shown) != len(self.lines) else ""))
