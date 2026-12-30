"""Background engines that talk to WSL, plus the small pure helpers the tray logic is built on.

The engines run their work on worker threads and report back through Qt signals, which Qt delivers on the UI
thread. ``run_once`` / ``poll_once`` do one round synchronously, which is what the tests call.
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import backend, trust
from .backend import DistroStatus, Sample, WinCert
from .demo import DemoFleet

POLL_SECONDS = 30            # how often the sync state is rechecked
HEALTH_POLL_MS = 3000        # how often running distros are probed for health
MAX_PARALLEL = 8             # wsl.exe calls in flight at once
VHDX_REFRESH_S = 60
DEFAULT_TRUST_URL = os.environ.get("CERTSYNC_TRUST_URL", "https://example.com")
KNOWN_FILE = Path(os.environ.get("APPDATA", str(Path.home()))) / "wsl-certsync" / "known.json"


# ---------------------------------------------------------------- pure helpers

def load_known(path: Path = KNOWN_FILE) -> set[str] | None:
    """Thumbprints seen on a previous run, or None on the first run (so nothing is reported as new)."""
    try:
        return set(json.loads(path.read_text()))
    except (OSError, ValueError):
        return None


def save_known(thumbprints: set[str], path: Path = KNOWN_FILE) -> None:
    """Remember the current certificate set for the next run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(thumbprints)))


def overall_state(statuses: list[DistroStatus]) -> str:
    """Worst state across the distros that were checked: error > outofsync > synced; 'stopped' if none were."""
    states = {s.state for s in statuses if s.state != "stopped"}
    for state in ("error", "outofsync", "synced"):
        if state in states:
            return state
    return "stopped"


def new_certificates(known: set[str] | None, certs: list[WinCert]) -> list[WinCert]:
    """Certificates not in `known`. Nothing is new on the first run, when `known` is None."""
    if known is None:
        return []
    return [c for c in certs if c.thumbprint not in known]


@dataclass
class Snapshot:
    """Result of one sync-state check."""

    certs: list[WinCert]
    statuses: list[DistroStatus]
    error: str = ""


@dataclass
class Frame:
    """Result of one health poll."""

    samples: dict[str, Sample]
    cntlm: bool | None               # None: no CNTLM service, so the UI hides it
    vhdx: dict[str, int] = field(default_factory=dict)


def cpu_percent(prev: tuple[int, float] | None, s: Sample) -> float | None:
    """CPU use between two samples from the jiffy counters (100 per second per CPU), or None without a baseline."""
    if not prev or s.jiffies < prev[0] or s.ts <= prev[1]:
        return None
    return min(100.0, (s.jiffies - prev[0]) / 100 / (s.ts - prev[1]) * 100 / s.ncpu)


# ---------------------------------------------------------------- engines

class SyncEngine(QObject):
    """Checks and syncs certificates across distros. With a `demo` fleet nothing calls wsl.exe."""

    refreshed = Signal(object)       # Snapshot
    log = Signal(str)
    busy = Signal(bool)              # True while a sync (not a background check) runs
    progress = Signal(int, int)      # done, total

    def __init__(self, demo: DemoFleet | None = None):
        super().__init__()
        self._lock = threading.Lock()
        self.certs: list[WinCert] = []
        self.demo = demo

    def refresh(self, wake: bool = False, sync: bool = False) -> None:
        """Start a check (and optionally a sync) on a worker thread. Ignored if one is already running."""
        threading.Thread(target=self.run_once, args=(wake, sync), daemon=True).start()

    def run_once(self, wake: bool = False, sync: bool = False) -> Snapshot | None:
        """Do one check, plus a sync if asked, and emit `refreshed`. Returns None if another round is running."""
        if not self._lock.acquire(blocking=False):
            return None
        if sync:
            self.busy.emit(True)
        try:
            self.certs = backend.read_windows_certs()
            win = {c.thumbprint for c in self.certs}
            statuses = self._statuses(win, wake or sync)
            if sync:
                wanted = ("outofsync", "error", "stopped") if self.demo else ("outofsync",)
                self._sync_all([s for s in statuses if s.state in wanted], win)
                statuses = self._statuses(win, True)
            snap = Snapshot(self.certs, statuses)
        except Exception as e:  # noqa: BLE001 - any failure is shown in the UI rather than killing the thread
            snap = Snapshot(self.certs, [], str(e))
        finally:
            if sync:
                self.busy.emit(False)
            self._lock.release()
        self.refreshed.emit(snap)
        return snap

    def _statuses(self, win: set[str], wake: bool) -> list[DistroStatus]:
        if self.demo:
            return self.demo.statuses(win)
        distros = backend.list_distros()
        with ThreadPoolExecutor(MAX_PARALLEL) as ex:
            return list(ex.map(lambda d: backend.check_distro(d[0], d[1], win, wake), distros))

    def _sync_all(self, todo: list[DistroStatus], win: set[str]) -> None:
        def one(s: DistroStatus) -> None:
            try:
                if self.demo:
                    self.demo.sync(s, win)
                else:
                    backend.sync_distro(s.name, self.certs)
                self.log.emit(f"ok    {s.name}: synchronised {len(win)} certificates")
            except Exception as e:  # noqa: BLE001 - one distro failing must not stop the others
                self.log.emit(f"fail  {s.name}: {e}")

        self.log.emit(f"syncing {len(todo)} distro(s), {MAX_PARALLEL} at a time")
        with ThreadPoolExecutor(MAX_PARALLEL) as ex:
            for n, _ in enumerate(ex.map(one, todo), 1):
                self.progress.emit(n, len(todo))


class HealthEngine(QObject):
    """Probes the running distros every few seconds, in parallel, and scans disks on request."""

    frame = Signal(object)                 # Frame
    disk = Signal(str, str, object, str)   # distro, path, (total_kb, entries) or None, error
    tools = Signal(str, object, str)       # distro, [ToolTrust] or None, error
    chain = Signal(str, object, str)       # distro, ChainVerdict or None, error

    def __init__(self, demo: DemoFleet | None = None, trust_url: str = DEFAULT_TRUST_URL, cntlm_port: int = 3128,
                 autostart: bool = True):
        super().__init__()
        self.demo, self.trust_url, self.cntlm_port = demo, trust_url, cntlm_port
        self.targets: list[str] = []
        self._last: dict[str, tuple[int, float]] = {}
        self._busy = False
        self._vhdx: dict[str, int] = {}
        self._vhdx_at = 0.0
        self.cntlm_present = bool(demo) or backend.cntlm_installed()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        if autostart:
            self.timer.start(HEALTH_POLL_MS)

    def set_targets(self, names: list[str]) -> None:
        """Set which distros to probe; the first time, poll straight away instead of waiting for the timer."""
        first = not self.targets
        self.targets = list(names)
        if first and names:
            self.poll()

    def poll(self) -> None:
        """Start one poll on a worker thread unless one is still running."""
        if self._busy or not self.targets:
            return
        self._busy = True
        threading.Thread(target=self.poll_once, daemon=True).start()

    def poll_once(self) -> Frame:
        """Probe every target once and emit `frame`."""
        try:
            up = self._cntlm()
            names = list(self.targets)
            if self.demo:
                samples = {n: self.demo.sample(n, up, HEALTH_POLL_MS / 1000) for n in names}
            else:
                with ThreadPoolExecutor(MAX_PARALLEL) as ex:
                    samples = dict(zip(names, ex.map(self._probe, names), strict=True))
            if time.time() - self._vhdx_at > VHDX_REFRESH_S:
                self._vhdx_at = time.time()
                self._vhdx = self.demo.vhdx(samples) if self.demo else backend.vhdx_sizes()
            f = Frame(samples, up, self._vhdx)
            self.frame.emit(f)
            return f
        finally:
            self._busy = False

    def scan_disk(self, name: str, path: str, hint_kb: float = 0) -> None:
        """Measure the children of `path` on a worker thread. On demand only: a full scan can take a while."""
        threading.Thread(target=self.scan_disk_once, args=(name, path, hint_kb), daemon=True).start()

    def scan_disk_once(self, name: str, path: str, hint_kb: float = 0) -> None:
        """Synchronous body of `scan_disk`; emits `disk` with the result or an error."""
        try:
            if self.demo:
                time.sleep(0.9)
                result = self.demo.disk_tree(name, path, hint_kb)
            else:
                result = backend.disk_scan(name, path)
            self.disk.emit(name, path, result, "")
        except Exception as e:  # noqa: BLE001 - shown in the disk view
            self.disk.emit(name, path, None, str(e)[:200])

    # ---------------------------------------------------------------- tool trust
    def check_tools(self, name: str) -> None:
        """Check which tools in a distro use the synced certificates, on a worker thread."""
        threading.Thread(target=self.check_tools_once, args=(name,), daemon=True).start()

    def check_tools_once(self, name: str) -> None:
        """Synchronous body of `check_tools`; emits `tools`."""
        try:
            if self.demo:
                result = self.demo.tools(name)
            else:
                result = trust.assess_tools(trust.parse_kv(backend.run_script(name, trust.TOOLS_SCRIPT, login=True)))
            self.tools.emit(name, result, "")
        except Exception as e:  # noqa: BLE001 - shown in the trust tab
            self.tools.emit(name, None, str(e)[:200])

    def fix_tools(self, name: str, tools: set[str]) -> None:
        """Wire `tools` in a distro to the system store, then check again. Runs on a worker thread."""
        threading.Thread(target=self.fix_tools_once, args=(name, set(tools)), daemon=True).start()

    def fix_tools_once(self, name: str, tools: set[str]) -> None:
        """Synchronous body of `fix_tools`."""
        try:
            if self.demo:
                self.demo.fix_tools(name, tools)
            else:
                backend.run_script(name, trust.fix_script(tools), root=True, timeout=180)
        except Exception as e:  # noqa: BLE001
            self.tools.emit(name, None, f"Fix failed: {str(e)[:180]}")
            return
        self.check_tools_once(name)

    def undo_tools(self, name: str) -> None:
        """Remove the tool fixes from a distro, then check again. Runs on a worker thread."""
        threading.Thread(target=self.undo_tools_once, args=(name,), daemon=True).start()

    def undo_tools_once(self, name: str) -> None:
        """Synchronous body of `undo_tools`."""
        try:
            if self.demo:
                self.demo.undo_tools(name)
            else:
                backend.run_script(name, trust.UNDO_SCRIPT, root=True, timeout=120)
        except Exception as e:  # noqa: BLE001
            self.tools.emit(name, None, f"Undo failed: {str(e)[:180]}")
            return
        self.check_tools_once(name)

    # ---------------------------------------------------------------- chain viewer
    def inspect_chain(self, name: str, url: str, windows: list[WinCert]) -> None:
        """Do a TLS handshake from inside a distro and explain the chain, on a worker thread."""
        threading.Thread(target=self.inspect_chain_once, args=(name, url, list(windows)), daemon=True).start()

    def inspect_chain_once(self, name: str, url: str, windows: list[WinCert]) -> None:
        """Synchronous body of `inspect_chain`; emits `chain`."""
        try:
            host, port = trust.split_url(url)
            if self.demo:
                report = self.demo.chain(name, url)
                windows = windows + self.demo.windows_roots()
            else:
                report = trust.parse_chain(host, port, backend.run_script(name, trust.chain_script(host, port),
                                                                           login=True, timeout=40))
            self.chain.emit(name, trust.judge_chain(report, windows), "")
        except Exception as e:  # noqa: BLE001
            self.chain.emit(name, None, str(e)[:200])

    def _cntlm(self) -> bool | None:
        if not self.cntlm_present:
            return None
        if self.demo:
            return self.demo.cntlm_up()
        return backend.port_open(self.cntlm_port)

    def _probe(self, name: str) -> Sample:
        s = backend.probe_distro(name, self.trust_url)
        prev, self._last[name] = self._last.get(name), (s.jiffies, s.ts)
        cpu = cpu_percent(prev, s)
        if cpu is not None:
            s.cpu = cpu
        return s
