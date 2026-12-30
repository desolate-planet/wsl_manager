"""The window and tray icon. One question, answered plainly: does anything need a sync?"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QConicalGradient,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import backdrop
from . import settings as settings_mod
from .about_ui import AboutDialog
from .backend import DistroStatus
from .demo import DemoFleet
from .engine import POLL_SECONDS, Monitor, Snapshot, SyncEngine, Verdict, verdict
from .raccoon import paint_raccoon, raccoon_icon, raccoon_pixmap
from .settings import Settings
from .theme import COLORS, STYLE, mix
from .views import HealthView, LogsView

STATE_WORD = {"synced": "In sync", "outofsync": "Needs a sync", "error": "Couldn't check", "asleep": "Asleep"}
STATE_COLOR = {"synced": COLORS["synced"], "outofsync": COLORS["outofsync"], "error": COLORS["error"],
               "asleep": COLORS["stopped"]}
EASE_SECONDS = 0.6           # how long a radar dot takes to change colour
FADE_MS = 160                # cross-view fade
MOOD_MS = 700                # how long the background glow takes to change colour


def smooth(t: float) -> float:
    """Ease in and out over 0..1 (smoothstep), clamped."""
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


class Radar(QWidget):
    """A slow radar sweep with the raccoon in the middle and one dot per distro, coloured by its state."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 360)
        self.statuses: list[DistroStatus] = []
        self.angle = 0.0
        self.pings: dict[str, float] = {}
        self.fades: dict[str, tuple[QColor, QColor, float]] = {}    # name -> (from, to, start time)
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(33)

    def set_statuses(self, statuses: list[DistroStatus]):
        """Show these distros, sorted by name so dots keep their place. A dot that changes state eases to its colour."""
        now = time.time()
        for st in statuses:
            target = QColor(STATE_COLOR[st.state])
            if st.name not in self.fades:
                self.fades[st.name] = (target, target, 0.0)
            elif self.fades[st.name][1] != target:
                self.fades[st.name] = (self.color(st.name, now), target, now)
        self.statuses = sorted(statuses, key=lambda s: s.name.lower())

    def color(self, name: str, now: float) -> QColor:
        """The colour dot `name` shows at time `now`, part way through any change."""
        start_col, end_col, start = self.fades[name]
        t = (now - start) / EASE_SECONDS
        return QColor(end_col) if t >= 0.999 else mix(start_col, end_col, smooth(t))

    def _tick(self):
        self.angle = (self.angle + 0.9) % 360        # one turn about every 13 seconds
        self.update()

    @staticmethod
    def position(i: int, n: int, r: float) -> tuple[float, float]:
        """Where dot `i` of `n` sits: one ring up to 8, two interleaved rings beyond that."""
        a = math.radians(-90 + 360 * i / max(n, 1))
        d = 0.74 if n <= 8 else (0.58, 0.88)[i % 2]
        return math.cos(a) * r * d, math.sin(a) * r * d

    def paintEvent(self, _):
        """Draw the radar."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = min(self.width() - 120, self.height()) / 2 - 10
        p.translate(self.width() / 2, self.height() / 2)
        bg = QRadialGradient(QPointF(0, 0), r)
        bg.setColorAt(0, QColor(20, 40, 36, 200))
        bg.setColorAt(1, QColor(8, 12, 18, 230))
        p.setBrush(bg)
        p.setPen(QPen(QColor(46, 229, 157, 80), 1.4))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(46, 229, 157, 32), 1))
        for k in (0.33, 0.66):
            p.drawEllipse(QPointF(0, 0), r * k, r * k)

        sweep = QConicalGradient(QPointF(0, 0), self.angle)
        sweep.setColorAt(0, QColor(46, 229, 157, 0))
        sweep.setColorAt(0.9, QColor(46, 229, 157, 0))
        sweep.setColorAt(1, QColor(46, 229, 157, 110))
        p.setPen(Qt.NoPen)
        p.setBrush(sweep)
        p.drawEllipse(QPointF(0, 0), r, r)

        s = r * 0.46
        p.save()
        p.translate(-s / 2, -s / 2)
        paint_raccoon(p, s)
        p.restore()

        now = time.time()
        n = len(self.statuses)
        p.setFont(QFont("Segoe UI", 8))
        for i, st in enumerate(self.statuses):
            x, y = self.position(i, n, r)
            pt = QPointF(x, y)
            col = self.color(st.name, now)
            if (self.angle - (-math.degrees(math.atan2(y, x))) % 360) % 360 < 4:
                self.pings[st.name] = now                 # the sweep just passed this dot
            glow = max(0.0, 1 - (now - self.pings.get(st.name, 0)) / 1.8)
            if st.state == "outofsync":
                ring = QColor(col)
                ring.setAlpha(120)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(ring, 1.6))
                p.drawEllipse(pt, 13, 13)
            halo = QColor(col)
            halo.setAlpha(int(35 + 150 * glow))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(pt, 7 + 9 * glow, 7 + 9 * glow)
            p.setBrush(col)
            p.drawEllipse(pt, 5, 5)
            p.setPen(QColor(215, 220, 234, 190))
            p.drawText(QRectF(x - 80, y + 9, 160, 16), Qt.AlignCenter,
                       p.fontMetrics().elidedText(st.name, Qt.ElideRight, 156))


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


class DistroRow(QWidget):
    """One distro: a coloured dot, its name and its state in a word."""

    def __init__(self, st: DistroStatus):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 5, 4, 5)
        color = STATE_COLOR[st.state]
        dot = QLabel("●")
        dot.setStyleSheet(f"color:{color}; font-size:12px;")
        name = QLabel(st.name)
        name.setStyleSheet(f"color:{'#7d869c' if st.state == 'asleep' else '#e6e9f2'}; font-size:13px;")
        word = QLabel(STATE_WORD[st.state])
        word.setStyleSheet(f"color:{color}; font-size:12px;")
        if st.error:
            word.setToolTip(st.error)
        lay.addWidget(dot)
        lay.addWidget(name, 1)
        lay.addWidget(word)


class Window(QWidget):
    """The main window. Sync (the radar and the answer) is the home view; Health and Logs sit beside it."""

    sync_requested = Signal()

    def __init__(self, settings: Settings):
        super().__init__()
        self.setWindowTitle("WSL Watch")
        self.setWindowIcon(raccoon_icon())
        self.setStyleSheet(STYLE)
        self.resize(980, 600)
        self.mica = backdrop.mica_supported() and QGuiApplication.platformName() == "windows"
        if self.mica:
            self.setAttribute(Qt.WA_TranslucentBackground)       # must be set before the native window exists
        self._chrome_done = False
        self.mood = QColor(COLORS["synced"])                     # the background glow follows the overall state
        self._mood = QVariantAnimation(self)
        self._mood.setDuration(MOOD_MS)
        self._mood.setEasingCurve(QEasingCurve.InOutCubic)
        self._mood.valueChanged.connect(self._on_mood)
        self._fade: QPropertyAnimation | None = None

        logo = QLabel()
        logo.setPixmap(raccoon_pixmap(40))
        title = QLabel("WSL Watch")
        title.setStyleSheet("font-size:20px; font-weight:700; color:white;")
        about = QPushButton("About")
        about.setObjectName("ghost")
        about.setStyleSheet("padding:5px 16px;")
        about.clicked.connect(lambda: AboutDialog(self).exec())
        self.views: list[QPushButton] = []
        seg = QFrame()
        seg.setObjectName("segbar")
        seg.setStyleSheet("QFrame#segbar{background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.08);"
                          "border-radius:18px;}")
        seg_lay = QHBoxLayout(seg)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(2)
        for i, label in enumerate(("Sync", "Health", "Logs")):
            b = QPushButton(label)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.show_view(i))
            self.views.append(b)
            seg_lay.addWidget(b)
        self.views[0].setChecked(True)
        head = QHBoxLayout()
        head.addWidget(logo)
        head.addSpacing(6)
        head.addWidget(title)
        head.addStretch()
        head.addWidget(seg)
        head.addStretch()
        head.addWidget(about)

        self.radar = Radar()

        self.headline = QLabel("Checking…")
        self.headline.setWordWrap(True)
        self.detail = QLabel()
        self.detail.setObjectName("sub")
        self.detail.setWordWrap(True)
        self.button = QPushButton("Sync now")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setFixedHeight(44)
        self.button.setStyleSheet("font-size:14px; padding:0 28px;")
        glow = QGraphicsDropShadowEffect(self.button)
        glow.setBlurRadius(28)
        glow.setOffset(0, 0)
        glow.setColor(QColor(233, 84, 32, 170))
        self.button.setGraphicsEffect(glow)
        self.button.clicked.connect(self.sync_requested)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet("QProgressBar{background:rgba(255,255,255,0.08);border:none;border-radius:2px;}"
                                    "QProgressBar::chunk{background:#ff7a45;border-radius:2px;}")
        self.progress.hide()
        button_row = QHBoxLayout()
        button_row.addWidget(self.button)
        button_row.addStretch()

        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        list_card = QFrame()
        list_card.setObjectName("card")
        card_lay = QVBoxLayout(list_card)
        card_lay.setContentsMargins(12, 8, 12, 8)
        card_lay.addLayout(self.rows)

        self.auto = Toggle("Sync automatically", settings.auto_sync)
        self.autostart = Toggle("Start with Windows")
        toggles = QHBoxLayout()
        toggles.addWidget(self.auto)
        toggles.addSpacing(18)
        toggles.addWidget(self.autostart)
        toggles.addStretch()

        right = QVBoxLayout()
        right.addSpacing(30)
        right.addWidget(self.headline)
        right.addWidget(self.detail)
        right.addSpacing(14)
        right.addLayout(button_row)
        right.addWidget(self.progress)
        right.addSpacing(18)
        right.addWidget(list_card)
        right.addStretch()
        right.addLayout(toggles)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.radar, 5)
        body.addSpacing(24)
        body.addLayout(right, 4)
        sync_page = QWidget()
        sync_page.setLayout(body)
        self.health = HealthView()
        self.logs = LogsView()
        self.stack = QStackedWidget()
        for page in (sync_page, self.health, self.logs):
            self.stack.addWidget(page)
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 18, 24, 18)
        main.addLayout(head)
        main.addSpacing(14)
        main.addWidget(self.stack, 1)

    def show_view(self, i: int):
        """Show Sync (0), Health (1) or Logs (2), with a short fade-in."""
        changed = i != self.stack.currentIndex()
        self.stack.setCurrentIndex(i)
        for k, b in enumerate(self.views):
            b.setChecked(k == i)
        if changed and self.isVisible():
            self._fade_in(self.stack.widget(i))

    def _fade_in(self, page: QWidget):
        if self._fade is not None:
            self._fade.stop()
            self._fade.finished.emit()
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(FADE_MS)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: page.setGraphicsEffect(None))     # drop the effect once done; it costs a repaint
        anim.finished.connect(lambda: setattr(self, "_fade", None))
        self._fade = anim
        anim.start()

    def set_mood(self, color: str):
        """Ease the background glow to `color`."""
        target = QColor(color)
        if target == self.mood and self._mood.state() != QVariantAnimation.Running:
            return
        self._mood.stop()
        self._mood.setStartValue(QColor(self.mood))
        self._mood.setEndValue(target)
        self._mood.start()

    def _on_mood(self, c: QColor):
        self.mood = QColor(c)
        self.update()

    def show_snapshot(self, snap: Snapshot, v: Verdict):
        """Show a check: the answer, the button and the distro list."""
        color = STATE_COLOR[v.state] if v.state != "asleep" else "#d7dcea"
        self.headline.setText(v.headline)
        self.headline.setStyleSheet(f"font-size:30px; font-weight:600; color:{color};")
        self.detail.setText(v.detail)
        self.detail.setVisible(bool(v.detail))
        self.button.setVisible(v.state == "outofsync")
        self.set_mood(STATE_COLOR[v.state])
        self.radar.set_statuses(snap.statuses)
        self.health.set_distros(snap.statuses)
        self.logs.set_distros(snap.statuses)
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        order = {"outofsync": 0, "error": 1, "synced": 2, "asleep": 3}
        for st in sorted(snap.statuses, key=lambda s: (order[s.state], s.name.lower())):
            self.rows.addWidget(DistroRow(st))

    def set_busy(self, busy: bool):
        """Disable the button and show the progress bar while a sync runs."""
        self.button.setEnabled(not busy)
        self.button.setText("Syncing…" if busy else "Sync now")
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)

    def on_progress(self, done: int, total: int):
        """Advance the progress bar."""
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)

    def showEvent(self, e):
        """Apply the Windows chrome (dark title bar, and Mica on Windows 11) once the native window exists."""
        super().showEvent(e)
        if not self._chrome_done and QGuiApplication.platformName() == "windows":
            self._chrome_done = True
            took = backdrop.apply(int(self.winId()), self.mica)
            if self.mica and not took:
                self.mica = False                  # DWM said no: paint the normal opaque background instead
                self.update()

    def paintEvent(self, _):
        """Dark gradient backdrop (see-through over Mica), a brand glow, a glow in the state colour, a faint grid."""
        p = QPainter(self)
        w, h = self.width(), self.height()
        alpha = 175 if self.mica else 255
        g = QLinearGradient(0, 0, w, h)
        for at, color in ((0, "#070a11"), (1, "#131929")):
            c = QColor(color)
            c.setAlpha(alpha)
            g.setColorAt(at, c)
        if self.mica:
            p.setCompositionMode(QPainter.CompositionMode_Source)    # replace, so Mica shows through evenly
        p.fillRect(self.rect(), g)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        for cx, cy, color, strength in ((0.12, 0.12, QColor("#e95420"), 30), (0.3, 0.58, self.mood, 46)):
            rg = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * 0.5)
            c = QColor(color)
            c.setAlpha(strength)
            rg.setColorAt(0, c)
            c.setAlpha(0)
            rg.setColorAt(1, c)
            p.fillRect(self.rect(), rg)
        p.setPen(QPen(QColor(255, 255, 255, 8), 1))
        for x in range(0, w, 44):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, 44):
            p.drawLine(0, y, w, y)

    def closeEvent(self, e):
        """Hide instead of closing, so the app keeps running in the tray."""
        e.ignore()
        self.hide()


class Tray:
    """The tray icon. It owns the engine and the window, and tells the user when a sync is needed."""

    def __init__(self, app: QApplication, demo: DemoFleet | None = None, settings: Settings | None = None):
        self.demo = demo
        self.settings = settings or Settings.load()
        self.engine = SyncEngine(demo)
        self.monitor = Monitor(demo)
        self.win = Window(self.settings)
        self.win.health.watching.connect(self.monitor.watch)
        self.monitor.health.connect(self.win.health.on_health)
        self.win.logs.fetch.connect(self.monitor.fetch_logs)
        self.monitor.logs.connect(self.win.logs.on_logs)
        self.state = ""                       # last verdict state, so alerts fire only on a change

        self.win.autostart.set_checked(self._autostart_state())
        self.win.auto.toggled.connect(self._set_auto)
        self.win.autostart.toggled.connect(self.set_autostart)
        self.win.sync_requested.connect(lambda: self.engine.refresh(sync=True))
        self.engine.refreshed.connect(self.on_refreshed)
        self.engine.busy.connect(self.win.set_busy)
        self.engine.progress.connect(self.win.on_progress)
        self.engine.synced.connect(self.on_synced)

        self.tray = QSystemTrayIcon(raccoon_icon(), app)
        menu = QMenu()
        for text, fn in (("Open", self.show_window), ("Sync now", lambda: self.engine.refresh(sync=True)),
                         ("About", lambda: (self.show_window(), AboutDialog(self.win).exec())),
                         ("Quit", app.quit)):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self.show_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.setToolTip("WSL Watch: checking…")
        self.tray.show()

        self.timer = QTimer()
        self.timer.timeout.connect(lambda: self.engine.refresh())
        self.timer.start(POLL_SECONDS * 1000)
        self.engine.refresh()

    def show_window(self):
        """Bring the window to the front."""
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def on_refreshed(self, snap: Snapshot):
        """Show a check, alert when a sync becomes needed, and sync straight away if auto-sync is on."""
        v = verdict(snap)
        self.monitor.targets = [s.name for s in snap.statuses if s.running]
        self.win.show_snapshot(snap, v)
        self.tray.setIcon(raccoon_icon(v.state if v.state != "asleep" else None))
        self.tray.setToolTip(f"WSL Watch: {v.headline}")
        changed, self.state = v.state != self.state, v.state
        if v.state == "outofsync" and changed:
            if self.settings.auto_sync:
                self.engine.refresh(sync=True)
            else:
                self.tray.showMessage("Sync needed", f"{v.headline}. Open WSL Watch and press Sync now.",
                                      QSystemTrayIcon.Information, 6000)

    def on_synced(self, count: int):
        """Confirm a finished sync."""
        if count:
            self.tray.showMessage("Synced", f"{count} distro{'s' if count != 1 else ''} updated.",
                                  QSystemTrayIcon.Information, 4000)

    def _set_auto(self, on: bool):
        self.settings.auto_sync = on
        if self.demo is None:
            self.settings.save()
        if on and self.state == "outofsync":
            self.engine.refresh(sync=True)

    def _autostart_state(self) -> bool:
        try:
            if self.demo is None:
                settings_mod.migrate_autostart()
            return settings_mod.autostart_enabled()
        except OSError:
            return False

    def set_autostart(self, on: bool):
        """Add or remove the Start with Windows entry (only the switch moves in demo mode)."""
        if self.demo is not None:
            return
        try:
            settings_mod.set_autostart(on)
        except OSError:
            self.win.autostart.set_checked(not on)
