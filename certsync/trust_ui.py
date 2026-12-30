"""Trust tab of the Health inspector: which tools trust the synced certificates, and a certificate chain viewer."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .paint import draw_lock
from .theme import COLORS, SCROLL_STYLE
from .trust import ChainVerdict, ToolTrust, common_name

GOOD, RED, GREY, AMBER = COLORS["synced"], COLORS["error"], COLORS["stopped"], COLORS["outofsync"]
TOOL_LABEL = {"curl": "curl", "git": "git", "python": "Python / pip", "node": "Node / npm", "java": "Java"}
INPUT_STYLE = ("background:rgba(255,255,255,0.06); color:white; border:1px solid rgba(255,255,255,0.12);"
               "border-radius:8px; padding:6px 10px; font-family:Consolas;")


class LockIcon(QWidget):
    """A padlock: shut and green when trusted, open and red when not, grey when the tool is absent."""

    def __init__(self, status: str):
        super().__init__()
        self.status = status
        self.setFixedSize(18, 22)

    def paintEvent(self, _):
        """Draw the lock."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = {"ok": GOOD, "own": RED}.get(self.status, GREY)
        draw_lock(p, 2, 3, QColor(color), closed=self.status != "own")


class ToolRow(QWidget):
    """One tool: lock, name, what was found, and a Fix button when it can be fixed."""

    fix = Signal(str)

    def __init__(self, t: ToolTrust):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.addWidget(LockIcon(t.status))
        name = QLabel(TOOL_LABEL.get(t.tool, t.tool))
        name.setStyleSheet(f"font-weight:600; color:{'#7d869c' if t.status == 'absent' else 'white'};")
        name.setFixedWidth(96)
        detail = QLabel(t.detail)
        detail.setStyleSheet(f"color:{RED if t.status == 'own' else '#9aa3b8'}; font-size:11px;")
        detail.setWordWrap(True)
        lay.addWidget(name)
        lay.addWidget(detail, 1)
        if t.fixable and t.status == "own":
            btn = QPushButton("Fix")
            btn.setStyleSheet("padding:4px 14px;")
            btn.clicked.connect(lambda: self.fix.emit(t.tool))
            lay.addWidget(btn)


class ChainCanvas(QWidget):
    """The chain as linked cards, server at the top and root at the bottom. The broken link is drawn in red."""

    def __init__(self):
        super().__init__()
        self.verdict: ChainVerdict | None = None
        self.message = "Enter an address and press Inspect to see which certificates it presents."
        self.busy = False
        self.setMinimumHeight(260)

    def sizeHint(self):
        """Tall enough for a four-link chain."""
        n = len(self.verdict.nodes) if self.verdict else 3
        return QSize(380, 92 + n * 76)

    def set_verdict(self, v: ChainVerdict | None, message: str = ""):
        """Show a verdict, or `message` when there is none."""
        self.verdict, self.busy = v, False
        if message:
            self.message = message
        self.updateGeometry()
        self.update()

    def paintEvent(self, _):
        """Draw the headline, advice and chain."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        v = self.verdict
        if self.busy or not v:
            p.setPen(QColor("#7d869c"))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(QRectF(10, 10, w - 20, 60), Qt.AlignLeft | Qt.TextWordWrap,
                       "Connecting from inside the distro…" if self.busy else self.message)
            return
        p.setFont(QFont("Segoe UI", 12, QFont.DemiBold))
        p.setPen(QColor(GOOD if v.trusted else RED))
        p.drawText(QRectF(10, 4, w - 20, 24), Qt.AlignVCenter | Qt.AlignLeft, v.headline)
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor("#aeb7cc"))
        p.drawText(QRectF(10, 30, w - 20, 44), Qt.AlignLeft | Qt.TextWordWrap, v.advice)

        y = 84
        card_h, gap = 56, 20
        for i, node in enumerate(v.nodes):
            box = QRectF(10, y, w - 20, card_h)
            bad = node.problem
            edge = QColor(RED if bad else ("#4b5368" if node.role != "root" else (GOOD if node.in_distro else GREY)))
            if bad:
                edge.setAlpha(210)
                glow = QColor(RED)
                glow.setAlpha(40)
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawRoundedRect(box.adjusted(-4, -4, 4, 4), 14, 14)
            p.setPen(QPen(edge, 1.6 if bad else 1.2, Qt.DashLine if bad and node.role == "root" else Qt.SolidLine))
            p.setBrush(QColor(255, 255, 255, 14))
            p.drawRoundedRect(box, 10, 10)
            p.setFont(QFont("Segoe UI", 7, QFont.Bold))
            p.setPen(QColor("#7d869c"))
            p.drawText(box.adjusted(12, 6, -12, 0), Qt.AlignTop | Qt.AlignLeft, node.role.upper())
            p.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
            p.setPen(QColor("white"))
            title = p.fontMetrics().elidedText(common_name(node.subject) or "(unknown)", Qt.ElideRight,
                                               int(box.width() - (150 if node.role == "root" else 24)))
            p.drawText(box.adjusted(12, 18, -12, 0), Qt.AlignTop | Qt.AlignLeft, title)
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor("#8b93a8"))
            sub = f"expires {node.not_after}" if node.not_after else ("not sent by the server" if node.role == "root"
                                                                       else "")
            p.drawText(box.adjusted(12, 37, -12, 0), Qt.AlignTop | Qt.AlignLeft, sub)
            if node.role == "root":
                for k, (label, on) in enumerate((("WINDOWS", node.in_windows), ("DISTRO", node.in_distro))):
                    chip = QRectF(box.right() - 134 + k * 68, box.top() + 16, 62, 22)
                    c = QColor(GOOD if on else RED)
                    p.setPen(QPen(c, 1))
                    p.setBrush(QColor(c.red(), c.green(), c.blue(), 30))
                    p.drawRoundedRect(chip, 11, 11)
                    p.setFont(QFont("Segoe UI", 7, QFont.Bold))
                    p.setPen(c)
                    p.drawText(chip, Qt.AlignCenter, f"{label} {'✓' if on else '✗'}")
            if i < len(v.nodes) - 1:  # connector to the issuer below
                nxt_bad = v.nodes[i + 1].problem
                cx = box.left() + 30
                line = QColor(RED if nxt_bad else "#4b5368")
                p.setPen(QPen(line, 2, Qt.DashLine if nxt_bad else Qt.SolidLine))
                p.drawLine(QPointF(cx, box.bottom() + 2), QPointF(cx, box.bottom() + gap - 2))
                p.setFont(QFont("Segoe UI", 7))
                p.setPen(QColor("#6a7390"))
                p.drawText(QRectF(cx + 10, box.bottom() + 2, 200, gap - 4), Qt.AlignVCenter | Qt.AlignLeft,
                           "issued by")
            y += card_h + gap


class TrustView(QFrame):
    """Tools that ignore the system store, with fixes, and the chain viewer, for the selected distro."""

    tools_requested = Signal(str)
    fix_requested = Signal(str, object)     # distro, set of tools
    undo_requested = Signal(str)
    chain_requested = Signal(str, str)      # distro, url
    sync_requested = Signal()

    def __init__(self, default_url: str = "https://example.com"):
        super().__init__()
        self.setObjectName("card")
        self.name: str | None = None
        self.running = False
        self.tools: dict[str, list[ToolTrust]] = {}
        self.chains: dict[str, ChainVerdict] = {}
        self.pending: set[str] = set()   # tool checks in flight

        def header(text):
            lbl = QLabel(text)
            lbl.setStyleSheet("color:#7d869c; font-size:11px; font-weight:700;")
            return lbl

        self.tools_note = QLabel()
        self.tools_note.setObjectName("sub")
        self.tools_note.setWordWrap(True)
        self.check_btn = QPushButton("Check")
        self.check_btn.setObjectName("ghost")
        self.check_btn.setStyleSheet("padding:4px 14px;")
        head = QHBoxLayout()
        head.addWidget(header("TOOLS"))
        head.addStretch()
        head.addWidget(self.check_btn)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        self.fix_all = QPushButton("Fix all")
        self.undo = QPushButton("Undo fixes")
        self.undo.setObjectName("ghost")
        actions = QHBoxLayout()
        actions.addWidget(self.fix_all)
        actions.addWidget(self.undo)
        actions.addStretch()

        self.url = QLineEdit(default_url)
        self.url.setStyleSheet(INPUT_STYLE)
        self.inspect = QPushButton("Inspect")
        url_row = QHBoxLayout()
        url_row.addWidget(self.url, 1)
        url_row.addWidget(self.inspect)
        self.canvas = ChainCanvas()
        self.sync_btn = QPushButton("Sync certificates now")
        self.sync_btn.hide()

        body = QWidget()
        body.setStyleSheet("background:transparent;")
        lay = QVBoxLayout(body)
        lay.addLayout(head)
        lay.addLayout(self.rows)
        lay.addWidget(self.tools_note)
        lay.addLayout(actions)
        lay.addSpacing(10)
        lay.addWidget(header("CERTIFICATE CHAIN"))
        lay.addLayout(url_row)
        lay.addWidget(self.canvas)
        sync_row = QHBoxLayout()
        sync_row.addWidget(self.sync_btn)
        sync_row.addStretch()
        lay.addLayout(sync_row)
        lay.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(SCROLL_STYLE)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(scroll)

        self.check_btn.clicked.connect(self.request_tools)
        self.fix_all.clicked.connect(lambda: self._fix({t.tool for t in self.tools.get(self.name, [])
                                                        if t.fixable and t.status == "own"}))
        self.undo.clicked.connect(self._undo)
        self.inspect.clicked.connect(self.request_chain)
        self.url.returnPressed.connect(self.request_chain)
        self.sync_btn.clicked.connect(self._sync)
        self._render()

    # -- state
    def set_distro(self, name: str, running: bool):
        """Show cached results for `name`; a newly selected running distro is not checked until asked."""
        self.name, self.running = name, running
        self._render()

    def ensure_checked(self):
        """Check the tools of the selected distro the first time the tab is shown for it."""
        if self.name and self.running and self.name not in self.tools and self.name not in self.pending:
            self.request_tools()

    def request_tools(self):
        """Ask for a tool check of the selected distro."""
        if self.name and self.running:
            self.pending.add(self.name)
            self._busy_tools("Checking tools…")
            self.tools_requested.emit(self.name)

    def request_chain(self):
        """Ask for a handshake with the address in the box."""
        if self.name and self.running and self.url.text().strip():
            self.canvas.busy = True
            self.sync_btn.hide()
            self.inspect.setEnabled(False)
            self.canvas.update()
            self.chain_requested.emit(self.name, self.url.text().strip())

    def _sync(self):
        if self.name:
            self.chains.pop(self.name, None)
        self.sync_btn.hide()
        self.canvas.set_verdict(None, "Syncing certificates. Press Inspect again when the sync has finished.")
        self.sync_requested.emit()

    def _fix(self, tools: set[str]):
        if self.name and tools:
            self._busy_tools(f"Fixing {', '.join(sorted(TOOL_LABEL[t] for t in tools))}…")
            self.fix_requested.emit(self.name, tools)

    def _undo(self):
        if self.name:
            self._busy_tools("Removing fixes…")
            self.undo_requested.emit(self.name)

    def _busy_tools(self, text: str):
        self.tools_note.setText(text)
        for b in (self.check_btn, self.fix_all, self.undo):
            b.setEnabled(False)

    # -- results
    def on_tools(self, name: str, result, error: str):
        """Store a tool check; show it if it is for the selected distro."""
        self.pending.discard(name)
        if result is not None:
            self.tools[name] = result
        if name == self.name:
            self._render(error)

    def on_chain(self, name: str, verdict, error: str):
        """Store a chain verdict; show it if it is for the selected distro."""
        if verdict is not None:
            self.chains[name] = verdict
        if name == self.name:
            self.inspect.setEnabled(True)
            if error:
                self.chains.pop(name, None)
                self.canvas.set_verdict(None, f"Could not inspect: {error}")
                self.sync_btn.hide()
            else:
                self._render_chain()

    def _render(self, error: str = ""):
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        for b in (self.check_btn, self.fix_all, self.undo, self.inspect):
            b.setEnabled(bool(self.name and self.running))
        tools = self.tools.get(self.name or "", [])
        for t in tools:
            row = ToolRow(t)
            row.fix.connect(lambda tool: self._fix({tool}))
            self.rows.addWidget(row)
        broken = [t for t in tools if t.status == "own"]
        fixable = [t for t in broken if t.fixable]
        self.fix_all.setVisible(len(fixable) > 1)
        self.undo.setVisible(any(t.by_us for t in tools))
        if error:
            self.tools_note.setText(error)
            self.tools_note.setStyleSheet(f"color:{RED}; font-size:11px;")
        elif not self.name:
            self.tools_note.setText("Select a distro.")
        elif not self.running:
            self.tools_note.setText("This distro is asleep. Start it to check its tools.")
        elif not tools:
            self.tools_note.setText("Press Check to see which tools use the synced certificates.")
        elif broken:
            self.tools_note.setText(f"{len(broken)} tool{'s use' if len(broken) != 1 else ' uses'} its own "
                                    "certificate list and will not trust company certificates even after a sync. "
                                    "Fixes apply to new terminals; restart IDEs and services.")
        else:
            self.tools_note.setText("Every installed tool uses the synced certificates.")
        if not error:
            self.tools_note.setStyleSheet(f"color:{AMBER if broken else '#7d869c'}; font-size:11px;")
        self._render_chain()

    def _render_chain(self):
        v = self.chains.get(self.name or "")
        self.canvas.set_verdict(v, "" if v else ("This distro is asleep." if self.name and not self.running else
                                                 "Enter an address and press Inspect to see which certificates "
                                                 "it presents, and which one is missing."))
        self.sync_btn.setVisible(bool(v and v.can_sync))
