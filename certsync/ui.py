"""Main window (Sync tab, header, tab bar) and the tray icon that owns the engines."""
from __future__ import annotations

import math
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import backend
from . import settings as settings_mod
from .about_ui import AboutDialog
from .demo import DemoFleet
from .engine import (
    DEFAULT_TRUST_URL,
    POLL_SECONDS,
    HealthEngine,
    Snapshot,
    SyncEngine,
    load_known,
    new_certificates,
    overall_state,
    save_known,
)
from .health import is_broken
from .health_ui import HealthPage
from .logs_ui import LogsPage
from .raccoon import paint_raccoon, raccoon_icon, raccoon_pixmap
from .settings import Settings
from .theme import COLORS, LABELS, SCROLL_STYLE, STYLE, mix, rgba


class Radar(QWidget):
    """Animated radar: each distro is a blip, colour = status.

    Up to 8 distros sit on one ring and 9-16 on two interleaved rings, all labelled. Beyond that they spread
    over the disc in a sunflower
    pattern, healthy ones shrink to small dots, and problems get labels, rings and extra size.
    """

    def __init__(self):
        super().__init__()
        self.setMinimumSize(340, 340)
        self.setMouseTracking(True)
        self.statuses: list[backend.DistroStatus] = []
        self.angle = 0.0
        self.pings: dict[str, float] = {}
        self.hover: str | None = None
        self._pts: list[tuple[QPointF, backend.DistroStatus]] = []
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(16)

    def set_statuses(self, st):
        """Show these distros, sorted by name so blips keep their place."""
        self.statuses = sorted(st, key=lambda s: s.name.lower())

    def _tick(self):
        self.angle = (self.angle + 0.45) % 360  # about one turn every 13 seconds
        self.update()

    def mouseMoveEvent(self, e):
        """Remember the blip under the pointer, for its label."""
        best, dist = None, 14.0
        for pt, st in self._pts:
            d = math.hypot(pt.x() - e.position().x(), pt.y() - e.position().y())
            if d < dist:
                best, dist = st.name, d
        self.hover = best

    def leaveEvent(self, _):
        """Clear the hover label."""
        self.hover = None

    @staticmethod
    def _layout(i: int, n: int, r: float) -> tuple[float, float]:
        if n <= 16:
            a = math.radians(-90 + 360 * i / max(n, 1))
            d = 0.74 if n <= 8 else (0.58, 0.88)[i % 2]  # interleave two rings so labels do not collide
            return math.cos(a) * r * d, math.sin(a) * r * d
        a = i * 2.399963  # golden angle
        d = r * (0.36 + 0.58 * math.sqrt((i + 0.5) / n))
        return math.cos(a) * d, math.sin(a) * d

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = min(self.width() - 110, self.height()) / 2 - 8
        c = QPointF(self.width() / 2, self.height() / 2)
        p.translate(c)
        bg = QRadialGradient(QPointF(0, 0), r)
        bg.setColorAt(0, QColor(20, 40, 36, 220))
        bg.setColorAt(1, QColor(8, 12, 18, 240))
        p.setBrush(bg)
        p.setPen(QPen(QColor(46, 229, 157, 90), 1.5))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(46, 229, 157, 40), 1))
        for k in (0.33, 0.66):
            p.drawEllipse(QPointF(0, 0), r * k, r * k)
        p.drawLine(QPointF(-r, 0), QPointF(r, 0))
        p.drawLine(QPointF(0, -r), QPointF(0, r))

        # sweep
        g = QConicalGradient(QPointF(0, 0), self.angle)
        g.setColorAt(0, QColor(46, 229, 157, 0))
        g.setColorAt(0.0001, QColor(46, 229, 157, 0))
        g.setColorAt(0.93, QColor(46, 229, 157, 0))
        g.setColorAt(1, QColor(46, 229, 157, 140))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), r, r)

        # raccoon in the centre
        s = r * 0.42
        p.save()
        p.translate(-s / 2, -s / 2)
        paint_raccoon(p, s)
        p.restore()

        n = len(self.statuses)
        crowded = n > 16
        base = 5.0 if not crowded else max(2.6, 5.0 - n / 25)
        now = time.time()
        self._pts = []
        labels = []
        for i, st in enumerate(self.statuses):
            x, y = self._layout(i, n, r)
            pt = QPointF(x, y)
            self._pts.append((pt + c, st))
            col = QColor(COLORS[st.state])
            bad = st.state in ("outofsync", "error")
            size = base + (1.8 if bad and crowded else 0)

            # blip brightens when the sweep passes over it
            sweep_dir = (-math.degrees(math.atan2(y, x))) % 360
            if (self.angle - sweep_dir) % 360 < 4:
                self.pings[st.name] = now
            glow = max(0.0, 1 - (now - self.pings.get(st.name, 0)) / 1.6)

            if st.state == "outofsync":  # expanding warning rings, staggered so a crowd ripples
                ph = 0.35  # a still warning ring
                ring = QColor(col)
                ring.setAlpha(int(200 * (1 - ph)))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(ring, 2))
                p.drawEllipse(pt, size + 3 + 24 * ph, size + 3 + 24 * ph)
            halo = QColor(col)
            halo.setAlpha(int((25 if crowded and not bad else 40) + 160 * glow))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            hr = size + 2 + 10 * glow
            p.drawEllipse(pt, hr, hr)
            p.setBrush(col)
            p.drawEllipse(pt, size, size)

            if st.name == self.hover or (not crowded) or (bad and n <= 24):
                labels.append((pt, st, st.name == self.hover))

        p.setFont(QFont("Segoe UI", 8))
        for pt, st, hov in labels:
            if hov:
                continue
            p.setPen(QColor(215, 220, 234, 200))
            p.drawText(QRectF(pt.x() - 80, pt.y() + 9, 160, 16), Qt.AlignCenter,
                       p.fontMetrics().elidedText(st.name, Qt.ElideRight, 156))
        for pt, st, hov in labels:  # hovered label drawn last, on a pill
            if not hov:
                continue
            detail = (f"{st.missing} missing, {st.extra} stale" if st.state == "outofsync"
                      else st.error[:30] if st.state == "error" else LABELS[st.state])
            text = f"{st.name}  ·  {detail}"
            w = p.fontMetrics().horizontalAdvance(text) + 16
            box = QRectF(min(max(pt.x() - w / 2, -r), r - w), pt.y() - 30, w, 20)
            p.setPen(QPen(QColor(COLORS[st.state]), 1))
            p.setBrush(QColor(8, 12, 18, 235))
            p.drawRoundedRect(box, 9, 9)
            p.setPen(QColor("white"))
            p.drawText(box, Qt.AlignCenter, text)


class Donut(QWidget):
    """Animated sync-percentage gauge."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(100, 100)
        self.target = self.value = 0.0
        self.color = QColor(COLORS["stopped"])
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(16)

    def set_value(self, v: float, color: str):
        """Animate towards `v` (0..1) in `color`."""
        self.target, self.color = v, QColor(color)

    def _tick(self):
        self.value += (self.target - self.value) * 0.08
        self.update()

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 24
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        p.setPen(QPen(QColor(255, 255, 255, 25), 12))
        p.drawArc(rect, 0, 360 * 16)
        glow = QColor(self.color)
        glow.setAlpha(60)
        p.setPen(QPen(glow, 20, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, 90 * 16, int(-360 * 16 * self.value))
        p.setPen(QPen(self.color, 12, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, 90 * 16, int(-360 * 16 * self.value))
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", 22, QFont.DemiBold))
        p.drawText(rect, Qt.AlignCenter, f"{round(self.value * 100)}%")


class Sparkline(QWidget):
    """Rolling plot of per-distro check latency."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(48)
        self.data: deque[float] = deque(maxlen=60)

    def push(self, v: float):
        """Add one reading in milliseconds."""
        self.data.append(v)
        self.update()

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(QColor("#7d869c"))
        p.setFont(QFont("Segoe UI", 8))
        last = f"{self.data[-1]:.0f} ms" if self.data else "no data"
        p.drawText(QRectF(0, 0, w, 14), Qt.AlignLeft, f"slowest WSL probe  {last}")
        if len(self.data) < 2:
            return
        hi = max(max(self.data), 1)
        pts = [QPointF(i * w / (self.data.maxlen - 1), h - 4 - (v / hi) * (h - 24))
               for i, v in enumerate(self.data)]
        offset = w - pts[-1].x()
        path = QPainterPath(QPointF(pts[0].x() + offset, pts[0].y()))
        for pt in pts[1:]:
            path.lineTo(pt.x() + offset, pt.y())
        fill = QPainterPath(path)
        fill.lineTo(w, h)
        fill.lineTo(pts[0].x() + offset, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(233, 84, 32, 45))
        p.drawPath(fill)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#ff7a45"), 2))
        p.drawPath(path)


class Toggle(QWidget):
    """Animated pill switch with a neon glow when on."""
    toggled = Signal(bool)

    def __init__(self, text: str):
        super().__init__()
        self.text, self._on, self._pos = text, False, 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(16)

    def isChecked(self) -> bool:
        """Whether the switch is on (named like QCheckBox's method)."""
        return self._on

    def set_checked(self, on: bool):
        """Set the state without animating or emitting `toggled`."""
        self._on = on
        self._pos = 1.0 if on else 0.0

    def sizeHint(self):
        """Preferred size."""
        return QSize(270, 34)

    def mousePressEvent(self, _):
        """Flip the switch and emit `toggled`."""
        self._on = not self._on
        self.toggled.emit(self._on)

    def _tick(self):
        self._pos += ((1.0 if self._on else 0.0) - self._pos) * 0.25
        self.update()

    def paintEvent(self, _):
        """Draw the widget."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = QRectF(2, 5, 52, 24)
        col = mix("#3a3f50", COLORS["synced"], self._pos)
        if self._pos > 0.05:  # glow
            g = QColor(col)
            g.setAlpha(int(100 * self._pos))
            p.setPen(QPen(g, 8))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(track, 12, 12)
        p.setPen(QPen(QColor(255, 255, 255, 50), 1))
        p.setBrush(col)
        p.drawRoundedRect(track, 12, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(track.left() + 13 + 28 * self._pos, track.center().y()), 9, 9)
        p.setPen(QColor("white") if self._on else QColor("#9aa3b8"))
        p.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        p.drawText(QRectF(64, 0, self.width() - 64, self.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   f"{self.text}  {'ON' if self._on else 'OFF'}")


class Pulsing(QFrame):
    """Card with a glowing border in `color` while `active`."""

    def __init__(self, color: str, active: bool = True):
        super().__init__()
        self.setObjectName("card")
        self._color = QColor(color)
        self._active = active

    def paintEvent(self, e):
        """Draw the card, plus the glowing border while active."""
        super().paintEvent(e)
        if not self._active:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(self._color)
        c.setAlpha(180)
        p.setPen(QPen(c, 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)


class Banner(Pulsing):
    """Alert shown when new certificates have been installed on Windows."""

    def __init__(self, on_sync, on_dismiss):
        super().__init__("#ff3b5c")
        lay = QHBoxLayout(self)
        self.bubble = QLabel("0")
        self.bubble.setFixedSize(34, 34)
        self.bubble.setAlignment(Qt.AlignCenter)
        self.bubble.setStyleSheet("background:#ff3b5c; color:white; border-radius:17px; font-weight:700;"
                                  "font-size:15px;")
        self.text = QLabel()
        self.text.setTextFormat(Qt.RichText)
        sync = QPushButton("Sync now")
        dismiss = QPushButton("Dismiss")
        dismiss.setObjectName("ghost")
        sync.clicked.connect(on_sync)
        dismiss.clicked.connect(on_dismiss)
        lay.addWidget(self.bubble)
        lay.addWidget(self.text, 1)
        lay.addWidget(dismiss)
        lay.addWidget(sync)
        self.hide()

    def show_certs(self, certs):
        """Show the banner for these newly detected certificates."""
        self.bubble.setText(str(len(certs)))
        names = ", ".join(c.subject.split(",")[0].replace("CN=", "")[:32] for c in certs[:3])
        more = f" and {len(certs) - 3} more" if len(certs) > 3 else ""
        self.text.setText(f"<b>New certificates installed on Windows</b><br>"
                          f"<span style='color:#7d869c'>{names}{more}. WSL instances may stop trusting "
                          f"connections until synced.</span>")
        self.show()


class DistroRow(Pulsing):
    """One distro in the Sync tab list, with its status and a Sync button."""

    def __init__(self, st: backend.DistroStatus, on_sync):
        super().__init__(COLORS["outofsync"], active=st.state == "outofsync")
        lay = QHBoxLayout(self)
        dot = QLabel("●")
        dot.setStyleSheet(f"color:{COLORS[st.state]}; font-size:16px;")
        name = QLabel(st.name)
        name.setStyleSheet("font-weight:600; font-size:14px;")
        if st.state == "synced":
            detail = f"{len(st.installed)} certificates installed"
        elif st.state == "outofsync":
            detail = f"{st.missing} missing, {st.extra} stale"
        elif st.state == "error":
            detail = st.error[:60]
        else:
            detail = "not running, click Sync to wake and check"
        info = QVBoxLayout()
        info.addWidget(name)
        sub = QLabel(f"{LABELS[st.state]}  ·  {detail}")
        sub.setObjectName("sub")
        info.addWidget(sub)
        btn = QPushButton("Sync")
        btn.setObjectName("ghost")
        btn.clicked.connect(lambda: on_sync(st.name))
        lay.addWidget(dot)
        lay.addLayout(info, 1)
        if st.state == "outofsync":
            pill = QLabel("OUT OF SYNC")
            pill.setStyleSheet("background:#ffb347; color:#1a1200; border-radius:9px; padding:3px 10px;"
                               "font-weight:700; font-size:11px;")
            lay.addWidget(pill)
        lay.addWidget(btn)


class Dashboard(QWidget):
    """The main window: header, new-certificate banner, and the Sync, Health and Logs tabs."""

    def __init__(self, engine: SyncEngine, trust_url: str = DEFAULT_TRUST_URL):
        super().__init__()
        self.engine = engine
        self.setObjectName("root")
        self.setWindowTitle("WSL CertSync")
        self.setWindowIcon(raccoon_icon())
        self.resize(1180, 760)
        self.setStyleSheet(STYLE)

        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(raccoon_pixmap(48))
        titles = QVBoxLayout()
        t = QLabel("WSL CertSync")
        t.setObjectName("title")
        tag = QLabel("KEEP EVERY WSL DISTRO TRUSTING WHAT WINDOWS TRUSTS")
        tag.setObjectName("tag")
        self.sub = QLabel("Scanning…")
        self.sub.setObjectName("sub")
        titles.addWidget(t)
        titles.addWidget(tag)
        titles.addWidget(self.sub)
        self.chip = QLabel("SCANNING")
        self.chip.setAlignment(Qt.AlignCenter)
        self.set_chip("stopped", "SCANNING")
        self.auto = Toggle("Auto-sync new certs")
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setObjectName("ghost")
        self.btn_sync = QPushButton("Sync all")
        glow = QGraphicsDropShadowEffect(self.btn_sync)
        glow.setBlurRadius(30)
        glow.setOffset(0, 0)
        glow.setColor(QColor(233, 84, 32, 190))
        self.btn_sync.setGraphicsEffect(glow)
        head.addWidget(logo)
        head.addLayout(titles, 1)
        head.addWidget(self.chip)
        head.addSpacing(12)
        head.addWidget(self.auto)
        head.addWidget(self.btn_refresh)
        head.addWidget(self.btn_sync)

        self.radar, self.donut, self.spark = Radar(), Donut(), Sparkline()
        left = QFrame()
        left.setObjectName("card")
        ll = QVBoxLayout(left)
        ll.addWidget(self.radar, 10)
        stats = QHBoxLayout()
        stats.addWidget(self.donut)
        self.donut.setMaximumHeight(110)
        self.stats = QLabel()
        self.stats.setTextFormat(Qt.RichText)
        stats.addWidget(self.stats, 1)
        ll.addLayout(stats)
        ll.addWidget(self.spark)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter distros…")
        self.filter.setStyleSheet("background:rgba(255,255,255,0.06); color:white; border:1px solid "
                                  "rgba(255,255,255,0.12); border-radius:8px; padding:6px 10px;")
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.RichText)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet("QProgressBar{background:rgba(255,255,255,0.08);border:none;border-radius:3px;}"
                                    "QProgressBar::chunk{background:#e95420;border-radius:3px;}")
        self.progress.hide()
        self.rows = QVBoxLayout()
        self.rows.setAlignment(Qt.AlignTop)
        host = QWidget()
        host.setLayout(self.rows)
        host.setStyleSheet("background:transparent;")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet(SCROLL_STYLE)
        self.scroll.setWidget(host)
        self.last_snap: Snapshot | None = None
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumHeight(150)
        right = QVBoxLayout()
        right.addWidget(self.summary)
        right.addWidget(self.filter)
        right.addWidget(self.progress)
        right.addWidget(self.scroll, 1)
        right.addWidget(self.logbox)

        body = QHBoxLayout()
        body.addWidget(left, 5)
        body.addLayout(right, 4)
        main = QVBoxLayout(self)
        main.addLayout(head)
        self.banner = Banner(lambda: engine.refresh(sync=True), self.dismiss_new)
        self.on_dismiss = lambda: None
        main.addWidget(self.banner)
        self.health = HealthPage(trust_url)
        self.logs = LogsPage()
        self.logs.action.connect(self.on_log_action)
        # broken = a real fault (failed TLS check, probe error, out of sync), not a passing CPU or memory spike
        self.logs.broken_fn = lambda: {n for n, t in self.health.tiles.items() if is_broken(t.state, t.sample, t.level)}
        page_sync = QWidget()
        body.setContentsMargins(0, 0, 0, 0)
        page_sync.setLayout(body)
        self.stack = QStackedWidget()
        self.stack.addWidget(page_sync)
        self.stack.addWidget(self.health)
        self.stack.addWidget(self.logs)
        nav = QHBoxLayout()
        self.tabs = []
        for i, label in enumerate(("SYNC", "HEALTH", "LOGS")):
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.show_tab(i))
            self.tabs.append(b)
            nav.addWidget(b)
        nav.addStretch()
        about = QPushButton("About")
        about.setObjectName("ghost")
        about.setCursor(Qt.PointingHandCursor)
        about.setStyleSheet("padding:5px 16px;")
        about.clicked.connect(self.show_about)
        nav.addWidget(about)
        self.tabs[0].setChecked(True)
        main.addLayout(nav)
        main.addWidget(self.stack, 1)

        self.btn_refresh.clicked.connect(lambda: engine.refresh())
        self.btn_sync.clicked.connect(lambda: engine.refresh(sync=True))
        engine.busy.connect(lambda b: self.btn_sync.setEnabled(not b))
        engine.log.connect(self.add_log)
        engine.progress.connect(self.on_progress)
        self.filter.textChanged.connect(lambda _: self.render_rows())

    def on_log_action(self, action: str, distro: str):
        """Fix buttons on the log doctor's findings."""
        if action == "sync":
            self.logs.mark_sync(distro)
            self.show_tab(0)
            self.engine.refresh(sync=True)
        elif action in ("disk", "memory"):
            self.show_tab(1)
            if distro in self.health.tiles:
                self.health.select(distro)
                self.health.inspector.show_tab(2 if action == "disk" else 1)

    def show_about(self):
        """Open the About panel over the dashboard."""
        AboutDialog(self).exec()

    def show_tab(self, i: int):
        """Show the Sync (0), Health (1) or Logs (2) tab."""
        self.stack.setCurrentIndex(i)
        for k, b in enumerate(self.tabs):
            b.setChecked(k == i)

    def set_chip(self, state: str, text: str):
        """Set the status chip in the header."""
        c = COLORS[state]
        self.chip.setText(f"●  {text}")
        self.chip.setStyleSheet(f"color:{c}; background:{rgba(c, 0.14)}; border:1px solid {c}; border-radius:10px;"
                                "padding:2px 10px; font-weight:600; font-family:'Segoe UI'; font-size:11px;")

    def paintEvent(self, _):
        """Animated backdrop: gradient, two slowly drifting colour glows and a faint grid."""
        p = QPainter(self)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, w, h)
        g.setColorAt(0, QColor("#070a11"))
        g.setColorAt(1, QColor("#131929"))
        p.fillRect(self.rect(), g)
        for cx, cy, color in ((0.15, 0.2, "#e95420"), (0.88, 0.85, "#2ee59d")):
            x, y = w * cx, h * cy
            rg = QRadialGradient(QPointF(x, y), max(w, h) * 0.5)
            c = QColor(color)
            c.setAlpha(52)
            rg.setColorAt(0, c)
            c.setAlpha(0)
            rg.setColorAt(1, c)
            p.fillRect(self.rect(), rg)
        p.setPen(QPen(QColor(255, 255, 255, 9), 1))
        for x in range(0, w, 44):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, 44):
            p.drawLine(0, y, w, y)

    def dismiss_new(self):
        """Hide the new-certificate banner and clear the pending count."""
        self.banner.hide()
        self.on_dismiss()

    def on_progress(self, done: int, total: int):
        """Update the sync progress bar; it hides when the sync is done."""
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.progress.setVisible(done < total)

    def render_rows(self):
        """Rebuild the distro list: problems first, filtered by the search box."""
        snap = self.last_snap
        if not snap:
            return
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        order = {"outofsync": 0, "error": 1, "stopped": 2, "synced": 3}
        q = self.filter.text().strip().lower()
        shown = sorted((s for s in snap.statuses if q in s.name.lower()),
                       key=lambda s: (order[s.state], s.name.lower()))
        for st in shown:
            self.rows.addWidget(DistroRow(st, lambda n: self.engine.refresh(sync=True)))
        counts = {k: sum(s.state == k for s in snap.statuses) for k in order}
        self.summary.setText(
            f"<span style='color:{COLORS['outofsync']}'><b>{counts['outofsync']}</b> out of sync</span>"
            f" &nbsp; <span style='color:{COLORS['error']}'><b>{counts['error']}</b> errors</span>"
            f" &nbsp; <span style='color:{COLORS['synced']}'><b>{counts['synced']}</b> in sync</span>"
            f" &nbsp; <span style='color:{COLORS['stopped']}'><b>{counts['stopped']}</b> stopped</span>")

    def add_log(self, msg: str):
        """Append a timestamped line to the event log."""
        self.logbox.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def show_snapshot(self, snap: Snapshot, overall: str):
        """Show the result of a sync check on every tab."""
        if snap.error:
            self.sub.setText(f"Error: {snap.error[:100]}")
            return
        self.radar.set_statuses(snap.statuses)
        self.last_snap = snap
        self.health.set_statuses(snap.statuses)
        self.logs.set_statuses(snap.statuses)
        self.render_rows()
        bad = sum(s.state == "outofsync" for s in snap.statuses)
        self.set_chip(overall, {"synced": "ALL IN SYNC", "outofsync": f"{bad} OUT OF SYNC",
                                "error": "ATTENTION NEEDED", "stopped": "NOTHING TO CHECK"}[overall])
        checked = [s for s in snap.statuses if s.installed is not None]
        ok = sum(s.state == "synced" for s in checked)
        self.donut.set_value(ok / len(checked) if checked else 0, COLORS[overall])
        if checked:  # one point per scan: the slowest distro probe
            self.spark.push(max(s.check_ms for s in checked))
        self.sub.setText(f"{len(snap.certs)} Windows root certificates  ·  updated {time.strftime('%H:%M:%S')}")
        self.stats.setText(
            f"<span style='font-size:15px'><b>{ok}/{len(checked)}</b> distros in sync</span><br>"
            f"<span style='color:#7d869c'>{len(snap.statuses) - len(checked)} stopped, not checked</span>")

    def closeEvent(self, e):  # keep running in the tray
        """Hide instead of closing, so the app keeps running in the tray."""
        e.ignore()
        self.hide()


class Tray:
    """The tray icon. It owns the engines and the window and decides when to alert."""

    def __init__(self, app: QApplication, demo: DemoFleet | None = None, trust_url: str | None = None,
                 cntlm_port: int = 3128, settings: Settings | None = None):
        self.demo = demo
        self.settings = settings or Settings.load()
        if trust_url:                       # --trust-url wins over the saved address for this run
            self.settings.trust_url = trust_url
        url = self.settings.trust_url or DEFAULT_TRUST_URL
        self.engine = SyncEngine(demo)
        self.hengine = HealthEngine(demo, url, cntlm_port)
        self._seeded = demo is None
        self.win = Dashboard(self.engine, url)
        self.win.logs.demo = demo
        self.win.auto.set_checked(self.settings.auto_sync)
        self.win.auto.toggled.connect(lambda on: self._save(auto_sync=on))
        self.known: set[str] | None = load_known()
        self.pending: list[backend.WinCert] = []
        self.overall = "stopped"
        self.win.on_dismiss = self.clear_pending
        self.hengine.frame.connect(self.win.health.on_frame)
        self.hengine.disk.connect(self.win.health.on_disk)
        self.win.health.scan_requested.connect(self.hengine.scan_disk)
        trust = self.win.health.inspector.trust
        trust.tools_requested.connect(self.hengine.check_tools)
        trust.fix_requested.connect(self.hengine.fix_tools)
        trust.undo_requested.connect(self.hengine.undo_tools)
        trust.chain_requested.connect(self._inspect_chain)
        trust.sync_requested.connect(lambda: self.engine.refresh(sync=True))
        self.hengine.tools.connect(trust.on_tools)
        self.hengine.chain.connect(trust.on_chain)
        self.tray = QSystemTrayIcon(raccoon_icon(), app)
        menu = QMenu()
        for text, fn in (("Open dashboard", self.show_window),
                         ("Sync all now", lambda: self.engine.refresh(sync=True)),
                         ("Refresh", lambda: self.engine.refresh())):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        menu.addSeparator()
        self.autostart = QAction("Start with Windows", menu)
        self.autostart.setCheckable(True)
        self.autostart.setChecked(self._autostart_state())
        self.autostart.toggled.connect(self.set_autostart)
        menu.addAction(self.autostart)
        menu.addSeparator()
        about_action = QAction("About WSL CertSync", menu)
        about_action.triggered.connect(lambda: (self.show_window(), self.win.show_about()))
        menu.addAction(about_action)
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(app.quit)
        menu.addAction(quit_action)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self.show_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.engine.refreshed.connect(self.on_refreshed)
        self.timer = QTimer()
        self.timer.timeout.connect(lambda: self.engine.refresh())
        self.timer.start(POLL_SECONDS * 1000)
        self.engine.refresh()

    def _save(self, **changes) -> None:
        """Apply setting changes and write them to disk (except in demo mode, which must leave no trace)."""
        for key, value in changes.items():
            setattr(self.settings, key, value)
        if self.demo is None:
            try:
                self.settings.save()
            except OSError as e:
                self.win.add_log(f"could not save settings: {e}")

    def _inspect_chain(self, name: str, url: str) -> None:
        """Run the chain viewer and remember the address for next time."""
        if url != self.settings.trust_url:
            self._save(trust_url=url)
        self.hengine.inspect_chain(name, url, self.engine.certs)

    @staticmethod
    def _autostart_state() -> bool:
        try:
            return settings_mod.autostart_enabled()
        except OSError:
            return False

    def set_autostart(self, on: bool) -> None:
        """Add or remove the Start with Windows entry; in demo mode only the menu tick changes."""
        if self.demo is not None:
            return
        try:
            settings_mod.set_autostart(on)
            self.win.add_log(f"start with Windows {'on' if on else 'off'}")
        except OSError as e:
            self.win.add_log(f"could not change start with Windows: {e}")
            self.autostart.blockSignals(True)
            self.autostart.setChecked(not on)
            self.autostart.blockSignals(False)

    def show_window(self):
        """Bring the dashboard to the front."""
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def on_refreshed(self, snap: Snapshot):
        """Handle a sync check: update the icon and window, and alert on new certificates.

        New certificates show the banner and a notification, and trigger a sync when auto-sync is on. The
        alert clears once every checked distro is in sync."""
        if snap.error:
            self.win.show_snapshot(snap, "error")
            self.tray.setToolTip(f"WSL CertSync: {snap.error[:100]}")
            return
        self.overall = overall_state(snap.statuses)
        self.tray.setToolTip(f"WSL CertSync: {LABELS[self.overall]}")
        self.win.show_snapshot(snap, self.overall)
        self.hengine.set_targets([s.name for s in snap.statuses if s.running])

        current = {c.thumbprint for c in snap.certs}
        if not self._seeded:  # demo: pretend three certificates just arrived
            self.known = DemoFleet.initial_known(current)
            self._seeded = True
        new = new_certificates(self.known, snap.certs)
        if new:
            self.pending += new
            self.win.add_log(f"detected {len(new)} new certificate(s): " + "; ".join(c.subject[:40] for c in new))
            self.tray.showMessage("New certificate detected",
                                  f"{len(new)} new Windows root certificate(s). WSL distros may be out of sync.",
                                  QSystemTrayIcon.Information, 6000)
            if self.win.auto.isChecked():
                self.engine.refresh(sync=True)
        if current != self.known:
            self.known = current
            if self.demo is None:
                save_known(current)
        if self.overall == "synced":  # everything trusted again: clear the alert
            self.pending.clear()
        if self.pending:
            self.win.banner.show_certs(self.pending)
        else:
            self.win.banner.hide()
        self.update_icon()
        self.win.add_log(f"scan complete: {LABELS[self.overall]}")

    def clear_pending(self):
        """Forget the pending new certificates (the banner's Dismiss)."""
        self.pending.clear()
        self.update_icon()

    def update_icon(self):
        """Tray icon: status badge, plus a red count bubble while new certificates are pending."""
        self.tray.setIcon(raccoon_icon(self.overall, len(self.pending)))
