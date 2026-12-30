"""Logs tab: a smooth log viewer with a minimap, and the log doctor's findings beside it."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import backend
from .demo import DemoFleet
from .intel_ui import ClusterView, DiffView, FleetView
from .logdoctor import SEV_ORDER, Finding, Line, classify
from .logmine import compare, fleet, mine
from .raccoon import paint_raccoon
from .theme import COLORS, SCROLL_STYLE

SEV_COLOR = {"info": "#8e97ad", "warn": "#ffb347", "err": "#ff7a7a", "crit": "#ff4d6d"}
SEV_LABEL = {"warn": "WARNING", "err": "ERROR", "crit": "CRITICAL"}
LINE_H = 19
MAP_W = 22

COMBO_STYLE = """
QComboBox { background: rgba(255,255,255,0.07); color: #d7dcea; border: 1px solid rgba(255,255,255,0.12);
            border-radius: 8px; padding: 6px 10px; min-width: 190px; font-family: 'Segoe UI'; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #10141f; color: #d7dcea; selection-background-color: #e95420;
                              border: 1px solid rgba(255,255,255,0.15); outline: 0; }
"""


class LogView(QWidget):
    """Virtualised log list: severity gutter, highlighted matches, focus mode and a clickable minimap."""

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.lines: list[Line] = []
        self.focus: set[int] | None = None
        self.off = self.target = 0.0
        self.selected = -1
        self.font = QFont("Consolas", 10)
        self._drag = False
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(16)

    # -- data / scrolling
    def set_lines(self, lines: list[Line]):
        """Show `lines` from the top, clearing selection and focus."""
        self.lines = lines
        self.off = self.target = 0.0
        self.selected = -1
        self.focus = None
        self.update()

    def set_focus(self, idx: set[int] | None):
        """Dim every line not in `idx`; None shows all lines normally."""
        self.focus = idx
        self.update()

    def _max_off(self) -> float:
        return max(0.0, len(self.lines) * LINE_H - self.height() + 12)

    def scroll_to_line(self, i: int):
        """Scroll smoothly so line `i` sits a third of the way down."""
        self.target = min(max(0.0, i * LINE_H - self.height() / 3), self._max_off())

    def wheelEvent(self, e):
        """Scroll four lines per wheel step."""
        self.target = min(max(0.0, self.target - e.angleDelta().y() / 120 * LINE_H * 4), self._max_off())

    def _tick(self):
        if abs(self.target - self.off) > 0.4:
            self.off += (self.target - self.off) * 0.2
            self.update()
        elif self.off != self.target:
            self.off = self.target
            self.update()

    # -- minimap interaction
    def _in_map(self, x: float) -> bool:
        return x >= self.width() - MAP_W

    def _map_jump(self, y: float):
        if self.lines:
            frac = min(max((y - 6) / max(self.height() - 12, 1), 0), 1)
            self.target = self.off = min(max(0.0, frac * len(self.lines) * LINE_H - self.height() / 2), self._max_off())
            self.update()

    def mousePressEvent(self, e):
        """Select a line, or jump when the minimap is clicked."""
        if self._in_map(e.position().x()):
            self._drag = True
            self._map_jump(e.position().y())
        else:
            i = int((e.position().y() + self.off) // LINE_H)
            self.selected = i if 0 <= i < len(self.lines) else -1
            self.update()

    def mouseMoveEvent(self, e):
        """Drag the minimap, or show the full line under the pointer as a tooltip."""
        if self._drag:
            self._map_jump(e.position().y())
        else:
            i = int((e.position().y() + self.off) // LINE_H)
            over_line = 0 <= i < len(self.lines) and not self._in_map(e.position().x())
            self.setToolTip(self.lines[i].text if over_line else "")

    def mouseReleaseEvent(self, _):
        """Stop dragging the minimap."""
        self._drag = False

    # -- painting
    def paintEvent(self, _):
        """Draw the visible lines and the minimap."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(QPen(QColor(255, 255, 255, 25), 1))
        p.setBrush(QColor(4, 6, 10, 170))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)
        if not self.lines:
            p.save()
            p.setOpacity(0.15)
            p.translate(w / 2 - 45, h / 2 - 80)
            paint_raccoon(p, 90)
            p.restore()
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(0, h / 2 + 24, w, 24), Qt.AlignCenter,
                       "Choose a distro and press Scan logs, or paste an error")
            return

        p.setFont(self.font)
        fm = QFontMetrics(self.font)
        cw = fm.horizontalAdvance("0")
        first = max(int(self.off // LINE_H), 0)
        last = min(int((self.off + h) // LINE_H) + 1, len(self.lines))
        text_x = 8 + 3 + 5 + cw * 5 + 8 + 56
        avail = w - MAP_W - text_x - 8
        p.save()
        p.setClipRect(QRectF(1, 1, w - 2, h - 2))
        for i in range(first, last):
            ln = self.lines[i]
            y = i * LINE_H - self.off + 6
            dim = self.focus is not None and i not in self.focus
            col = QColor(SEV_COLOR[ln.sev])
            if ln.finding >= 0 and not dim:
                bg = QColor(SEV_COLOR[ln.sev])
                bg.setAlpha(34 if self.focus is not None else 18)
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRect(QRectF(4, y, w - MAP_W - 8, LINE_H))
            if i == self.selected:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 22))
                p.drawRect(QRectF(4, y, w - MAP_W - 8, LINE_H))
            p.setOpacity(0.28 if dim else 1.0)
            if ln.sev != "info":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawRoundedRect(QRectF(8, y + 2, 3, LINE_H - 4), 1.5, 1.5)
            p.setPen(QColor("#4b5368"))
            p.drawText(QRectF(16, y, cw * 5, LINE_H), Qt.AlignVCenter | Qt.AlignRight, str(ln.n + 1))
            p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
            p.setPen(QColor("#6a7390"))
            p.drawText(QRectF(16 + cw * 5 + 8, y, 52, LINE_H), Qt.AlignVCenter | Qt.AlignLeft, ln.src.upper())
            p.setFont(self.font)
            text = ln.text.replace("\t", "    ")
            if ln.span:
                a, b = ln.span
                x0 = text_x + fm.horizontalAdvance(text[:a])
                width = fm.horizontalAdvance(text[a:b])
                if x0 < text_x + avail:
                    hl = QColor(col)
                    hl.setAlpha(70)
                    p.setPen(Qt.NoPen)
                    p.setBrush(hl)
                    p.drawRoundedRect(QRectF(x0 - 1, y + 2, min(width + 2, text_x + avail - x0), LINE_H - 4), 3, 3)
            p.setPen(col if ln.sev != "info" else QColor("#aeb7cc"))
            p.drawText(QRectF(text_x, y, avail, LINE_H), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(text, Qt.ElideRight, int(avail)))
            p.setOpacity(1.0)
        p.restore()

        # minimap
        mh = h - 12
        mx = w - MAP_W + 4
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 12))
        p.drawRoundedRect(QRectF(mx, 6, MAP_W - 10, mh), 4, 4)
        n = len(self.lines)
        rows = max(int(mh), 1)
        worst = [0] * rows
        for ln in self.lines:
            r = min(int(ln.n / n * rows), rows - 1)
            worst[r] = max(worst[r], SEV_ORDER[ln.sev])
        names = ["info", "warn", "err", "crit"]
        for r, sev in enumerate(worst):
            if sev:
                c = QColor(SEV_COLOR[names[sev]])
                c.setAlpha(230)
                p.setBrush(c)
                p.drawRect(QRectF(mx + 1, 6 + r, MAP_W - 12, 2))
        top = 6 + self.off / (n * LINE_H) * mh
        height = min(h / (n * LINE_H), 1) * mh
        p.setPen(QPen(QColor(255, 255, 255, 140), 1))
        p.setBrush(QColor(255, 255, 255, 18))
        p.drawRoundedRect(QRectF(mx - 1, top, MAP_W - 8, max(height, 6)), 3, 3)


class FindingCard(QFrame):
    """A known-fix card: title, severity, explanation and an optional fix button."""

    selected = Signal(int)
    action = Signal(str)

    def __init__(self, idx: int, f: Finding):
        super().__init__()
        self.idx, self.f, self.on = idx, f, False
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        col = SEV_COLOR[f.rule.severity]
        title = QLabel(f.rule.title)
        title.setStyleSheet("font-weight:700; font-size:13px; color:white;")
        title.setWordWrap(True)
        pill = QLabel(f"{SEV_LABEL[f.rule.severity]}  ·  {f.count} line{'s' if f.count != 1 else ''}")
        pill.setStyleSheet(f"color:{col}; font-size:10px; font-weight:700;")
        why = QLabel(f.rule.why)
        why.setWordWrap(True)
        why.setStyleSheet("color:#9aa3b8; font-size:11px;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 10, 12, 12)
        lay.addWidget(title)
        lay.addWidget(pill)
        lay.addWidget(why)
        if f.rule.fix:
            btn = QPushButton(f.rule.fix[1])
            btn.clicked.connect(lambda: self.action.emit(f.rule.fix[0]))
            row = QHBoxLayout()
            row.addWidget(btn)
            row.addStretch()
            lay.addLayout(row)

    def set_on(self, on: bool):
        """Show or hide the selection outline."""
        self.on = on
        self.update()

    def mousePressEvent(self, _):
        """Select this finding."""
        self.selected.emit(self.idx)

    def paintEvent(self, e):
        """Draw the severity stripe and the selection outline."""
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        col = QColor(SEV_COLOR[self.f.rule.severity])
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 12, 4, self.height() - 24), 2, 2)
        if self.on:
            col.setAlpha(200)
            p.setPen(QPen(col, 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)


class LogsPage(QWidget):
    """The Logs tab: lines with known fixes, message clusters, fleet comparison and the since-sync check."""

    fetched = Signal(object, str)
    fleet_fetched = Signal(object)
    action = Signal(str, str)  # action id, distro

    def __init__(self):
        super().__init__()
        self.demo: DemoFleet | None = None
        self.raw: list[tuple[str, str]] = []
        self.lines: list[Line] = []
        self.findings: list[Finding] = []
        self.cards: list[FindingCard] = []
        self.sel = -1
        self.label = ""
        self.mode = 0
        self.phase: dict[str, int] = {}  # demo only: 1 once a baseline exists, so rescans show post-sync logs
        self.broken_fn = None
        self.clusters = []
        self.baseline_set: set = set()
        self.baseline_clusters = []
        self._purpose = "scan"
        self.setStyleSheet(COMBO_STYLE)

        self.distro = QComboBox()
        self.source = QComboBox()
        self.source.addItem("All sources", None)
        self.scan = QPushButton("Scan logs")
        self.paste_btn = QPushButton("Paste error")
        self.paste_btn.setObjectName("ghost")
        self.status = QLabel("")
        self.status.setObjectName("sub")
        top = QHBoxLayout()
        for w in (self.distro, self.source, self.scan, self.paste_btn):
            top.addWidget(w)
        top.addWidget(self.status, 1)

        self.view = LogView()
        self.paste = QPlainTextEdit()
        self.paste.setPlaceholderText("Paste the output of a failing command here, then press Analyze")
        self.paste.setStyleSheet("QPlainTextEdit{background:rgba(4,6,10,0.7); color:#d7dcea; border:1px solid "
                                 "rgba(255,255,255,0.12); border-radius:12px; font-family:Consolas; font-size:12px;}")
        self.analyze = QPushButton("Analyze")
        pbox = QWidget()
        pl = QVBoxLayout(pbox)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.paste, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.analyze)
        pl.addLayout(row)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(pbox)
        self.cluster_view, self.fleet_view, self.diff_view = ClusterView(), FleetView(), DiffView()
        for w in (self.cluster_view, self.fleet_view, self.diff_view):  # stack indices 2, 3, 4
            self.stack.addWidget(w)

        head = QLabel("KNOWN FIXES")
        head.setStyleSheet("color:#7d869c; font-size:11px; font-weight:700;")
        self.verdict = QLabel("Scan a distro to begin")
        self.verdict.setStyleSheet("font-size:15px; font-weight:600; color:white;")
        self.verdict.setWordWrap(True)
        self.cards_box = QVBoxLayout()
        self.cards_box.setAlignment(Qt.AlignTop)
        host = QWidget()
        host.setLayout(self.cards_box)
        host.setStyleSheet("background:transparent;")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(SCROLL_STYLE)
        scroll.setWidget(host)
        side = QWidget()
        side.setFixedWidth(380)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(head)
        sl.addWidget(self.verdict)
        sl.addWidget(scroll, 1)

        body = QHBoxLayout()
        body.addWidget(self.stack, 1)
        body.addWidget(side)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        modes = QHBoxLayout()
        self.mode_btns: dict[int, QPushButton] = {}
        for label, idx in (("LINES", 0), ("CLUSTERS", 2), ("FLEET", 3), ("SINCE SYNC", 4)):
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, idx=idx: self.set_mode(idx))
            self.mode_btns[idx] = b
            modes.addWidget(b)
        modes.addStretch()
        self.fleet_btn = QPushButton("Scan fleet")
        self.base_btn = QPushButton("Set baseline")
        self.base_btn.setObjectName("ghost")
        self.check_btn = QPushButton("Check now")
        for b in (self.fleet_btn, self.base_btn, self.check_btn):
            modes.addWidget(b)
        lay.addLayout(modes)
        lay.addLayout(body, 1)
        self.fleet_btn.clicked.connect(self.scan_fleet)
        self.base_btn.clicked.connect(lambda: self.set_baseline())
        self.check_btn.clicked.connect(lambda: self.start_scan("check"))
        self.cluster_view.picked.connect(self.on_cluster)
        self.fleet_fetched.connect(self.on_fleet)
        self.set_mode(0)

        self.scan.clicked.connect(lambda: self.start_scan("scan"))
        self.paste_btn.clicked.connect(self.toggle_paste)
        self.analyze.clicked.connect(self.analyze_pasted)
        self.source.currentIndexChanged.connect(lambda _: self.apply())
        self.fetched.connect(self.on_fetched)

    # -- distro list
    def set_statuses(self, statuses):
        """Refresh the distro picker, keeping the selection; asleep distros are listed but disabled."""
        current = self.distro.currentData()
        self.distro.blockSignals(True)
        self.distro.clear()
        for s in sorted(statuses, key=lambda s: s.name.lower()):
            self.distro.addItem(s.name if s.running else f"{s.name}  (asleep)", s.name)
            if not s.running:
                self.distro.model().item(self.distro.count() - 1).setEnabled(False)
        idx = self.distro.findData(current)
        if idx >= 0:
            self.distro.setCurrentIndex(idx)
        else:
            for i in range(self.distro.count()):
                if self.distro.model().item(i).isEnabled():
                    self.distro.setCurrentIndex(i)
                    break
        self.distro.blockSignals(False)

    # -- fetching
    def start_scan(self, purpose: str = "scan"):
        """Read the selected distro's logs on a worker thread.

        `purpose` ``scan`` shows them; ``check`` compares them with the baseline."""
        name = self.distro.currentData()
        if not name:
            return
        if purpose == "check" and not self.baseline_set:
            self.status.setText("Set a baseline first")
            return
        self._purpose = purpose
        self.scan.setEnabled(False)
        self.check_btn.setEnabled(False)
        self.status.setText("Reading logs…")
        if self.stack.currentIndex() == 1:
            self.toggle_paste()

        def work():
            try:
                raw = (self.demo.logs(name, bool(self.phase.get(name))) if self.demo
                       else backend.fetch_logs(name))
                self.fetched.emit(raw, "")
            except Exception as e:  # noqa: BLE001
                self.fetched.emit([], str(e)[:160])

        threading.Thread(target=work, daemon=True).start()
        self.label = name

    def on_fetched(self, raw, error):
        """Handle fetched logs on the UI thread."""
        self.scan.setEnabled(True)
        self.check_btn.setEnabled(True)
        if error:
            self.status.setText(f"Could not read logs: {error}")
            return
        if self._purpose == "check":
            new = [r for r in raw if r not in self.baseline_set]
            self.diff_view.set_diff(compare(self.baseline_clusters, mine(new), len(new)))
            self.status.setText(f"{len(new)} new lines since the baseline")
            self.set_mode(4)
            return
        self.raw = raw
        sources = sorted({s for s, _ in raw})
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All sources", None)
        for s in sources:
            self.source.addItem(s, s)
        self.source.blockSignals(False)
        self.apply()

    def apply(self):
        """Analyse the lines for the selected source and refresh every view."""
        src = self.source.currentData()
        raw = [r for r in self.raw if src is None or r[0] == src]
        self.lines, self.findings = classify(raw)
        self.view.set_lines(self.lines)
        self.clusters = mine(raw)
        self.cluster_view.set_clusters(self.clusters)
        self.sel = -1
        self._build_cards()
        problems = sum(f.count for f in self.findings)
        self.status.setText(f"{len(self.lines)} lines  ·  {len(self.findings)} known problem type"
                            f"{'s' if len(self.findings) != 1 else ''}")
        if not self.lines:
            self.verdict.setText("No log lines found")
            self.verdict.setStyleSheet("font-size:15px; font-weight:600; color:#9aa3b8;")
        elif not self.findings:
            self.verdict.setText("No known fix patterns matched. Try Clusters or Fleet.")
            self.verdict.setStyleSheet(f"font-size:15px; font-weight:600; color:{COLORS['synced']};")
        else:
            worst = max(self.findings, key=lambda f: SEV_ORDER[f.rule.severity]).rule.severity
            self.verdict.setText(f"{len(self.findings)} problem{'s' if len(self.findings) != 1 else ''} found "
                                 f"in {problems} lines")
            self.verdict.setStyleSheet(f"font-size:15px; font-weight:600; color:{SEV_COLOR[worst]};")
            self.select(0)

    def _build_cards(self):
        while self.cards_box.count():
            w = self.cards_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.cards = []
        for i, f in enumerate(self.findings):
            c = FindingCard(i, f)
            c.selected.connect(self.select)
            c.action.connect(lambda a: self.action.emit(a, self.label))
            self.cards_box.addWidget(c)
            self.cards.append(c)

    def select(self, idx: int):
        """Focus the viewer on finding `idx`; selecting it again clears the focus."""
        self.sel = -1 if idx == self.sel else idx
        for i, c in enumerate(self.cards):
            c.set_on(i == self.sel)
        if self.sel >= 0:
            lines = self.findings[self.sel].lines
            self.view.set_focus(set(lines))
            self.view.scroll_to_line(lines[0])
        else:
            self.view.set_focus(None)

    # -- paste mode
    def toggle_paste(self):
        """Switch between the paste box and the current view."""
        on = self.stack.currentIndex() != 1
        self.stack.setCurrentIndex(1 if on else self.mode)
        self.paste_btn.setText("Back" if on else "Paste error")

    # -- modes
    def set_mode(self, idx: int):
        """Show Lines (0), Clusters (2), Fleet (3) or Since sync (4) and the buttons that apply."""
        self.mode = idx
        self.stack.setCurrentIndex(idx)
        self.paste_btn.setText("Paste error")
        for k, b in self.mode_btns.items():
            b.setChecked(k == idx)
        self.fleet_btn.setVisible(idx == 3)
        self.base_btn.setVisible(idx in (0, 2, 4))
        self.check_btn.setVisible(idx == 4)

    def on_cluster(self, c):
        """Clicking a bubble jumps to its lines in the log view."""
        self.set_mode(0)
        self.sel = -1
        for card in self.cards:
            card.set_on(False)
        self.view.set_focus(set(c.idx))
        self.view.scroll_to_line(c.idx[0])

    # -- fleet comparison
    def scan_fleet(self):
        """Read the logs of every running distro, six at a time, on a worker thread."""
        names = [self.distro.itemData(i) for i in range(self.distro.count()) if self.distro.model().item(i).isEnabled()]
        if not names:
            return
        self.fleet_btn.setEnabled(False)
        self.fleet_view.busy = True
        self.fleet_view.set_matrix(None)
        self.status.setText(f"Reading logs from {len(names)} distros…")

        def one(n):
            try:
                return n, (self.demo.logs(n, bool(self.phase.get(n))) if self.demo else backend.fetch_logs(n, 200))
            except Exception:  # noqa: BLE001
                return n, []

        def work():
            with ThreadPoolExecutor(6) as ex:
                self.fleet_fetched.emit(dict(ex.map(one, names)))

        threading.Thread(target=work, daemon=True).start()

    def on_fleet(self, results):
        """Build the fleet comparison once every distro's logs are in."""
        per = {n: mine(raw) for n, raw in results.items() if raw}
        broken = (self.broken_fn() if self.broken_fn else set()) & set(per)
        m = fleet(per, broken)
        self.fleet_view.busy = False
        self.fleet_view.set_matrix(m)
        self.fleet_btn.setEnabled(True)
        self.status.setText(f"{len(per)} distros compared  ·  {len(broken)} broken")

    # -- baseline for the since-sync check
    def set_baseline(self, note: str = ""):
        """Treat the current lines as the 'before' picture for the since-sync check."""
        if not self.raw:
            self.status.setText("Scan a distro first, then set the baseline")
            return
        self.baseline_set = set(self.raw)
        self.baseline_clusters = mine(self.raw)
        if self.demo and self.label:
            self.phase[self.label] = 1
        self.diff_view.set_diff(None, note or f"Baseline saved from {len(self.raw)} lines of {self.label}.\n\n"
                                              "Run your failing command again, then press Check now.")
        self.status.setText("Baseline saved")
        self.set_mode(4)

    def mark_sync(self, distro: str):
        """Called after a certificate sync: the logs up to now are the 'before' picture."""
        if self.raw and self.label == distro:
            self.set_baseline(f"Certificates were synced to {distro}.\n\n"
                              "Run your failing command again, then press Check now.")

    def analyze_pasted(self):
        """Analyse the pasted text as if it were a log."""
        text = self.paste.toPlainText()
        if not text.strip():
            return
        self.raw = [("pasted", ln) for ln in text.splitlines() if ln.strip()]
        self.label = self.distro.currentData() or ""
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All sources", None)
        self.source.blockSignals(False)
        self.set_mode(0)
        self.apply()
