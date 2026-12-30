"""Memory bubbles and disk treemap views for the Health drill-down."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme import COLORS, mix

PALETTE = ["#ff7a45", "#4dd0ff", "#2ee59d", "#b388ff", "#ffd166", "#ff5c8a", "#5eead4", "#8ab4ff"]


def fmt_kb(kb: float) -> str:
    """Human-readable size for a number of kilobytes."""
    mb = kb / 1024
    if mb >= 1024 * 1024:
        return f"{mb / 1048576:.1f} TB"
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB" if mb >= 1 else f"{kb:.0f} kB"


# ------------------------------------------------------------------ memory

def pack_bubbles(mbs: list[float], W: float, H: float) -> list[tuple[float, float, float]]:
    """Greedy circle packing, largest first, spiralling outwards. Returns (x, y, r) centred on 0,0."""
    k = min(W, H) * 0.30 / math.sqrt(max(mbs))
    for _ in range(14):
        rs = [max(k * math.sqrt(m), 9.0) for m in mbs]
        pts: list[tuple[float, float]] = []
        for i, r in enumerate(rs):
            if i == 0:
                pts.append((0.0, 0.0))
                continue
            ang, dist = 0.0, rs[0] * 0.5
            while True:
                x, y = math.cos(ang) * dist * 1.25, math.sin(ang) * dist * 0.85
                if all(math.hypot(x - px, y - py) >= r + pr + 4 for (px, py), pr in zip(pts, rs, strict=False)):
                    pts.append((x, y))
                    break
                ang += 0.3
                dist += 0.6
        placed = list(zip(pts, rs, strict=True))
        left = min(x - r for (x, _), r in placed)
        right = max(x + r for (x, _), r in placed)
        top = min(y - r for (_, y), r in placed)
        bottom = max(y + r for (_, y), r in placed)
        if right - left <= W - 8 and bottom - top <= H - 8:
            cx, cy = (left + right) / 2, (top + bottom) / 2
            return [(x - cx, y - cy, r) for (x, y), r in placed]
        k *= 0.9
    return [(0.0, 0.0, r) for r in rs]


class MemoryView(QFrame):
    """Process memory as animated bubbles, with a ranked list underneath."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.tile = None
        self.cur: dict[str, list[float]] = {}  # name -> x, y, r (animated)
        self._key = None
        self._target: dict[str, tuple[float, float, float]] = {}

    def paintEvent(self, e):
        """Draw the widget."""
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        s = self.tile.sample if self.tile else None
        if not s or not s.top:
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter,
                       "No process data. Distro asleep, or ps unavailable." if self.tile else "Select a distro")
            return
        top = s.top
        total = sum(m for _, m in top)
        p.setPen(QColor("#7d869c"))
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.drawText(QRectF(18, 12, w - 36, 16), Qt.AlignLeft, "MEMORY BY PROCESS")
        p.setPen(QColor("#d7dcea"))
        p.drawText(QRectF(18, 12, w - 36, 16), Qt.AlignRight, f"top {len(top)}: {fmt_kb(total * 1024)}")

        area_h = max(h - 160, 120)
        key = (self.tile.name, tuple((n, int(m // 25)) for n, m in top), w, area_h)
        if key != self._key:
            self._key = key
            lay = pack_bubbles([m for _, m in top], w - 24, area_h - 8)
            self._target = {n: lay[i] for i, (n, _) in enumerate(top)}
        for gone in set(self.cur) - set(self._target):
            self.cur.pop(gone)
        for name, (tx, ty, tr) in self._target.items():
            c = self.cur.setdefault(name, [tx, ty, 0.0])
            c[0] += (tx - c[0]) * 0.18
            c[1] += (ty - c[1]) * 0.18
            c[2] += (tr - c[2]) * 0.18

        centre = QPointF(w / 2, 36 + area_h / 2)
        n = len(top)
        for rank, (name, mb) in enumerate(top):
            x, y, r = self.cur.get(name, (0, 0, 0))
            if r < 1:
                continue
            col = mix("#ff7a45", "#4dd0ff", rank / max(n - 1, 1))
            pt = QPointF(centre.x() + x, centre.y() + y)
            halo = QColor(col)
            halo.setAlpha(70 if rank == 0 else 40)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(pt, r + 6, r + 6)
            g = QRadialGradient(QPointF(pt.x() - r * 0.3, pt.y() - r * 0.35), r * 1.3)
            hi = QColor(col).lighter(150)
            hi.setAlpha(230)
            lo = QColor(col)
            lo.setAlpha(130)
            g.setColorAt(0, hi)
            g.setColorAt(1, lo)
            p.setBrush(g)
            p.setPen(QPen(QColor(col), 1.5))
            p.drawEllipse(pt, r, r)
            if r > 15:
                p.setPen(QColor("white"))
                p.setFont(QFont("Segoe UI", 8 if r < 34 else 9, QFont.DemiBold))
                text = p.fontMetrics().elidedText(name, Qt.ElideRight, int(r * 1.8))
                p.drawText(QRectF(pt.x() - r, pt.y() - (11 if r > 34 else 7), r * 2, 14), Qt.AlignCenter, text)
                if r > 34:
                    p.setFont(QFont("Segoe UI", 8))
                    p.setPen(QColor(255, 255, 255, 200))
                    p.drawText(QRectF(pt.x() - r, pt.y() + 3, r * 2, 14), Qt.AlignCenter, fmt_kb(mb * 1024))

        # ranked list
        y = 44 + area_h
        peak = top[0][1]
        for rank, (name, mb) in enumerate(top[:5]):
            col = mix("#ff7a45", "#4dd0ff", rank / max(n - 1, 1))
            p.setFont(QFont("Segoe UI", 9))
            p.setPen(QColor("#d7dcea"))
            p.drawText(QRectF(18, y, 120, 18), Qt.AlignVCenter, p.fontMetrics().elidedText(name, Qt.ElideRight, 118))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            bar = QRectF(140, y + 6, w - 140 - 84, 6)
            p.drawRoundedRect(bar, 3, 3)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(bar.width() * mb / peak, 4), 6), 3, 3)
            p.setPen(QColor("#9aa3b8"))
            p.drawText(QRectF(w - 78, y, 60, 18), Qt.AlignVCenter | Qt.AlignRight, fmt_kb(mb * 1024))
            y += 22


# ------------------------------------------------------------------ disk

def squarify(sizes: list[float], rect: QRectF) -> list[QRectF]:
    """Squarified treemap layout for sizes sorted descending."""
    total = sum(sizes)
    if total <= 0 or rect.width() < 1 or rect.height() < 1:
        return [QRectF() for _ in sizes]
    scale = rect.width() * rect.height() / total
    areas = [s * scale for s in sizes]
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    out: list[QRectF] = []

    def worst(row, short):
        s = sum(row)
        return max(max(short * short * a / (s * s), s * s / (short * short * a)) for a in row)

    i = 0
    while i < len(areas):
        short = min(w, h)
        row = [areas[i]]
        i += 1
        while i < len(areas) and worst(row + [areas[i]], short) <= worst(row, short):
            row.append(areas[i])
            i += 1
        s = sum(row)
        if w >= h:
            cw, yy = s / h, y
            for a in row:
                rh = a / cw
                out.append(QRectF(x, yy, cw, rh))
                yy += rh
            x += cw
            w -= cw
        else:
            rh, xx = s / w, x
            for a in row:
                rw = a / rh
                out.append(QRectF(xx, y, rw, rh))
                xx += rw
            y += rh
            h -= rh
    return out


class Treemap(QWidget):
    """Squarified treemap of folder sizes. Click a folder block to open it."""

    opened = Signal(str, float)  # path, size in kB

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(240)
        self.entries: list[tuple[str, str, float, bool]] = []  # name, path, kB, can_open
        self.rects: list[QRectF] = []
        self.hover = -1
        self.t0 = 0.0
        self.scanning = False
        self.message = "Press Scan to map this distro's disk"
        t = QTimer(self)
        t.timeout.connect(self.update)
        t.start(33)

    def set_entries(self, entries):
        """Show `entries`, a list of (name, path, kB, can_open) sorted largest first."""
        self.entries = entries
        self.t0 = time.time()
        self.hover = -1
        self._layout()

    def _layout(self):
        self.rects = squarify([e[2] for e in self.entries], QRectF(self.rect()).adjusted(1, 1, -1, -1)) \
            if self.entries else []

    def resizeEvent(self, e):
        """Recompute the layout for the new size."""
        super().resizeEvent(e)
        self._layout()

    def mouseMoveEvent(self, e):
        """Track which block is under the pointer."""
        pos = e.position()
        self.hover = next((i for i, r in enumerate(self.rects) if r.contains(pos)), -1)
        self.setCursor(Qt.PointingHandCursor if self.hover >= 0 and self.entries[self.hover][3] else Qt.ArrowCursor)

    def leaveEvent(self, _):
        """Clear the hover highlight."""
        self.hover = -1

    def mousePressEvent(self, e):
        """Open the clicked folder."""
        if 0 <= self.hover < len(self.entries) and self.entries[self.hover][3]:
            self.opened.emit(self.entries[self.hover][1], self.entries[self.hover][2])

    def _paint_scanning(self, p: QPainter, now: float):
        """Minimal loading state: a single soft glow that breathes once every 6 seconds."""
        c = QPointF(self.width() / 2, self.height() / 2)
        breath = (math.sin(now * 2 * math.pi / 6.0) + 1) / 2
        green = QColor(COLORS["synced"])
        radius = 34 + 8 * breath
        glow = QRadialGradient(c, radius)
        core = QColor(green)
        core.setAlpha(int(70 + 50 * breath))
        glow.setColorAt(0, core)
        clear = QColor(green)
        clear.setAlpha(0)
        glow.setColorAt(1, clear)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, radius, radius)
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor(154, 163, 184, 200))
        p.drawText(QRectF(0, c.y() + 46, self.width(), 20), Qt.AlignCenter, "Mapping disk")

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = time.time()
        if self.scanning:
            self._paint_scanning(p, now)
            return
        if not self.entries:
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(self.rect()).adjusted(20, 0, -20, 0), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        total = sum(e[2] for e in self.entries)
        for i, (r, (name, _path, kb, can_open)) in enumerate(zip(self.rects, self.entries, strict=True)):
            k = min(max((now - self.t0) / 0.6, 0), 1)
            if k <= 0 or r.isEmpty():
                continue
            p.setOpacity(k)
            box = r.adjusted(2, 2, -2, -2)
            base = QColor("#5b6478") if not can_open else QColor(PALETTE[sum(map(ord, name)) % len(PALETTE)])
            hot = i == self.hover
            g = QLinearGradient(box.topLeft(), box.bottomRight())
            top_c, bot_c = QColor(base), QColor(base)
            top_c.setAlpha(150 if hot else 95)
            bot_c.setAlpha(80 if hot else 34)
            g.setColorAt(0, top_c)
            g.setColorAt(1, bot_c)
            p.setBrush(g)
            edge = QColor(base)
            edge.setAlpha(255 if hot else 160)
            p.setPen(QPen(edge, 2 if hot else 1))
            p.drawRoundedRect(box, 6, 6)
            if box.width() > 54 and box.height() > 30:
                p.setPen(QColor("white"))
                p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
                p.drawText(box.adjusted(7, 5, -5, 0), Qt.AlignTop | Qt.AlignLeft,
                           p.fontMetrics().elidedText(name, Qt.ElideRight, int(box.width() - 12)))
                p.setFont(QFont("Segoe UI", 8))
                p.setPen(QColor(255, 255, 255, 190))
                p.drawText(box.adjusted(7, 21, -5, 0), Qt.AlignTop | Qt.AlignLeft,
                           f"{fmt_kb(kb)}  ·  {kb / total * 100:.0f}%")
        p.setOpacity(1)
        if 0 <= self.hover < len(self.entries):
            name, path, kb, can_open = self.entries[self.hover]
            text = f"{path}   {fmt_kb(kb)}" + ("   click to open" if can_open else "")
            p.setFont(QFont("Segoe UI", 8))
            tw = p.fontMetrics().horizontalAdvance(text) + 18
            pill = QRectF(max(4, min(self.width() - tw - 4, self.rects[self.hover].center().x() - tw / 2)),
                          self.height() - 26, tw, 20)
            p.setPen(QPen(QColor(255, 255, 255, 80), 1))
            p.setBrush(QColor(8, 12, 18, 240))
            p.drawRoundedRect(pill, 10, 10)
            p.setPen(QColor("white"))
            p.drawText(pill, Qt.AlignCenter, text)


class VhdxBar(QWidget):
    """Windows-side VHDX size against space actually used inside the distro."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(66)
        self.vhdx = 0
        self.used_mb = 0.0

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.setPen(QColor("#7d869c"))
        p.drawText(QRectF(0, 0, w, 14), Qt.AlignLeft, "DISK FILE ON WINDOWS")
        if not self.vhdx:
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(QRectF(0, 20, w, 30), Qt.AlignLeft | Qt.AlignVCenter, "ext4.vhdx size not available")
            return
        used = min(self.used_mb * 1048576, self.vhdx)
        gap = self.vhdx - used
        bar = QRectF(0, 20, w, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 26))
        p.drawRoundedRect(bar, 7, 7)
        wasted = gap > 5 * 2 ** 30 and self.vhdx > used * 1.3
        g = QLinearGradient(bar.topLeft(), bar.topRight())
        g.setColorAt(0, QColor(COLORS["synced"]))
        g.setColorAt(1, QColor("#4dd0ff"))
        p.setBrush(g)
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(bar.width() * used / self.vhdx, 6), 14), 7, 7)
        if wasted:
            hatch = QColor(COLORS["outofsync"])
            hatch.setAlpha(118)
            x0 = bar.left() + bar.width() * used / self.vhdx
            p.setBrush(hatch)
            p.drawRoundedRect(QRectF(x0, bar.top(), bar.right() - x0, 14), 7, 7)
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor("#d7dcea"))
        p.drawText(QRectF(0, 38, w, 14), Qt.AlignLeft,
                   f"{fmt_kb(self.vhdx / 1024)} on disk  ·  {fmt_kb(used / 1024)} used inside")
        if wasted:
            p.setPen(QColor(COLORS["outofsync"]))
            p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
            p.drawText(QRectF(0, 52, w, 14), Qt.AlignLeft,
                       f"{fmt_kb(gap / 1024)} reclaimable: wsl --manage <name> --set-sparse true, or Optimize-VHD")


class DiskView(QFrame):
    """The Disk tab: VHDX size against used space, and a drill-down treemap filled by on-demand scans."""

    scan_requested = Signal(str, str, float)  # distro, path, hint kB

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.tile = None
        self.name: str | None = None
        self.path = "/"
        self.cache: dict[tuple[str, str], tuple[float, list]] = {}
        self.vhdx_by_name: dict[str, int] = {}

        self.crumb = QLabel("/")
        self.crumb.setStyleSheet("color:#d7dcea; font-family:Consolas; font-size:12px;")
        self.up = QPushButton("Up")
        self.up.setObjectName("ghost")
        self.scan = QPushButton("Scan")
        self.vbar = VhdxBar()
        self.map = Treemap()
        self.note = QLabel()
        self.note.setObjectName("sub")
        self.note.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(self.crumb, 1)
        head.addWidget(self.up)
        head.addWidget(self.scan)
        lay = QVBoxLayout(self)
        lay.addWidget(self.vbar)
        lay.addLayout(head)
        lay.addWidget(self.map, 1)
        lay.addWidget(self.note)
        self.scan.clicked.connect(lambda: self.request(self.path, 0))
        self.up.clicked.connect(self.go_up)
        self.map.opened.connect(lambda path, kb: self.request(path, kb))

    # -- state
    def set_distro(self, tile):
        """Switch to `tile`'s distro. A different distro starts again at / with no scan shown."""
        self.tile = tile
        if tile.name != self.name:
            self.name, self.path = tile.name, "/"
            self.map.scanning = False
            self.map.message = "Press Scan to map this distro's disk"
            self.map.entries, self.map.rects = [], []
            self._show_cached()
        self.refresh_vhdx()

    def refresh_vhdx(self):
        """Update the VHDX bar from the latest sizes and sample."""
        if self.tile:
            self.vbar.vhdx = self.vhdx_by_name.get(self.tile.name, 0)
            self.vbar.used_mb = self.tile.sample.used_mb if self.tile.sample else 0.0

    def set_vhdx(self, sizes: dict[str, int]):
        """Store the latest ext4.vhdx sizes, by distro name."""
        self.vhdx_by_name = sizes
        self.refresh_vhdx()

    def _show_cached(self):
        hit = self.cache.get((self.name, self.path))
        self.crumb.setText(self.path)
        self.up.setEnabled(self.path != "/")
        if hit:
            self._render(*hit)

    def _render(self, total_kb, kids):
        entries = [(n, p, kb, True) for n, p, kb in kids]
        rest = total_kb - sum(kb for _, _, kb in kids)
        if rest > total_kb * 0.01:
            entries.append(("(files here)", self.path, rest, False))
        entries.sort(key=lambda e: -e[2])
        self.map.set_entries(entries)
        self.note.setText(f"{self.path}: {fmt_kb(total_kb)} in {len(kids)} folders. Click a block to look inside.")

    def request(self, path: str, hint_kb: float):
        """Open `path`: show the cached result, or ask for a scan.

        `hint_kb` is the folder's size from its parent's scan; 0 means the user pressed Scan, which always rescans."""
        if not self.name:
            return
        self.path = path
        self.crumb.setText(path)
        self.up.setEnabled(path != "/")
        hit = self.cache.get((self.name, path))
        if hit and not hint_kb == 0:
            self._render(*hit)
            return
        self.map.scanning = True
        self.scan.setEnabled(False)
        self.note.setText("Scanning… large folders can take a while")
        self.scan_requested.emit(self.name, path, hint_kb)

    def go_up(self):
        """Open the parent folder, scanning it if it has not been scanned yet."""
        parent = self.path.rstrip("/").rsplit("/", 1)[0] or "/"
        self.path = parent
        self._show_cached()
        if not self.cache.get((self.name, parent)):
            self.request(parent, 0)

    def show_result(self, distro: str, path: str, result, error: str):
        """Show a scan result if it is for the folder on screen; cache it either way."""
        if distro != self.name or path != self.path:
            if result:
                self.cache[(distro, path)] = result
            return
        self.map.scanning = False
        self.scan.setEnabled(True)
        if error or not result:
            self.map.entries, self.map.rects = [], []
            self.map.message = f"Scan failed: {error or 'no data'}"
            self.note.setText("")
            return
        self.cache[(distro, path)] = result
        self._render(*result)
