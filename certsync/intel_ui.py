"""Rule-free log views: message clusters, fleet comparison matrix and the since-baseline check."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .inspect_ui import pack_bubbles
from .logmine import Cluster, Diff, Matrix
from .theme import COLORS

SEV_COLOR = {"info": "#8e97ad", "warn": "#ffb347", "err": "#ff7a7a", "crit": "#ff4d6d"}
GOOD, AMBER, RED = COLORS["synced"], COLORS["outofsync"], COLORS["error"]


def _panel(p: QPainter, w: int, h: int):
    p.setPen(QPen(QColor(255, 255, 255, 25), 1))
    p.setBrush(QColor(4, 6, 10, 170))
    p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)


def _centered(p: QPainter, w: int, h: int, text: str):
    p.setPen(QColor("#7d869c"))
    p.setFont(QFont("Segoe UI", 10))
    p.drawText(QRectF(30, 0, w - 60, h), Qt.AlignCenter | Qt.TextWordWrap, text)


class ClusterView(QWidget):
    """Every distinct message type as a bubble. Size is how often it occurs; colour is how bad it looks."""
    picked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.clusters: list[Cluster] = []
        self.cur: dict[str, list[float]] = {}
        self.target: dict[str, tuple[float, float, float]] = {}
        self.hover: str | None = None
        self._size = (0, 0)
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(33)

    def set_clusters(self, clusters: list[Cluster]):
        """Show the 40 most interesting message types."""
        self.clusters = clusters[:40]
        self.cur = {}
        self._layout()

    def _layout(self):
        self._size = (self.width(), self.height())
        if not self.clusters or self.width() < 100:
            self.target = {}
            return
        weights = [1 + 2 * math.log2(1 + c.count) for c in self.clusters]
        lay = pack_bubbles(weights, self.width() - 24, self.height() - 70)
        self.target = {c.template: lay[i] for i, c in enumerate(self.clusters)}

    def _tick(self):
        if not self.isVisible():
            return
        if (self.width(), self.height()) != self._size:
            self._layout()
        moving = False
        for t, (tx, ty, tr) in self.target.items():
            c = self.cur.setdefault(t, [tx, ty, 0.0])
            for k, goal in enumerate((tx, ty, tr)):
                d = goal - c[k]
                if abs(d) > 0.3:
                    c[k] += d * 0.15
                    moving = True
        if moving:
            self.update()

    def _hit(self, pos) -> Cluster | None:
        cx, cy = self.width() / 2, 28 + (self.height() - 70) / 2
        for c in reversed(self.clusters):
            x, y, r = self.cur.get(c.template, (0, 0, 0))
            if r > 1 and math.hypot(pos.x() - (cx + x), pos.y() - (cy + y)) <= r:
                return c
        return None

    def mouseMoveEvent(self, e):
        """Highlight the bubble under the pointer."""
        c = self._hit(e.position())
        h = c.template if c else None
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):
        """Emit `picked` for the clicked bubble."""
        c = self._hit(e.position())
        if c:
            self.picked.emit(c)

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        _panel(p, w, h)
        if not self.clusters:
            _centered(p, w, h, "Scan a distro to see its message types")
            return
        p.setPen(QColor("#7d869c"))
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.drawText(QRectF(18, 10, w - 36, 16), Qt.AlignLeft,
                   f"{len(self.clusters)} MESSAGE TYPES  ·  SIZE = HOW OFTEN  ·  COLOUR = HOW BAD")
        cx, cy = w / 2, 28 + (h - 70) / 2
        hovered = None
        for c in reversed(self.clusters):  # small, interesting ones drawn on top
            x, y, r = self.cur.get(c.template, (0, 0, 0))
            if r < 1:
                continue
            pt = QPointF(cx + x, cy + y)
            interesting = min(c.interest / 6, 1.0)
            base = QColor(SEV_COLOR[c.sev])
            alpha = int(40 + 215 * interesting) if c.sev != "info" else int(30 + 90 * interesting)
            if c.template == self.hover:
                hovered = (c, pt, r)
            glow = QRadialGradient(QPointF(pt.x() - r * 0.3, pt.y() - r * 0.35), r * 1.3)
            hi, lo = QColor(base), QColor(base)
            hi.setAlpha(min(alpha + 40, 255))
            lo.setAlpha(int(alpha * 0.55))
            glow.setColorAt(0, hi)
            glow.setColorAt(1, lo)
            p.setBrush(glow)
            edge = QColor(base)
            edge.setAlpha(min(alpha + 30, 255) if c.template != self.hover else 255)
            p.setPen(QPen(edge, 2 if c.template == self.hover else 1))
            p.drawEllipse(pt, r, r)
            if r > 26:
                p.setPen(QColor(255, 255, 255, 235 if c.sev != "info" else 150))
                p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
                p.drawText(QRectF(pt.x() - r + 6, pt.y() - 9, r * 2 - 12, 14), Qt.AlignCenter,
                           p.fontMetrics().elidedText(c.template, Qt.ElideRight, int(r * 2 - 14)))
                p.setFont(QFont("Segoe UI", 8))
                p.drawText(QRectF(pt.x() - r, pt.y() + 4, r * 2, 14), Qt.AlignCenter, f"×{c.count}")
        if hovered:
            c, pt, r = hovered
            p.setFont(QFont("Segoe UI", 9))
            text = p.fontMetrics().elidedText(c.template, Qt.ElideRight, int(w - 60))
            info = f"×{c.count}  ·  {', '.join(sorted(c.sources))}  ·  click to see the lines"
            pill = QRectF(18, h - 50, w - 36, 38)
            p.setPen(QPen(QColor(SEV_COLOR[c.sev]), 1))
            p.setBrush(QColor(8, 12, 18, 240))
            p.drawRoundedRect(pill, 10, 10)
            p.setPen(QColor("white"))
            p.drawText(pill.adjusted(12, 4, -12, -18), Qt.AlignVCenter | Qt.AlignLeft, text)
            p.setPen(QColor("#9aa3b8"))
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(pill.adjusted(12, 20, -12, -2), Qt.AlignVCenter | Qt.AlignLeft, info)


class FleetView(QWidget):
    """Plain-language comparison: which messages appear on the broken distros but not on the healthy ones."""

    def __init__(self):
        super().__init__()
        self.m: Matrix | None = None
        self.busy = False

    def set_matrix(self, m: Matrix | None):
        """Show a fleet comparison, or the empty state for None."""
        self.m = m
        self.update()

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        _panel(p, w, h)
        m = self.m
        if self.busy and not m:
            _centered(p, w, h, "Reading logs from every running distro…")
            return
        if not m or not m.rows:
            _centered(p, w, h, "Compare the logs of all running distros.\n\n"
                               "If the broken distros share an error that the healthy ones never show, "
                               "that error is very likely the cause.\n\nPress Scan fleet to start.")
            return
        bad = [n for n in m.rows if n in m.broken]
        good = [n for n in m.rows if n not in m.broken]

        # question and answer
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.setPen(QColor("#7d869c"))
        p.drawText(QRectF(22, 14, w - 44, 16), Qt.AlignLeft,
                   f"WHAT DO THE {len(bad)} BROKEN DISTROS HAVE IN COMMON THAT THE {len(good)} HEALTHY ONES DON'T?")
        shared = [c for c in m.cols if c.only_broken]
        if not bad:
            answer, colour = "Nothing is broken right now, so there is nothing to compare.", GOOD
        elif not good:
            answer, colour = "Every scanned distro is unhealthy, so there is no healthy one to compare against.", AMBER
        elif shared:
            plural = "s are" if len(shared) != 1 else " is"
            answer = (f"{len(shared)} error message{plural} only found on broken distros. "
                      "Start with the top one.")
            colour = "white"
        else:
            answer, colour = "No error is unique to the broken distros. The cause may not show up in these logs.", AMBER
        p.setFont(QFont("Segoe UI", 13, QFont.DemiBold))
        p.setPen(QColor(colour))
        p.drawText(QRectF(22, 32, w - 44, 28), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(answer, Qt.ElideRight, w - 44))

        # one card per message, most telling first
        rows = (shared or [c for c in m.cols if c.sev != "info"])[:6]
        y = 76
        card_h = 76
        for i, col in enumerate(rows):
            if y + card_h > h - 10:
                break
            box = QRectF(18, y, w - 36, card_h)
            accent = QColor(RED if col.only_broken else SEV_COLOR[col.sev])
            bg = QColor(255, 255, 255, 14 if i else 22)
            p.setPen(QPen(QColor(255, 255, 255, 22), 1))
            p.setBrush(bg)
            p.drawRoundedRect(box, 10, 10)
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(box.left(), box.top() + 10, 4, card_h - 20), 2, 2)

            # the message itself
            p.setFont(QFont("Consolas", 10))
            p.setPen(QColor("white"))
            p.drawText(QRectF(box.left() + 18, box.top() + 8, box.width() - 36, 20), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(col.sample, Qt.ElideRight, int(box.width() - 36)))

            # where it appears, as counts and dots
            on_bad = [n for n in bad if n in col.counts]
            on_good = [n for n in good if n in col.counts]
            yy = box.top() + 36
            x = box.left() + 18
            for label, names, total, hit in (("Broken", on_bad, bad, RED), ("Healthy", on_good, good, GOOD)):
                p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
                p.setPen(QColor("#d7dcea"))
                text = f"{label}: {len(names)} of {len(total)}"
                tw = p.fontMetrics().horizontalAdvance(text)
                p.drawText(QRectF(x, yy, tw + 4, 18), Qt.AlignVCenter | Qt.AlignLeft, text)
                dx = x + tw + 14
                for n in total:
                    on = n in names
                    c = QColor(hit) if on else QColor(255, 255, 255, 30)
                    p.setPen(Qt.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(QPointF(dx, yy + 9), 5, 5)
                    dx += 14
                x = dx + 34
            if on_bad:
                p.setFont(QFont("Segoe UI", 8))
                p.setPen(QColor("#7d869c"))
                names = ", ".join(on_bad[:4]) + (f" +{len(on_bad) - 4}" if len(on_bad) > 4 else "")
                p.drawText(QRectF(x, yy, box.right() - x - 18, 18), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(f"on {names}", Qt.ElideRight, int(box.right() - x - 18)))
            y += card_h + 10


class DiffView(QWidget):
    """What happened in the logs after the baseline: still failing, gone quiet, or brand new."""

    def __init__(self):
        super().__init__()
        self.d: Diff | None = None
        self.baseline_note = ""

    def set_diff(self, d: Diff | None, note: str = ""):
        """Show a since-baseline comparison, or `note` while there is none yet."""
        self.d, self.baseline_note = d, note
        self.update()

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        _panel(p, w, h)
        d = self.d
        if d is None:
            _centered(p, w, h, self.baseline_note or
                      "1. Scan a distro   2. Set baseline (or sync from the doctor)\n"
                      "3. Run your failing command again   4. Press Check now\n\n"
                      "Only log lines written after the baseline are examined.")
            return
        p.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        p.setPen(QColor("white"))
        verdict = ("Nothing is failing in the lines written since the baseline." if not d.still and not d.fresh
                   else f"{len(d.still)} problem type{'s' if len(d.still) != 1 else ''} still happening"
                        + (f", {len(d.fresh)} new" if d.fresh else ""))
        p.drawText(QRectF(18, 10, w - 36, 22), Qt.AlignVCenter | Qt.AlignLeft, verdict)
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#7d869c"))
        p.drawText(QRectF(18, 34, w - 36, 16), Qt.AlignLeft,
                   f"{d.new_lines} new log lines since the baseline. "
                   "A problem that is quiet may simply not have been tried again.")
        groups = ((f"STILL HAPPENING  {len(d.still)}", d.still, AMBER),
                  (f"NEW PROBLEMS  {len(d.fresh)}", d.fresh, RED),
                  (f"QUIET SINCE BASELINE  {len(d.quiet)}", d.quiet, GOOD))
        colw = (w - 36 - 2 * 14) / 3
        for gi, (title, items, color) in enumerate(groups):
            x = 18 + gi * (colw + 14)
            p.setPen(QColor(color))
            p.setFont(QFont("Segoe UI", 8, QFont.Bold))
            p.drawText(QRectF(x, 66, colw, 16), Qt.AlignLeft, title)
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(QPointF(x, 86), QPointF(x + colw, 86))
            y = 96
            p.setFont(QFont("Segoe UI", 9))
            for c in items[:9]:
                box = QRectF(x, y, colw, 46)
                bg = QColor(color)
                bg.setAlpha(22)
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(box, 8, 8)
                p.setPen(QColor("white"))
                p.drawText(box.adjusted(10, 5, -8, -22), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(c.template, Qt.ElideRight, int(colw - 20)))
                p.setPen(QColor("#9aa3b8"))
                p.setFont(QFont("Segoe UI", 8))
                p.drawText(box.adjusted(10, 24, -8, -3), Qt.AlignVCenter | Qt.AlignLeft, f"×{c.count}")
                p.setFont(QFont("Segoe UI", 9))
                y += 52
            if not items:
                p.setPen(QColor("#5b6478"))
                p.drawText(QRectF(x, y, colw, 20), Qt.AlignLeft, "none")
            elif len(items) > 9:
                p.setPen(QColor("#7d869c"))
                p.drawText(QRectF(x, y, colw, 18), Qt.AlignLeft, f"+{len(items) - 9} more")
