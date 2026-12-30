"""Health screen: a wall of live tiles with heartbeat lines, plus a drill-down panel."""
from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .backend import Sample
from .engine import Frame
from .health import diagnose, health_score
from .inspect_ui import DiskView, MemoryView, fmt_kb
from .paint import draw_lock, draw_ring
from .raccoon import paint_raccoon
from .theme import COLORS, SCROLL_STYLE
from .trust_ui import TrustView

LEVEL = {"ok": COLORS["synced"], "warn": COLORS["outofsync"], "bad": COLORS["error"], "idle": COLORS["stopped"]}
TILE_W, TILE_H, GAP = 276, 172, 12


def score_color(score: int | None) -> QColor:
    """Green, amber or red for a health score; grey when there is none."""
    if score is None:
        return QColor(COLORS["stopped"])
    return QColor(COLORS["synced"] if score >= 85 else COLORS["outofsync"] if score >= 60 else COLORS["error"])


def load_color(pct: float) -> QColor:
    """Green, amber or red for a usage percentage."""
    return QColor(COLORS["synced"] if pct < 60 else COLORS["outofsync"] if pct < 85 else COLORS["error"])


CPU_C, MEM_C = "#ff7a45", "#4dd0ff"
SPAN = 40  # samples shown on a tile (about 2 minutes at one sample every 3 s)


def _smooth(points: list[QPointF]) -> QPainterPath:
    """Curve through the points using midpoint quadratic segments, so the line has no sharp corners."""
    path = QPainterPath(points[0])
    for i in range(1, len(points) - 1):
        mid = (points[i] + points[i + 1]) / 2
        path.quadTo(points[i], mid)
    path.lineTo(points[-1])
    return path


def draw_history(p: QPainter, box: QRectF, history) -> None:
    """Draw the CPU and memory history of one distro as two smoothed area charts in `box`."""
    hist = list(history)[-SPAN:]
    # faint guide lines at 50% and 100%
    p.setPen(QPen(QColor(255, 255, 255, 12), 1))
    for k in (0.0, 0.5):
        y = box.top() + box.height() * k
        p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
    p.setPen(QPen(QColor(255, 255, 255, 22), 1))
    p.drawLine(QPointF(box.left(), box.bottom()), QPointF(box.right(), box.bottom()))
    if len(hist) < 2:
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#5b6478"))
        p.drawText(box, Qt.AlignCenter, "collecting…")
        return
    step = box.width() / (SPAN - 1)
    x0 = box.right() - step * (len(hist) - 1)
    for attr, color in (("mem_pct", MEM_C), ("cpu", CPU_C)):
        pts = [QPointF(x0 + i * step, box.bottom() - box.height() * min(getattr(s, attr), 100) / 100)
               for i, s in enumerate(hist)]
        line = _smooth(pts)
        area = QPainterPath(line)
        area.lineTo(pts[-1].x(), box.bottom())
        area.lineTo(pts[0].x(), box.bottom())
        area.closeSubpath()
        fill = QLinearGradient(0, box.top(), 0, box.bottom())
        top_c, bot_c = QColor(color), QColor(color)
        top_c.setAlpha(70)
        bot_c.setAlpha(0)
        fill.setColorAt(0, top_c)
        fill.setColorAt(1, bot_c)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawPath(area)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line)
        end = pts[-1]
        halo = QColor(color)
        halo.setAlpha(60)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(end, 5, 5)
        p.setBrush(QColor(color))
        p.drawEllipse(end, 2.2, 2.2)
    # tiny legend, top-left of the chart
    p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
    for i, (label, color) in enumerate((("CPU", CPU_C), ("MEM", MEM_C))):
        x = box.left() + i * 38
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(x, box.top() + 2, 8, 3), 1.5, 1.5)
        p.setPen(QColor("#8b93a8"))
        p.drawText(QRectF(x + 11, box.top() - 3, 30, 12), Qt.AlignVCenter | Qt.AlignLeft, label)


class Tile(QWidget):
    """One distro on the Health wall: score ring, history chart, usage bars and TLS lock."""

    clicked = Signal(str)

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.state = "stopped"
        self.sample: Sample | None = None
        self.score: int | None = None
        self.diag, self.level = "Asleep, not probed", "idle"
        self.selected = False
        self.history: deque = deque()
        self.setFixedSize(TILE_W, TILE_H)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, _):
        """Select this distro."""
        self.clicked.emit(self.name)

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s, col = self.sample, score_color(self.score)
        asleep = self.score is None
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)

        bg = QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0, QColor(255, 255, 255, 22 if asleep else 30))
        bg.setColorAt(1, QColor(255, 255, 255, 6))
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 14, 14)
        edge = QColor(col)
        if self.selected:
            edge.setAlpha(255)
        elif self.score is not None and self.score < 60:
            edge.setAlpha(190)
        elif self.score is not None and self.score < 85:
            edge.setAlpha(140)
        else:
            edge.setAlpha(70 if not asleep else 40)
        p.setPen(QPen(edge, 2.2 if self.selected else 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 14, 14)

        # header: name, diagnosis
        p.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        p.setPen(QColor("white") if not asleep else QColor("#8b93a8"))
        p.drawText(QRectF(r.left() + 14, r.top() + 8, r.width() - 80, 20), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.name, Qt.ElideRight, int(r.width() - 84)))
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(LEVEL[self.level]))
        p.drawText(QRectF(r.left() + 14, r.top() + 29, r.width() - 80, 16), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.diag, Qt.ElideRight, int(r.width() - 84)))

        # score ring
        c = QPointF(r.right() - 32, r.top() + 31)
        draw_ring(p, c, 19, (self.score or 0) / 100, col, 4.5)
        p.setPen(QColor("white") if not asleep else QColor("#8b93a8"))
        p.setFont(QFont("Segoe UI", 10, QFont.Bold))
        p.drawText(QRectF(c.x() - 20, c.y() - 11, 40, 22), Qt.AlignCenter, "--" if asleep else str(self.score))

        # live chart: CPU and memory over the last ~2 minutes (real samples, not decoration)
        box = QRectF(r.left() + 14, r.top() + 52, r.width() - 28, 46)
        if asleep:
            p.setPen(QPen(QColor(255, 255, 255, 26), 1, Qt.DashLine))
            p.drawLine(QPointF(box.left(), box.bottom()), QPointF(box.right(), box.bottom()))
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor("#5b6478"))
            p.drawText(box, Qt.AlignCenter, "asleep")
        else:
            draw_history(p, box, self.history)

        # mini bars
        bars = (("CPU", s.cpu if s else 0), ("MEM", s.mem_pct if s else 0), ("DISK", s.disk_pct if s else 0))
        bw = (r.width() - 28 - 20) / 3
        for i, (label, v) in enumerate(bars):
            x = r.left() + 14 + i * (bw + 10)
            p.setFont(QFont("Segoe UI", 7))
            p.setPen(QColor("#7d869c"))
            p.drawText(QRectF(x, r.top() + 104, bw, 12), Qt.AlignLeft, label)
            p.drawText(QRectF(x, r.top() + 104, bw, 12), Qt.AlignRight, "--" if asleep else f"{v:.0f}%")
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(QRectF(x, r.top() + 118, bw, 5), 2.5, 2.5)
            if not asleep:
                p.setBrush(load_color(v))
                p.drawRoundedRect(QRectF(x, r.top() + 118, max(bw * min(v, 100) / 100, 4), 5), 2.5, 2.5)

        # trust lock + proxy chip
        ty = r.top() + 134
        if s and s.trust == "ok":
            lc, closed, txt = QColor(COLORS["synced"]), True, f"TLS ok  {s.trust_ms:.0f} ms"
        elif s and s.trust == "fail":
            txt = "TLS failed (cert)" if s.trust_reason == "cert" else "TLS failed"
            lc, closed = QColor(COLORS["error"]), False
        else:
            lc, closed, txt = QColor(COLORS["stopped"]), True, "TLS not tested" if not asleep else ""
        if not asleep:
            draw_lock(p, r.left() + 14, ty, lc, closed)
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(lc)
            p.drawText(QRectF(r.left() + 34, ty - 1, 120, 18), Qt.AlignVCenter, txt)
            proxy_on = bool(s and s.proxy)
            chip = QRectF(r.right() - 76, ty, 62, 17)
            cc = QColor(COLORS["synced"] if proxy_on else COLORS["stopped"])
            p.setPen(QPen(cc, 1))
            p.setBrush(QColor(cc.red(), cc.green(), cc.blue(), 30))
            p.drawRoundedRect(chip, 8, 8)
            p.setFont(QFont("Segoe UI", 7, QFont.Bold))
            p.setPen(cc)
            p.drawText(chip, Qt.AlignCenter, "PROXY" if proxy_on else "DIRECT")


class DetailView(QFrame):
    """Drill-down for the selected distro: big rings, history chart and facts."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.name: str | None = None
        self.tile: Tile | None = None
        self.history: deque[Sample] = deque()

    def paintEvent(self, e):
        """Draw the widget."""
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        if not self.tile:
            p.save()
            p.setOpacity(0.18)
            p.translate(w / 2 - 50, self.height() / 2 - 70)
            paint_raccoon(p, 100)
            p.restore()
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(0, self.height() / 2 + 50, w, 24), Qt.AlignCenter, "Select a distro to inspect it")
            return
        t, s = self.tile, self.tile.sample
        col = score_color(t.score)
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", 15, QFont.Bold))
        p.drawText(QRectF(18, 14, w - 36, 28), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(t.name, Qt.ElideRight, w - 36))
        p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
        p.setPen(QColor(LEVEL[t.level]))
        p.drawText(QRectF(18, 42, w - 36, 18), Qt.AlignVCenter, t.diag)
        if s is None:
            p.setPen(QColor("#7d869c"))
            p.drawText(QRectF(18, 90, w - 36, 40), Qt.AlignTop | Qt.TextWordWrap,
                       "This distro is not running. Click Sync in the Sync tab to wake it, or start it yourself.")
            return

        # health ring
        c = QPointF(w / 2, 128)
        halo = QColor(col)
        halo.setAlpha(48)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(c, 64, 64)
        draw_ring(p, c, 52, (t.score or 0) / 100, col, 10)
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", 28, QFont.Bold))
        p.drawText(QRectF(c.x() - 50, c.y() - 26, 100, 40), Qt.AlignCenter, str(t.score))
        p.setPen(QColor("#7d869c"))
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.drawText(QRectF(c.x() - 50, c.y() + 12, 100, 16), Qt.AlignCenter, "HEALTH")

        # three resource rings
        for i, (label, v) in enumerate((("CPU", s.cpu), ("MEMORY", s.mem_pct), ("DISK", s.disk_pct))):
            cx = w * (i + 0.5) / 3
            cc = QPointF(cx, 262)
            draw_ring(p, cc, 30, v / 100, load_color(v), 6)
            p.setPen(QColor("white"))
            p.setFont(QFont("Segoe UI", 11, QFont.Bold))
            p.drawText(QRectF(cx - 30, cc.y() - 12, 60, 24), Qt.AlignCenter, f"{v:.0f}%")
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
            p.drawText(QRectF(cx - 40, cc.y() + 34, 80, 14), Qt.AlignCenter, label)

        # history chart
        chart = QRectF(18, 330, w - 36, 90)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        for k in range(5):
            y = chart.top() + chart.height() * k / 4
            p.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
        p.setPen(QColor("#7d869c"))
        p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
        p.drawText(QRectF(chart.left(), chart.top() - 16, 200, 14), Qt.AlignLeft, "LAST 3 MINUTES")
        for attr, color in (("cpu", "#ff7a45"), ("mem_pct", "#4dd0ff")):
            pts = [getattr(h, attr) for h in self.history]
            if len(pts) < 2:
                continue
            path = QPainterPath()
            for k, v in enumerate(pts):
                pt = QPointF(chart.right() - chart.width() * (len(pts) - 1 - k) / 59,
                             chart.bottom() - chart.height() * min(v, 100) / 100)
                path.moveTo(pt) if k == 0 else path.lineTo(pt)
            gl = QColor(color)
            gl.setAlpha(60)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(gl, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
            p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
        p.setPen(QColor("#ff7a45"))
        p.drawText(QRectF(chart.right() - 110, chart.top() - 16, 50, 14), Qt.AlignRight, "CPU")
        p.setPen(QColor("#4dd0ff"))
        p.drawText(QRectF(chart.right() - 55, chart.top() - 16, 55, 14), Qt.AlignRight, "MEMORY")

        # facts
        days, rem = divmod(s.uptime, 86400)
        up = f"{days}d {rem // 3600}h" if days else f"{rem // 3600}h {rem % 3600 // 60}m"
        tls = (f"ok, {s.trust_ms:.0f} ms" if s.trust == "ok" else
               f"failed ({'certificate' if s.trust_reason == 'cert' else 'network'})" if s.trust == "fail"
               else "not tested")
        facts = (("Uptime", up), ("Processes", str(s.procs)), ("Memory used", f"{s.mem_mb:.0f} MB"),
                 ("Proxy", s.proxy or "none (direct)"), ("TLS check", tls))
        y = 440
        for k, v in facts:
            p.setFont(QFont("Segoe UI", 9))
            p.setPen(QColor("#7d869c"))
            p.drawText(QRectF(18, y, 110, 20), Qt.AlignVCenter, k)
            p.setPen(QColor("#d7dcea"))
            p.drawText(QRectF(130, y, w - 148, 20), Qt.AlignVCenter,
                       p.fontMetrics().elidedText(v, Qt.ElideRight, w - 148))
            y += 24


class Inspector(QWidget):
    """Right-hand panel for the selected distro: Overview, Memory, Disk and Trust tabs."""

    scan_requested = Signal(str, str, float)

    def __init__(self, default_url: str = "https://example.com"):
        super().__init__()
        self.setFixedWidth(440)
        self.detail, self.memory, self.disk = DetailView(), MemoryView(), DiskView()
        self.trust = TrustView(default_url)
        self.stack = QStackedWidget()
        for w in (self.detail, self.memory, self.disk, self.trust):
            self.stack.addWidget(w)
        nav = QHBoxLayout()
        nav.setSpacing(0)
        self.tabs = []
        for i, label in enumerate(("OVERVIEW", "MEMORY", "DISK", "TRUST")):
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setStyleSheet("padding: 6px 14px;")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.show_tab(i))
            self.tabs.append(b)
            nav.addWidget(b)
        nav.addStretch()
        self.tabs[0].setChecked(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(nav)
        lay.addWidget(self.stack, 1)
        self.disk.scan_requested.connect(self.scan_requested)

    def show_tab(self, i: int):
        """Show the Overview (0), Memory (1), Disk (2) or Trust (3) tab."""
        self.stack.setCurrentIndex(i)
        for k, b in enumerate(self.tabs):
            b.setChecked(k == i)
        if i == 3:
            self.trust.ensure_checked()

    def select(self, tile: Tile, history):
        """Point every tab at `tile`, with `history` for the overview chart."""
        self.detail.tile = self.memory.tile = tile
        self.detail.history = history
        self.disk.set_distro(tile)
        self.trust.set_distro(tile.name, tile.sample is not None)
        if self.stack.currentIndex() == 3:
            self.trust.ensure_checked()


class HealthPage(QWidget):
    """The Health tab: a wall of distro tiles and the inspector for the selected one."""

    scan_requested = Signal(str, str, float)

    def __init__(self, default_url: str = "https://example.com"):
        super().__init__()
        self.tiles: dict[str, Tile] = {}
        self.history: dict[str, deque[Sample]] = {}
        self.states: dict[str, str] = {}
        self.cntlm: bool | None = None
        self.selected: str | None = None
        self._laid_cols = 0

        self.summary = QLabel("Waiting for first health sample…")
        self.summary.setTextFormat(Qt.RichText)
        self.heavy = QLabel()
        self.heavy.setObjectName("sub")
        self.chip = QLabel()
        self.chip.hide()
        top = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(self.summary)
        left.addWidget(self.heavy)
        top.addLayout(left, 1)
        top.addWidget(self.chip)

        self.grid = QGridLayout()
        self.grid.setSpacing(GAP)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        host = QWidget()
        host.setLayout(self.grid)
        host.setStyleSheet("background:transparent;")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet(SCROLL_STYLE)
        self.scroll.setWidget(host)
        self.inspector = Inspector(default_url)
        self.inspector.scan_requested.connect(self.scan_requested)

        body = QHBoxLayout()
        body.addWidget(self.scroll, 1)
        body.addWidget(self.inspector)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addLayout(body, 1)

        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(33)

    def _cols(self) -> int:
        return max(1, (self.scroll.viewport().width() + GAP) // (TILE_W + GAP))

    def _tick(self):
        if not self.isVisible():
            return
        if self._cols() != self._laid_cols:  # window resized or tab just became visible
            self._relayout()
        for tile in self.tiles.values():
            tile.update()
        self.inspector.stack.currentWidget().update()

    def resizeEvent(self, e):
        """Reflow the tiles for the new width."""
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        cols = self._laid_cols = self._cols()
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        for i, name in enumerate(sorted(self.tiles, key=str.lower)):
            self.grid.addWidget(self.tiles[name], i // cols, i % cols)

    def set_statuses(self, statuses):
        """Sync the tile set with the distro list from the latest sync check."""
        names = {s.name for s in statuses}
        for gone in set(self.tiles) - names:
            self.tiles.pop(gone).deleteLater()
        for s in statuses:
            self.states[s.name] = s.state
            if s.name not in self.tiles:
                tile = Tile(s.name)
                tile.clicked.connect(self.select)
                self.tiles[s.name] = tile
                self.history[s.name] = deque(maxlen=60)
                tile.history = self.history[s.name]
            tile = self.tiles[s.name]
            if s.state == "stopped":
                tile.sample = None
            tile.state = s.state
            self._refresh_tile(s.name)
        self._relayout()
        self._summarise()

    def on_disk(self, distro: str, path: str, result, error: str):
        """Pass a disk scan result to the disk view."""
        self.inspector.disk.show_result(distro, path, result, error)

    def select(self, name: str):
        """Select the tile for `name` and show it in the inspector."""
        self.selected = name
        for n, t in self.tiles.items():
            t.selected = n == name
        self.inspector.select(self.tiles[name], self.history[name])

    def _refresh_tile(self, name: str):
        tile = self.tiles[name]
        tile.score = health_score(tile.state, tile.sample)
        tile.diag, tile.level = diagnose(tile.state, tile.sample, self.cntlm)

    def on_frame(self, f: Frame):
        """Apply a health poll: update tiles, history, the CNTLM chip and the summary lines."""
        self.cntlm = f.cntlm
        self.inspector.disk.set_vhdx(f.vhdx)
        for name, s in f.samples.items():
            if name in self.tiles:
                self.tiles[name].sample = s
                self.history[name].append(s)
        for name in self.tiles:
            self._refresh_tile(name)
        heaviest = max(((m, proc, n) for n, s in f.samples.items() for proc, m in s.top[:1]), default=None)
        self.heavy.setText(f"Heaviest process across all distros: {heaviest[1]}, "
                           f"{fmt_kb(heaviest[0] * 1024)} in {heaviest[2]}"
                           if heaviest else "")
        if f.cntlm is None:
            self.chip.hide()
        else:
            c = COLORS["synced"] if f.cntlm else COLORS["error"]
            self.chip.setText(f"●  CNTLM {'RUNNING' if f.cntlm else 'OFF'}")
            self.chip.setStyleSheet(f"color:{c}; background:rgba({QColor(c).red()},{QColor(c).green()},"
                                    f"{QColor(c).blue()},0.14); border:1px solid {c}; border-radius:10px;"
                                    "padding:2px 10px; font-weight:600; font-family:'Segoe UI'; font-size:11px;")
            self.chip.show()
        self._summarise()

    def _summarise(self):
        scores = [t.score for t in self.tiles.values() if t.score is not None]
        bad = sum(1 for sc in scores if sc < 85)
        avg = round(sum(scores) / len(scores)) if scores else 0
        asleep = len(self.tiles) - len(scores)
        self.summary.setText(
            f"<span style='font-size:15px'><b>{len(scores)}</b> running &nbsp;·&nbsp; average health "
            f"<b style='color:{score_color(avg if scores else None).name()}'>{avg}</b> &nbsp;·&nbsp; "
            f"<b style='color:{COLORS['outofsync'] if bad else COLORS['synced']}'>{bad}</b> need attention"
            f" &nbsp;·&nbsp; <span style='color:#7d869c'>{asleep} asleep</span></span>")
