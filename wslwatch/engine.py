"""Checks, syncs, health readings and logs, all on worker threads, and the one-line answer shown to the user."""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

from . import backend
from .backend import DistroStatus, Sample, WinCert
from .demo import DemoFleet

POLL_SECONDS = 30
MAX_PARALLEL = 8


@dataclass
class Snapshot:
    """Result of one check."""

    certs: list[WinCert]
    statuses: list[DistroStatus]
    error: str = ""


@dataclass(frozen=True)
class Verdict:
    """The one answer the window and tray show."""

    state: str        # synced | outofsync | error | asleep
    headline: str
    detail: str


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def verdict(snap: Snapshot | None) -> Verdict:
    """Sum a check up as one state and one sentence: does anything need a sync?"""
    if snap is None:
        return Verdict("asleep", "Checking…", "")
    if snap.error:
        return Verdict("error", "Couldn't read the Windows certificates", snap.error[:120])
    counts = {k: sum(s.state == k for s in snap.statuses) for k in ("synced", "outofsync", "error", "asleep")}
    asleep = f"{_plural(counts['asleep'], 'distro')} asleep, checked when started." if counts["asleep"] else ""
    if counts["outofsync"]:
        n = counts["outofsync"]
        return Verdict("outofsync", f"{_plural(n, 'distro')} {'needs' if n == 1 else 'need'} a sync", asleep)
    if counts["error"]:
        n = counts["error"]
        return Verdict("error", f"{_plural(n, 'distro')} couldn't be checked", asleep)
    if counts["synced"]:
        return Verdict("synced", "Everything is in sync", asleep)
    return Verdict("asleep", "No distros running", "Distros are checked as soon as they start.")


class SyncEngine(QObject):
    """Checks every running distro and syncs the ones that need it. With a demo fleet nothing calls wsl.exe."""

    refreshed = Signal(object)       # Snapshot
    busy = Signal(bool)              # True while a sync runs
    progress = Signal(int, int)      # done, total
    synced = Signal(int)             # number of distros a sync updated

    def __init__(self, demo: DemoFleet | None = None):
        super().__init__()
        self._lock = threading.Lock()
        self.certs: list[WinCert] = []
        self.demo = demo
        self._again = False              # a check was asked for while one was running

    def refresh(self, sync: bool = False) -> None:
        """Start a check (and a sync, if asked) on a worker thread. Ignored while one is running."""
        threading.Thread(target=self.run_once, args=(sync,), daemon=True).start()

    def run_once(self, sync: bool = False) -> Snapshot | None:
        """Check every distro, sync the running ones that need it if asked, and emit `refreshed`.

        Returns None if another round is already running; that round then checks once more when it ends, so a
        change made meanwhile (a distro started or stopped) is not missed. Asleep distros are never started.
        """
        if not self._lock.acquire(blocking=False):
            self._again = True
            return None
        self._again = False
        if sync:
            self.busy.emit(True)
        try:
            self.certs = backend.read_windows_certs()
            win = {c.thumbprint for c in self.certs}
            statuses = self._statuses(win)
            if sync:
                todo = [s for s in statuses if s.state == "outofsync"]
                done = self._sync_all(todo, win)
                statuses = self._statuses(win)
                self.synced.emit(done)
            snap = Snapshot(self.certs, statuses)
        except Exception as e:  # noqa: BLE001 - shown to the user instead of killing the thread
            snap = Snapshot(self.certs, [], str(e))
        finally:
            if sync:
                self.busy.emit(False)
            self._lock.release()
        self.refreshed.emit(snap)
        if self._again:
            self.run_once()
        return snap

    def _statuses(self, win: set[str]) -> list[DistroStatus]:
        if self.demo:
            return self.demo.statuses(win)
        with ThreadPoolExecutor(MAX_PARALLEL) as ex:
            return list(ex.map(lambda d: backend.check_distro(d[0], d[1], win), backend.list_distros()))

    def _sync_all(self, todo: list[DistroStatus], win: set[str]) -> int:
        def one(s: DistroStatus) -> bool:
            try:
                if self.demo:
                    self.demo.sync(s, win)
                else:
                    backend.sync_distro(s.name, self.certs)
                return True
            except Exception:  # noqa: BLE001 - that distro stays "needs a sync" and is retried next time
                return False

        done = 0
        with ThreadPoolExecutor(MAX_PARALLEL) as ex:
            for n, ok in enumerate(ex.map(one, todo), 1):
                done += ok
                self.progress.emit(n, len(todo))
        return done


# ---------------------------------------------------------------- health and logs

HEALTH_POLL_MS = 3000
_LEVELS = [
    ("error", re.compile(r"\b(fatal|panic|critical|error|failed|failure|denied|refused|cannot|unable|"
                         r"segfault|out of memory|no space left)\b", re.I)),
    ("warn", re.compile(r"\b(warn|warning|timeout|timed out|deprecated)\b", re.I)),
]


def line_level(text: str) -> str:
    """How a log line reads: ``error``, ``warn`` or ``info``, from the words in it."""
    for level, rx in _LEVELS:
        if rx.search(text):
            return level
    return "info"


def cpu_percent(prev: tuple[int, float] | None, s: Sample) -> float | None:
    """CPU use between two readings from the jiffy counter (100 per second per CPU), or None without a baseline."""
    if not prev or s.jiffies < prev[0] or s.ts <= prev[1]:
        return None
    return min(100.0, (s.jiffies - prev[0]) / 100 / (s.ts - prev[1]) * 100 / s.ncpu)


class Monitor(QObject):
    """Health readings for running distros, taken only while someone is looking, and logs on request."""

    health = Signal(object)          # {distro: Sample}
    logs = Signal(str, object, str)  # distro, [(source, text)] or None, error

    def __init__(self, demo: DemoFleet | None = None):
        super().__init__()
        self.demo = demo
        self.targets: list[str] = []
        self._last: dict[str, tuple[int, float]] = {}
        self._busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)

    def watch(self, on: bool) -> None:
        """Start or stop taking readings every few seconds (the Health view calls this when shown or hidden)."""
        if on and not self.timer.isActive():
            self.timer.start(HEALTH_POLL_MS)
            self.poll()
        elif not on:
            self.timer.stop()

    def poll(self) -> None:
        """Take one round of readings on a worker thread, unless one is still running."""
        if self._busy or not self.targets:
            return
        self._busy = True
        threading.Thread(target=self.poll_once, daemon=True).start()

    def poll_once(self) -> dict[str, Sample]:
        """Read every target once and emit `health`."""
        try:
            names = list(self.targets)
            if self.demo:
                samples = {n: self.demo.sample(n) for n in names}
            else:
                with ThreadPoolExecutor(MAX_PARALLEL) as ex:
                    samples = dict(zip(names, ex.map(self._probe, names), strict=True))
            self.health.emit(samples)
            return samples
        finally:
            self._busy = False

    def _probe(self, name: str) -> Sample:
        s = backend.probe_distro(name)
        prev, self._last[name] = self._last.get(name), (s.jiffies, s.ts)
        cpu = cpu_percent(prev, s)
        if cpu is not None:
            s.cpu = cpu
        return s

    def fetch_logs(self, name: str) -> None:
        """Read a distro's recent logs on a worker thread and emit `logs`."""
        threading.Thread(target=self.fetch_logs_once, args=(name,), daemon=True).start()

    def fetch_logs_once(self, name: str) -> None:
        """Synchronous body of `fetch_logs`."""
        try:
            lines = self.demo.logs(name) if self.demo else backend.fetch_logs(name)
            self.logs.emit(name, lines, "")
        except Exception as e:  # noqa: BLE001 - shown in the logs view
            self.logs.emit(name, None, str(e)[:200])


# ---------------------------------------------------------------- managing distros

ACTIONS = ("start", "stop", "stop_all", "delete", "create", "open")


class DistroManager(QObject):
    """Starts, stops, deletes and creates distros on worker threads. With a demo fleet nothing calls wsl.exe."""

    done = Signal(str, str, str)       # action, distro ("" for stop_all), error ("" if it worked)
    catalogue = Signal(object, str)    # [(name, friendly name)], error

    def __init__(self, demo: DemoFleet | None = None):
        super().__init__()
        self.demo = demo

    def run(self, action: str, name: str = "", **kw) -> None:
        """Do `action` to `name` on a worker thread and emit `done`."""
        threading.Thread(target=self.run_once, args=(action, name), kwargs=kw, daemon=True).start()

    def run_once(self, action: str, name: str = "", **kw) -> str:
        """Synchronous body of `run`. Returns the error, or "" if it worked."""
        if action not in ACTIONS:
            raise ValueError(action)
        try:
            getattr(self, f"_{action}")(name, **kw)
            error = ""
        except Exception as e:  # noqa: BLE001 - shown on the Distros view
            error = str(e)[:300] or type(e).__name__
        self.done.emit(action, name, error)
        return error

    def _start(self, name):
        (self.demo or backend).start_distro(name)

    def _stop(self, name):
        (self.demo or backend).stop_distro(name)

    def _stop_all(self, _name):
        (self.demo or backend).stop_all()

    def _open(self, name, kind: str):
        (self.demo or backend).open_distro(name, kind)

    def tools(self) -> list[str]:
        """The ways a distro can be opened on this PC."""
        return (self.demo or backend).open_tools()

    def _delete(self, name):
        (self.demo or backend).delete_distro(name)

    def _create(self, name, source: str, base: str, certs: bool = True):
        """Make the distro from the catalogue (`source` "catalogue") or as a copy of `base` ("copy")."""
        impl = self.demo or backend
        if source == "copy":
            impl.clone_distro(base, name)
        else:
            impl.install_distro(base, name)
        if certs:
            try:
                if self.demo:
                    self.demo.add_certs(name)
                else:
                    backend.sync_distro(name, backend.read_windows_certs())
            except Exception as e:  # noqa: BLE001 - the distro exists; say what is missing
                raise RuntimeError(f"{name} was created, but the certificates couldn't be added: {e}") from e

    def load_catalogue(self) -> None:
        """Read the online catalogue on a worker thread and emit `catalogue`."""
        threading.Thread(target=self.load_catalogue_once, daemon=True).start()

    def load_catalogue_once(self) -> None:
        """Synchronous body of `load_catalogue`."""
        try:
            self.catalogue.emit((self.demo or backend).online_distros(), "")
        except Exception as e:  # noqa: BLE001 - shown in the New distro panel
            self.catalogue.emit([], str(e)[:200])
