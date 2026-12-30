"""Simulated distros for ``--demo N``: no wsl.exe calls, nothing on the machine is changed."""
from __future__ import annotations

import random
import time
from dataclasses import replace

from .backend import DistroStatus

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
        return [replace(s, installed=None if s.installed is None else set(s.installed)) for s in self._statuses]

    def sync(self, st: DistroStatus, win: set[str], delay: bool = True) -> None:
        """Pretend to sync one distro: afterwards it has exactly the Windows certificates."""
        if delay:
            time.sleep(self.rng.uniform(0.3, 0.9))
        for target in [st, *(s for s in self._statuses or [] if s.name == st.name)]:
            target.installed, target.missing, target.extra, target.error = set(win), 0, 0, ""
