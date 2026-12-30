"""The Distros view: start, stop and delete distros, stop them all at once, and create new ones."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .backend import DistroStatus, name_problem
from .raccoon import raccoon_icon
from .theme import COLORS, STYLE
from .views import FIELD_STYLE, GAP, SCROLL_STYLE, STATE_WORDS, pill
from .widgets import Toggle

TILE_W, TILE_H = 292, 118
BUSY_WORD = {"start": "Starting…", "stop": "Stopping…", "stop_all": "Stopping…", "delete": "Deleting…",
             "create": "Creating…", "open": "Opening…"}
DONE_WORD = {"start": "Started {}", "stop": "Stopped {}", "stop_all": "Stopped every distro",
             "delete": "Deleted {}", "create": "Created {}", "open": "Opened {}"}
OPEN_LABEL = {"terminal": "Terminal", "files": "Files", "vscode": "VS Code"}
MENU_STYLE = ("QMenu{background:#10141f; color:#e6e9f2; border:1px solid rgba(255,255,255,0.14); border-radius:10px;"
              "padding:5px; font-family:'Segoe UI'; font-size:13px;}"
              "QMenu::item{padding:7px 26px 7px 14px; border-radius:6px;}"
              "QMenu::item:selected{background:rgba(233,84,32,0.85); color:white;}")
LIST_STYLE = ("QListWidget{background:rgba(4,6,10,0.55); color:#e6e9f2; border:1px solid rgba(255,255,255,0.10);"
              "border-radius:10px; padding:4px; outline:0; font-size:13px;}"
              "QListWidget::item{padding:7px 10px; border-radius:7px;}"
              "QListWidget::item:hover{background:rgba(255,255,255,0.06);}"
              "QListWidget::item:selected{background:rgba(233,84,32,0.85); color:white;}") + SCROLL_STYLE.replace(
    "QScrollArea{background:transparent;}", "")


class DarkDialog(QDialog):
    """A dialog painted like the main window."""

    def __init__(self, title: str, parent=None, width: int = 480):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(raccoon_icon())
        self.setStyleSheet(STYLE)
        self.setFixedWidth(width)

    def paintEvent(self, _):
        """Dark gradient, a soft orange glow top left and a thin teal edge."""
        p = QPainter(self)
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor("#070a11"))
        g.setColorAt(1, QColor("#131929"))
        p.fillRect(self.rect(), g)
        glow = QRadialGradient(QPointF(self.width() * 0.1, 0), self.width() * 0.7)
        glow.setColorAt(0, QColor(233, 84, 32, 36))
        glow.setColorAt(1, QColor(233, 84, 32, 0))
        p.fillRect(self.rect(), glow)
        p.setPen(QPen(QColor(46, 229, 157, 70), 1))
        p.drawLine(0, 0, self.width(), 0)


def _heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("font-size:20px; font-weight:600; color:white;")
    return label


def _body(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color:#aeb7cc; font-size:13px;")
    return label


class ConfirmDialog(DarkDialog):
    """Asks before something disruptive. With `typed`, the user must type that word (a distro's name) first."""

    def __init__(self, title: str, text: str, action: str, parent=None, typed: str = ""):
        super().__init__(title, parent)
        self.typed = typed
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(10)
        lay.addWidget(_heading(title))
        lay.addWidget(_body(text))
        self.field = QLineEdit()
        if typed:
            hint = QLabel(f"Type <b style='color:white'>{typed}</b> to confirm.")
            hint.setObjectName("sub")
            self.field.setStyleSheet(FIELD_STYLE)
            self.field.setPlaceholderText(typed)
            lay.addSpacing(4)
            lay.addWidget(hint)
            lay.addWidget(self.field)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        cancel.setDefault(True)
        self.go = QPushButton(action)
        self.go.setObjectName("danger")
        self.go.clicked.connect(self.accept)
        self.go.setEnabled(not typed)
        self.field.textChanged.connect(lambda t: self.go.setEnabled(t.strip() == typed))
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self.go)
        lay.addSpacing(8)
        lay.addLayout(buttons)


class NewDistroDialog(DarkDialog):
    """Name a new distro and pick what it starts from: a catalogue distro or a copy of one you have."""

    def __init__(self, existing: list[str], catalogue: list[tuple[str, str]] | None, parent=None):
        super().__init__("New distro", parent, width=520)
        self.existing = existing
        self.catalogue: list[tuple[str, str]] | None = catalogue
        self.catalogue_error = ""
        self.source = "catalogue"

        self.name = QLineEdit()
        self.name.setPlaceholderText("for example stephen-munro-wsl")
        self.name.setStyleSheet(FIELD_STYLE + "font-size:14px;")
        self.problem = QLabel(" ")
        self.problem.setStyleSheet(f"color:{COLORS['outofsync']}; font-size:12px;")

        self.src_btns: dict[str, QPushButton] = {}
        for key, label in (("catalogue", "From the catalogue"), ("copy", "Copy a distro you have")):
            b = QPushButton(label)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, key=key: self.set_source(key))
            self.src_btns[key] = b
        self.choices = QListWidget()
        self.choices.setStyleSheet(LIST_STYLE)
        self.choices.setFixedHeight(200)
        self.note = QLabel()
        self.note.setObjectName("sub")
        self.note.setWordWrap(True)
        self.certs = Toggle("Add the company certificates", True)

        cancel = QPushButton("Cancel")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        self.create = QPushButton("Create")
        self.create.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(self.certs)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self.create)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(8)
        lay.addWidget(_heading("New distro"))
        lay.addSpacing(6)
        lay.addWidget(self.name)
        lay.addWidget(self.problem)
        lay.addWidget(pill(self.src_btns.values()), 0, Qt.AlignLeft)
        lay.addWidget(self.choices)
        lay.addWidget(self.note)
        lay.addSpacing(8)
        lay.addLayout(buttons)

        self.name.textChanged.connect(lambda _: self.validate())
        self.choices.currentRowChanged.connect(lambda _: self.validate())
        self.set_source("catalogue")

    def set_catalogue(self, rows: list[tuple[str, str]], error: str):
        """Show the catalogue once it has loaded, or why it couldn't."""
        self.catalogue, self.catalogue_error = rows, error
        if self.source == "catalogue":
            self.set_source("catalogue")

    def set_source(self, key: str):
        """List catalogue distros or the distros already installed."""
        self.source = key
        for k, b in self.src_btns.items():
            b.setChecked(k == key)
        self.choices.clear()
        if key == "copy":
            for name in sorted(self.existing, key=str.lower):
                self.choices.addItem(QListWidgetItem(name))
            self.note.setText("Copies everything in it: tools, settings and files. The copy is kept in "
                              "%LOCALAPPDATA%\\wsl-watch\\distros.")
        elif self.catalogue is None:
            self.note.setText("Loading the catalogue…")
        elif not self.catalogue:
            why = f": {self.catalogue_error}" if self.catalogue_error else ""
            self.note.setText(f"Couldn't load the catalogue{why}. It needs internet access. "
                              "You can copy a distro you have instead.")
        else:
            for name, friendly in self.catalogue:
                item = QListWidgetItem(friendly if friendly == name else f"{friendly}   ·   {name}")
                item.setData(Qt.UserRole, name)
                self.choices.addItem(item)
            self.note.setText("Downloaded from Microsoft. Installing takes a few minutes.")
        if self.choices.count():
            self.choices.setCurrentRow(0)
        self.validate()

    def base(self) -> str:
        """The catalogue name or the distro to copy, or "" if nothing is picked."""
        item = self.choices.currentItem()
        if item is None:
            return ""
        return item.data(Qt.UserRole) or item.text()

    def validate(self) -> bool:
        """Say what is wrong with the name, and allow Create only when the name and a choice are both good."""
        name = self.name.text().strip()
        problem = name_problem(name, self.existing) if name else ""
        self.problem.setText(problem or " ")
        ok = bool(name) and not problem and bool(self.base())
        self.create.setEnabled(ok)
        return ok

    def request(self) -> dict:
        """What to create, as keyword arguments for the manager's `create` action."""
        return {"source": self.source, "base": self.base(), "certs": self.certs.isChecked()}


class DistroTile(QFrame):
    """One distro: its state, and a Start or Stop button. Delete sits quietly to the side."""

    act = Signal(str, str)          # action, distro
    opened = Signal(str, str)       # distro, how (terminal, files, vscode)

    def __init__(self, name: str, tools: list[str] | None = None):
        super().__init__()
        self.name = name
        self.running = False
        self.state = "asleep"
        self.busy = ""
        self.setObjectName("card")
        self.setFixedSize(TILE_W, TILE_H)
        self.dot = QLabel("●")
        self.title = QLabel(name)
        self.title.setStyleSheet("font-size:14px; font-weight:600; color:#e6e9f2;")
        self.title.setToolTip(name)
        self.sub = QLabel()
        self.sub.setObjectName("sub")
        self.toggle = QPushButton()
        self.toggle.setObjectName("ghost")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.setStyleSheet("padding:5px 18px;")
        self.toggle.clicked.connect(lambda: self.act.emit("stop" if self.running else "start", self.name))
        self.open = QPushButton("Open")
        self.open.setObjectName("ghost")
        self.open.setCursor(Qt.PointingHandCursor)
        self.open.setStyleSheet("QPushButton{padding:5px 18px;} QPushButton::menu-indicator{width:0;}")
        self.menu = QMenu(self.open)
        self.menu.setStyleSheet(MENU_STYLE)
        for kind in tools or ["terminal", "files"]:
            a = self.menu.addAction(OPEN_LABEL[kind])
            a.triggered.connect(lambda _=False, kind=kind: self.opened.emit(self.name, kind))
        self.open.setMenu(self.menu)
        self.delete = QPushButton("Delete")
        self.delete.setCursor(Qt.PointingHandCursor)
        self.delete.setStyleSheet("QPushButton{background:transparent; color:#7d869c; padding:5px 6px;"
                                  "font-weight:600;} QPushButton:hover{color:#ff8a9b;}"
                                  "QPushButton:disabled{color:#3f4557;}")
        self.delete.clicked.connect(lambda: self.act.emit("delete", self.name))
        top = QHBoxLayout()
        top.addWidget(self.dot)
        top.addWidget(self.title, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.toggle)
        bottom.addWidget(self.open)
        bottom.addStretch()
        bottom.addWidget(self.delete)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 14, 12)
        lay.addLayout(top)
        lay.addWidget(self.sub)
        lay.addStretch()
        lay.addLayout(bottom)

    def show_state(self, running: bool, state: str, busy: str = ""):
        """Show whether it runs, its sync state, and any action in progress."""
        self.running, self.state, self.busy = running, state, busy
        color = COLORS["synced"] if running else COLORS["stopped"]
        self.dot.setStyleSheet(f"color:{color}; font-size:12px;")
        title = self.title.fontMetrics().elidedText(self.name, Qt.ElideRight, TILE_W - 60)
        self.title.setText(title)
        if busy:
            self.sub.setText(busy)
            self.sub.setStyleSheet(f"color:{COLORS['outofsync']}; font-size:12px;")
        else:
            words = "Running · " + STATE_WORDS.get(state, "") if running else "Asleep"
            self.sub.setText(words)
            self.sub.setStyleSheet("color:#7d869c; font-size:12px;")
        self.toggle.setText("Stop" if running else "Start")
        self.toggle.setEnabled(not busy)
        self.open.setEnabled(not busy)
        self.delete.setEnabled(not busy)


class DistrosView(QWidget):
    """Every distro as a tile, with Stop all and New distro at the top."""

    action = Signal(str, str, object)      # action, distro, keyword arguments
    wants_catalogue = Signal()

    def __init__(self):
        super().__init__()
        self.tiles: dict[str, DistroTile] = {}
        self.statuses: dict[str, DistroStatus] = {}
        self.busy: dict[str, str] = {}           # distro -> what is happening to it
        self.settling: set[str] = set()          # done, waiting for the next check to show the result
        self.creating: dict[str, str] = {}       # new distros being made -> busy word
        self.catalogue: list[tuple[str, str]] | None = None
        self.dialog: NewDistroDialog | None = None
        self.tools = ["terminal", "files"]       # ways to open a distro; the tray sets what this PC has
        self._cols = 0
        self.ask = self._ask                     # replaced in tests

        self.summary = QLabel()
        self.summary.setStyleSheet("font-size:18px; font-weight:600; color:white;")
        self.message = QLabel(" ")
        self.message.setObjectName("sub")
        self.new_btn = QPushButton("New distro")
        self.new_btn.setCursor(Qt.PointingHandCursor)
        self.new_btn.clicked.connect(self.open_new)
        self.stop_all_btn = QPushButton("Stop all")
        self.stop_all_btn.setObjectName("ghost")
        self.stop_all_btn.setCursor(Qt.PointingHandCursor)
        self.stop_all_btn.setStyleSheet("QPushButton{color:#ff8a9b; padding:9px 20px;}"
                                        "QPushButton:disabled{color:#5b6478;}")
        self.stop_all_btn.clicked.connect(self.stop_all)
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(self.summary)
        head.addWidget(self.message)
        bar = QHBoxLayout()
        bar.addLayout(head, 1)
        bar.addWidget(self.stop_all_btn)
        bar.addSpacing(6)
        bar.addWidget(self.new_btn)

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
        lay.addLayout(bar)
        lay.addSpacing(10)
        lay.addWidget(self.scroll, 1)
        self._refresh()

    # ------------------------------------------------------------ state from checks
    def set_distros(self, statuses: list[DistroStatus]):
        """Show the latest check. Actions that finished since the last one are now visible, so stop saying busy."""
        self.statuses = {s.name: s for s in statuses}
        for name in self.settling:
            self.busy.pop(name, None)
            self.creating.pop(name, None)
        self.settling.clear()
        self._refresh()

    def _refresh(self):
        names = set(self.statuses) | set(self.creating)
        for gone in set(self.tiles) - names:
            self.tiles.pop(gone).deleteLater()
        for name in names:
            tile = self.tiles.get(name)
            if tile is None:
                tile = self.tiles[name] = DistroTile(name, self.tools)
                tile.act.connect(self.on_tile)
                tile.opened.connect(lambda n, kind: self.do("open", n, kind=kind))
            st = self.statuses.get(name)
            tile.show_state(bool(st and st.running), st.state if st else "asleep",
                            self.busy.get(name) or self.creating.get(name, ""))
        running = sum(s.running for s in self.statuses.values())
        asleep = len(self.statuses) - running
        self.summary.setText(f"{running} running · {asleep} asleep" if self.statuses else "No distros yet")
        self.stop_all_btn.setEnabled(running > 0 and "*" not in self.busy)
        self._layout(force=True)

    def showEvent(self, e):
        """Lay the tiles out for the real width."""
        super().showEvent(e)
        self._layout(force=True)

    def resizeEvent(self, e):
        """Reflow the tiles."""
        super().resizeEvent(e)
        self._layout()

    def _layout(self, force: bool = False):
        cols = max(1, (self.scroll.viewport().width() + GAP) // (TILE_W + GAP))
        if cols == self._cols and not force:
            return
        self._cols = cols
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        order = sorted(self.tiles.values(), key=lambda t: (t.name not in self.creating, not t.running,
                                                           t.name.lower()))
        for i, tile in enumerate(order):
            self.grid.addWidget(tile, i // cols, i % cols)

    # ------------------------------------------------------------ actions
    def _ask(self, title: str, text: str, action: str, typed: str = "") -> bool:
        return ConfirmDialog(title, text, action, self.window(), typed).exec() == QDialog.Accepted

    def do(self, action: str, name: str = "", **kw):
        """Mark the distro busy and ask for the action."""
        word = BUSY_WORD[action]
        if action == "stop_all":
            self.busy["*"] = word
            for n, s in self.statuses.items():
                if s.running:
                    self.busy[n] = word
        elif action == "create":
            self.creating[name] = word
        else:
            self.busy[name] = word
        self.message.setText(word[:-1] + (f" {name}…" if name else " every distro…"))
        self._refresh()
        self.action.emit(action, name, kw)

    def on_tile(self, action: str, name: str):
        """A tile's Start, Stop or Delete button."""
        if action == "delete":
            if not self.ask(f"Delete {name}?",
                            f"This removes {name} and everything in it: files, tools and settings. "
                            "It can't be undone. Export the distro first if you might need it again.",
                            "Delete for good", typed=name):
                return
        elif action == "stop":
            s = self.statuses.get(name)
            if s and s.running and not self.ask(f"Stop {name}?", "Open shells, VS Code windows and "
                                                "containers inside it will close.", "Stop"):
                return
        self.do(action, name)

    def stop_all(self):
        """Stop every distro, after asking."""
        running = [n for n, s in self.statuses.items() if s.running]
        if not running:
            return
        listed = ", ".join(sorted(running, key=str.lower)[:6]) + (" and others" if len(running) > 6 else "")
        n = len(running)
        if self.ask("Stop all distros?",
                    f"This stops {n} running distro{'s' if n != 1 else ''} ({listed}) and the WSL virtual machine. "
                    "Open shells, VS Code windows and containers inside them will close. Nothing is deleted.",
                    "Stop all"):
            self.do("stop_all")

    def open_new(self):
        """Ask for a name and a starting point, then create the distro."""
        existing = list(self.statuses) + list(self.creating)
        self.dialog = NewDistroDialog(existing, self.catalogue, self.window())
        if self.catalogue is None:
            self.wants_catalogue.emit()
        try:
            if self.dialog.exec() == QDialog.Accepted:
                self.do("create", self.dialog.name.text().strip(), **self.dialog.request())
        finally:
            self.dialog = None

    def on_catalogue(self, rows: list[tuple[str, str]], error: str):
        """Keep the loaded catalogue (only a good one) and pass it to the open panel."""
        if rows:
            self.catalogue = rows
        if self.dialog is not None:
            self.dialog.set_catalogue(rows, error)

    def on_done(self, action: str, name: str, error: str):
        """An action finished. Busy stays until the next check shows its effect; failures are shown at once."""
        keys = ["*", *[n for n, w in self.busy.items() if w == BUSY_WORD["stop_all"]]] if action == "stop_all" \
            else [name]
        if error:
            for k in keys:
                self.busy.pop(k, None)
            self.creating.pop(name, None)
            self.message.setText(error)
            self.message.setStyleSheet(f"color:{COLORS['error']}; font-size:12px;")
            self._refresh()
            return
        self.busy.pop("*", None)
        self.settling.update(k for k in keys if k != "*")
        self.message.setText(DONE_WORD[action].format(name))
        self.message.setStyleSheet("color:#7d869c; font-size:12px;")
        self._refresh()
