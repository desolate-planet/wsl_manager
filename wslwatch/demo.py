"""Simulated distros for ``--demo N``: no wsl.exe calls, nothing on the machine is changed."""
from __future__ import annotations

import random
import time
from dataclasses import replace

from .backend import DistroStatus, Sample

NAMES = ["stephen-munro-wsl", "alex-dev-wsl", "platform-team-ubuntu", "ci-runner-debian",
         "priya-data-science", "build-agent-24.04", "jamie-kali-lab", "payments-api-dev",
         "docker-desktop-data", "sre-toolbox-wsl", "mobile-android-build", "k8s-sandbox-wsl",
         "security-research", "legacy-python-3.8", "frontend-node-20", "ml-gpu-workstation"]


class DemoFleet:
    """A fixed set of simulated distros: most in sync, a few needing a sync, some asleep."""

    def __init__(self, size: int, rng: random.Random | None = None):
        self.size = size
        self.rng = rng or random.Random()
        self._statuses: list[DistroStatus] | None = None
        self._win: set[str] = set()
        self._load: dict[str, list] = {}
        self.pause = 1.0                 # scales the pretend delays; tests set 0

    def statuses(self, win: set[str]) -> list[DistroStatus]:
        """Status of every simulated distro, as copies so earlier snapshots never change."""
        if self._statuses is None:
            rnd = random.Random(7)
            out = []
            for i in range(self.size):
                name = NAMES[i] if i < len(NAMES) else f"{rnd.choice(NAMES)}-{i + 1}"
                r = rnd.random()
                st = DistroStatus(name, running=r < 0.8)
                if r < 0.55:
                    st.installed = set(win)
                elif r < 0.8:
                    st.installed = set(sorted(win)[: max(len(win) - rnd.randint(1, 20), 0)])
                    st.missing = len(win) - len(st.installed)
                out.append(st)
            self._statuses = out
        self._win = set(win)
        return [replace(s, installed=None if s.installed is None or not s.running else set(s.installed),
                        missing=s.missing if s.running else 0) for s in self._statuses]

    def sync(self, st: DistroStatus, win: set[str], delay: bool = True) -> None:
        """Pretend to sync one distro: afterwards it has exactly the Windows certificates."""
        if delay:
            time.sleep(self.rng.uniform(0.3, 0.9))
        for target in [st, *(s for s in self._statuses or [] if s.name == st.name)]:
            target.installed, target.missing, target.extra, target.error = set(win), 0, 0, ""

    # ---------------------------------------------------------------- managing distros
    def _find(self, name: str) -> DistroStatus:
        for s in self._statuses or []:
            if s.name == name:
                return s
        raise RuntimeError(f"There is no distro called {name}")

    def _wait(self, seconds: float):
        time.sleep(seconds * self.pause)

    def start_distro(self, name: str) -> None:
        """Pretend to start a distro. One that was never checked comes up in sync."""
        self._wait(0.8)
        st = self._find(name)
        st.running = True
        if st.installed is None:
            st.installed = set(self._win)

    def open_tools(self) -> list[str]:
        """Every way to open a distro."""
        return ["terminal", "files", "vscode"]

    def open_distro(self, name: str, kind: str) -> None:
        """Pretend to open a distro: no window appears, but it wakes up as a real one would."""
        self._wait(0.3)
        st = self._find(name)
        st.running = True
        if st.installed is None:
            st.installed = set(self._win)

    def stop_distro(self, name: str) -> None:
        """Pretend to stop a distro."""
        self._wait(0.5)
        self._find(name).running = False

    def stop_all(self) -> None:
        """Pretend to shut WSL down."""
        self._wait(1.5)
        for s in self._statuses or []:
            s.running = False

    def delete_distro(self, name: str) -> None:
        """Pretend to delete a distro."""
        self._wait(1.0)
        self._statuses.remove(self._find(name))

    def online_distros(self) -> list[tuple[str, str]]:
        """A fixed catalogue."""
        self._wait(0.6)
        return list(CATALOGUE)

    def install_distro(self, base: str, name: str) -> None:
        """Pretend to install `base` as `name`. It arrives asleep, as a real --no-launch install does."""
        self._wait(3.0)
        self._add(name)

    def clone_distro(self, source: str, name: str) -> None:
        """Pretend to copy `source` as `name`."""
        self._find(source)
        self._wait(2.0)
        self._add(name)

    def _add(self, name: str):
        if self._statuses is None:
            self._statuses = []
        if any(s.name.lower() == name.lower() for s in self._statuses):
            raise RuntimeError(f"There is already a distro called {name}")
        self._statuses.append(DistroStatus(name, running=False, installed=set(), missing=len(self._win)))

    def add_certs(self, name: str) -> None:
        """Pretend to give a new distro the Windows certificates."""
        self._wait(0.6)
        st = self._find(name)
        st.installed, st.missing, st.extra = set(self._win), 0, 0

    # ---------------------------------------------------------------- health and logs
    def sample(self, name: str) -> Sample:
        """A health reading that drifts a little each time, with the occasional CPU spike."""
        r = random.Random(name)
        base = self._load.setdefault(name, [r.uniform(4, 35), r.uniform(8, 55), r.uniform(20, 92),
                                            r.randint(900, 400000)])
        base[0] = min(95, max(1, base[0] + self.rng.gauss(0, 4) + (30 if self.rng.random() < 0.04 else 0)))
        base[0] -= max(0, base[0] - 40) * 0.2
        base[1] = min(92, max(3, base[1] + self.rng.gauss(0, 0.6)))
        base[3] += 3
        return Sample(ts=time.time(), cpu=base[0], mem_pct=base[1], mem_mb=base[1] * 160, disk_pct=base[2],
                      uptime=base[3], procs=r.randint(20, 140))

    def logs(self, name: str) -> list[tuple[str, str]]:
        """A believable recent log, with a few real-looking problems in some distros."""
        r = random.Random(f"{name}:logs")
        out = []
        for i in range(r.randint(140, 220)):
            src = r.choice(["journal", "journal", "dmesg"])
            text = r.choice(ROUTINE[src])
            stamp = f"Dec 30 {9 + i // 30:02d}:{(i * 7) % 60:02d}:{r.randint(0, 59):02d} {name[:14]} " \
                if src == "journal" else f"[{i * 3.7:10.6f}] "
            out.append((src, stamp + text))
        for src, text in r.sample(PROBLEMS, r.randint(0, 4)):
            out.insert(r.randint(len(out) // 2, len(out)), (src, f"Dec 30 11:{r.randint(0, 59):02d}:00 "
                                                                f"{name[:14]} {text}" if src == "journal" else
                                                                f"[{r.uniform(400, 700):10.6f}] {text}"))
        return out


CATALOGUE = [("Ubuntu", "Ubuntu"), ("Ubuntu-24.04", "Ubuntu 24.04 LTS"), ("Ubuntu-22.04", "Ubuntu 22.04 LTS"),
             ("Debian", "Debian GNU/Linux"), ("kali-linux", "Kali Linux Rolling"),
             ("openSUSE-Tumbleweed", "openSUSE Tumbleweed"), ("AlmaLinux-9", "AlmaLinux OS 9")]
ROUTINE = {
    "journal": ["systemd[1]: Started Daily apt download activities.", "systemd[1]: Started Session 4 of User dev.",
                "CRON[2381]: (root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)",
                "systemd-resolved[212]: Using system hostname", "sshd[1204]: Accepted publickey for dev",
                "systemd[1]: Finished Daily apt upgrade and clean activities."],
    "dmesg": ["hv_vmbus: registering driver hv_storvsc", "EXT4-fs (sdc): mounted filesystem with ordered data mode",
              "hv_pci: PCI Express Root Complex registered", "Adding 4194304k swap on /dev/sdb. Priority:-2",
              "WSL2: Performing memory compaction"],
}
PROBLEMS = [
    ("journal", "curl: (60) SSL certificate problem: unable to get local issuer certificate"),
    ("journal", "pip: SSLError: CERTIFICATE_VERIFY_FAILED, certificate verify failed"),
    ("dmesg", "EXT4-fs warning (device sdc): ext4_dx_add_entry: directory index full"),
    ("journal", "dockerd[812]: level=warning msg=\"failed to resolve registry.internal.example\""),
    ("dmesg", "Out of memory: Killed process 4411 (java) total-vm:9421312kB"),
    ("journal", "systemd[1]: gradle-daemon.service: Main process exited, code=exited, status=137"),
]
