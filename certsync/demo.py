"""Simulated WSL fleet for ``--demo N``: no wsl.exe calls, nothing on the machine is changed.

Every simulated distro has one :class:`Profile`, derived from its name, which all screens share. A distro whose
profile has bad certificates therefore fails its TLS check on the Health tab *and* has certificate errors in its logs.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field, replace

from .backend import DistroStatus, Sample, WinCert
from .trust import SYSTEM_BUNDLE, ChainCert, ChainReport, ToolTrust, assess_tools, split_url

NAMES = ["stephen-munro-wsl", "alex-dev-wsl", "platform-team-ubuntu", "ci-runner-debian",
         "priya-data-science", "build-agent-24.04", "jamie-kali-lab", "payments-api-dev",
         "docker-desktop-data", "sre-toolbox-wsl", "mobile-android-build", "k8s-sandbox-wsl",
         "security-research", "legacy-python-3.8", "frontend-node-20", "ml-gpu-workstation"]
APPS = ["node", "java", "python3", "dockerd", "code-server", "postgres", "chrome", "rust-analyzer", "gopls",
        "containerd", "sshd", "bash", "ollama", "jupyter-lab", "redis-server", "gradle"]
DIRS = ["node_modules", ".cache", "lib", "share", "docker", "projects", "go", "venv", ".npm", "build", "logs",
        "data", "target", "models", "datasets", ".cargo", "site-packages", "images", "backups", "src"]
ROOT_DIRS = ["usr", "var", "home", "opt", "snap", "root", "lib", "etc", "tmp", "srv", "bin"]
PROXY = "http://127.0.0.1:3128"
CORP_ROOT = "CN=Corp Root CA G3, O=Example Corp, C=GB"
CORP_ROOT_SHA1 = "0D3CA1D2F09E5B7C6A41E8F2B9D07C3E5A6F1B24"
PUBLIC_ROOT = "CN=ISRG Root X1, O=Internet Security Research Group, C=US"
PUBLIC_ROOT_SHA1 = "CABD2A79A1076A31F21D253635CB039D4329A5E8"


@dataclass
class Profile:
    """Fixed traits of one simulated distro plus the values that drift between samples."""

    cpu: float
    mem: float
    disk: float
    proxy: bool
    badcert: bool
    blocked: bool
    uptime: int
    procs: int
    drift: float
    gap: float                       # VHDX size divided by space used inside
    apps: list[str] = field(default_factory=list)
    sizes: list[float] = field(default_factory=list)
    traits: list[str] = field(default_factory=list)  # log problems: cert, disk, oom, dns, clock
    installed: dict[str, bool] = field(default_factory=dict)  # which developer tools exist in the distro
    certifi: bool = False
    fixed: set[str] = field(default_factory=set)             # tools wired to the system store by "Fix tools"

    @classmethod
    def for_name(cls, name: str) -> "Profile":
        """Build the profile deterministically from the distro name."""
        r = random.Random(name)
        p = cls(cpu=r.uniform(3, 45), mem=r.uniform(4, 60), disk=r.uniform(25, 93), proxy=r.random() < 0.75,
                badcert=r.random() < 0.3 or "stephen" in name.lower(), blocked=r.random() < 0.3,
                uptime=r.randint(600, 900000), procs=r.randint(18, 140), drift=r.uniform(0.5, 1.6),
                gap=r.choice([1.05, 1.1, 1.2, 1.6, 2.4]), apps=r.sample(APPS, r.randint(6, 9)),
                sizes=[r.uniform(40, 900) for _ in range(9)])
        x = random.Random(f"{name}:x")
        stephen = "stephen" in name.lower()
        p.traits = [t for t, on in (("cert", p.badcert), ("disk", p.disk >= 88), ("oom", x.random() < 0.1),
                                    ("dns", x.random() < 0.08), ("clock", x.random() < 0.05 or stephen)) if on]
        k = random.Random(f"{name}:tools")
        p.installed = {"curl": True, "git": k.random() < 0.9, "python": k.random() < 0.85 or stephen,
                       "node": k.random() < 0.55 or stephen, "java": k.random() < 0.35 or stephen}
        p.certifi = k.random() < 0.75 or stephen
        return p


class DemoFleet:
    """The simulated distros. One instance is shared by the sync engine, health engine and logs page."""

    def __init__(self, size: int, rng: random.Random | None = None):
        self.size = size
        self.rng = rng or random.Random()
        self._profiles: dict[str, Profile] = {}
        self._statuses: list[DistroStatus] | None = None

    def profile(self, name: str) -> Profile:
        """The (cached) profile for a distro."""
        if name not in self._profiles:
            self._profiles[name] = Profile.for_name(name)
        return self._profiles[name]

    # ---------------------------------------------------------------- sync tab
    def statuses(self, win: set[str]) -> list[DistroStatus]:
        """Sync status of every simulated distro, as copies so earlier snapshots never change.

        The fleet is fixed on the first call; check latencies jitter on every call.
        """
        if self._statuses is None:
            rnd = random.Random(7)
            out = []
            for i in range(self.size):
                name = NAMES[i] if i < len(NAMES) else f"{rnd.choice(NAMES)}-{i + 1}"
                r = rnd.random()
                st = DistroStatus(name, running=r < 0.8, check_ms=rnd.uniform(120, 900))
                if r < 0.55:
                    st.installed = set(win)
                elif r < 0.8:
                    st.installed = set(list(win)[: len(win) - rnd.randint(1, 20)])
                    st.missing = len(win) - len(st.installed)
                elif r < 0.84:
                    st.error = "timed out talking to distro"
                out.append(st)
            self._statuses = out
        for st in self._statuses:
            st.check_ms = max(60, st.check_ms * self.rng.uniform(0.85, 1.15))
        return [replace(st, installed=None if st.installed is None else set(st.installed)) for st in self._statuses]

    def sync(self, st: DistroStatus, win: set[str], delay: bool = True) -> None:
        """Pretend to sync one distro: it, and the fleet's record of it, end up with exactly the Windows set.

        The system store is fixed by this, so the TLS check passes afterwards. Tools with their own store are not.
        """
        if delay:
            time.sleep(self.rng.uniform(0.15, 0.5))
        self.profile(st.name).badcert = False
        for target in [st, *(s for s in self._statuses or [] if s.name == st.name)]:
            target.installed, target.missing, target.extra, target.error = set(win), 0, 0, ""

    @staticmethod
    def initial_known(current: set[str]) -> set[str]:
        """The 'already seen' certificate set at start-up, missing three, so the new-certificate alert shows."""
        return set(sorted(current)[3:])

    # ---------------------------------------------------------------- health tab
    def sample(self, name: str, cntlm_up: bool | None, poll_s: float = 3.0) -> Sample:
        """One health reading. CPU and memory drift a little each call; occasional CPU spikes decay."""
        p = self.profile(name)
        spike = self.rng.random() < 0.05
        p.cpu = min(98, max(1, p.cpu + self.rng.gauss(0, 5 * p.drift) + (35 if spike else 0)))
        p.cpu -= max(0, p.cpu - 50) * 0.15
        p.mem = min(95, max(2, p.mem + self.rng.gauss(0, 0.8)))
        p.uptime += int(poll_s)
        now = time.time()
        top = sorted(((a, max(8.0, sz * (1 + 0.04 * math.sin(now / 7 + i))))
                      for i, (a, sz) in enumerate(zip(p.apps, p.sizes, strict=False))), key=lambda x: -x[1])
        s = Sample(ts=now, cpu=p.cpu, mem_pct=p.mem, mem_mb=p.mem * 160, procs=p.procs, disk_pct=p.disk,
                   uptime=p.uptime, proxy=PROXY if p.proxy else "", used_mb=p.disk * 1100, top=top[:8])
        if p.badcert:
            s.trust, s.trust_reason = "fail", "cert"
        elif (p.proxy and cntlm_up is False) or (not p.proxy and p.blocked):
            s.trust, s.trust_reason = "fail", "network"
        else:
            s.trust, s.trust_ms = "ok", self.rng.uniform(90, 420)
        return s

    def vhdx(self, samples: dict[str, Sample]) -> dict[str, int]:
        """Simulated ext4.vhdx sizes in bytes; some are much bigger than the space used, to show reclaimable space."""
        return {n: int(max(s.used_mb, 1) * 1048576 * self.profile(n).gap) for n, s in samples.items()}

    @staticmethod
    def cntlm_up(now: float | None = None) -> bool:
        """Simulated proxy outage: off for 20 seconds out of every 90."""
        return ((time.time() if now is None else now) % 90) < 70

    def disk_tree(self, name: str, path: str, hint_kb: float = 0) -> tuple[float, list[tuple[str, str, float]]]:
        """Simulated ``disk_scan`` result: (total kB, [(folder, path, kB)]), deterministic per path."""
        r = random.Random(f"{name}:{path}")
        if path == "/":
            total = max(self.profile(name).disk, 5) * 1100 * 1024
            names = r.sample(ROOT_DIRS, r.randint(7, len(ROOT_DIRS)))
        else:
            total = hint_kb or r.uniform(2e5, 6e6)
            names = r.sample(DIRS, r.randint(5, 11))
        weights = sorted((r.lognormvariate(0, 0.9) for _ in names), reverse=True)
        share = total * 0.96 / sum(weights)
        base = path.rstrip("/")
        return total, [(n, f"{base}/{n}", w * share) for n, w in zip(names, weights, strict=True)]

    # ---------------------------------------------------------------- trust tab
    def tools(self, name: str) -> list[ToolTrust]:
        """Simulated tool check, judged by the same rules as a real one."""
        p = self.profile(name)
        yn = lambda on: "yes" if on else "no"  # noqa: E731
        kv = {"bundle": "yes", "curl": "yes", "git": yn(p.installed["git"]), "python": yn(p.installed["python"]),
              "python_certifi": "/usr/lib/python3/dist-packages/certifi/cacert.pem" if p.certifi else "",
              "requests_ca": SYSTEM_BUNDLE if "python" in p.fixed else "", "node": yn(p.installed["node"]),
              "node_extra": SYSTEM_BUNDLE if "node" in p.fixed else "", "java": yn(p.installed["java"]),
              "java_syncs": "no", "synced": "52", "java_ours": "52" if "java" in p.fixed else "0",
              "profile": yn(bool(p.fixed & {"python", "node"}))}
        return assess_tools(kv)

    def fix_tools(self, name: str, tools: set[str]) -> None:
        """Pretend to wire `tools` to the system store."""
        time.sleep(0.6)
        self.profile(name).fixed |= set(tools)

    def undo_tools(self, name: str) -> None:
        """Pretend to remove the tool fixes."""
        self.profile(name).fixed.clear()

    def chain(self, name: str, url: str) -> ChainReport:
        """Simulated handshake: a company chain whose root is missing in distros with bad certificates."""
        time.sleep(0.7)
        host, port = split_url(url)
        if self.profile(name).badcert:
            return ChainReport(host, port, [
                ChainCert(f"CN={host}", "CN=Corp Issuing CA 02,O=Example Corp,C=GB", "A1" * 20,
                          "Mar 14 09:00:00 2026 GMT"),
                ChainCert("CN=Corp Issuing CA 02,O=Example Corp,C=GB", "CN=Corp Root CA G3,O=Example Corp,C=GB",
                          "B2" * 20, "Jan  1 00:00:00 2031 GMT")],
                verify_code=20, verify_text="unable to get local issuer certificate")
        return ChainReport(host, port, [
            ChainCert(f"CN={host}", "CN=R11,O=Let's Encrypt,C=US", "C3" * 20, "Feb 20 12:00:00 2026 GMT"),
            ChainCert("CN=R11,O=Let's Encrypt,C=US", "CN=ISRG Root X1,O=Internet Security Research Group,C=US",
                      "D4" * 20, "Mar 12 23:59:59 2027 GMT")],
            verify_code=0, verify_text="ok", root_in_distro=PUBLIC_ROOT_SHA1)

    @staticmethod
    def windows_roots() -> list[WinCert]:
        """Roots the simulated Windows store holds in addition to the real ones."""
        return [WinCert(CORP_ROOT_SHA1, CORP_ROOT, "2040-01-01", b""),
                WinCert(PUBLIC_ROOT_SHA1, PUBLIC_ROOT, "2035-06-04", b"")]

    # ---------------------------------------------------------------- logs tab
    def logs(self, name: str, after_sync: bool = False) -> list[tuple[str, str]]:
        """Simulated (source, line) log for a distro, with problem lines for its traits.

        With ``after_sync`` a few more lines are appended, as if written after a certificate sync. Some problems
        survive it, the way tools with their own trust store keep failing.
        """
        traits = self.profile(name).traits
        r = random.Random(name)
        out: list[tuple[str, str]] = []
        ts = 0.0
        for _ in range(r.randint(180, 260)):
            src = r.choice(["dmesg", "syslog", "syslog", "apt"])
            text = r.choice(ROUTINE[src])
            if src == "dmesg":
                ts += r.uniform(0.2, 12)
                text = f"[{ts:10.6f}] {text}"
            elif src == "syslog":
                text = f"{_clock(r, 6, 16)} {name[:12]} {text}"
            out.append((src, text))
        for t in traits:
            for src, text in PROBLEMS[t]:
                for _ in range(r.randint(1, 3)):
                    out.insert(r.randint(len(out) // 3, len(out)), (src, _stamp(r, src, name, 9, 16, 5000) + text))
        if after_sync:
            r2 = random.Random(f"{name}:after")
            for _ in range(r2.randint(25, 40)):
                src = r2.choice(["dmesg", "syslog", "syslog"])
                out.append((src, _stamp(r2, src, name, 17, 17, 9000) + r2.choice(ROUTINE[src])))
            for t in traits:
                survives = (t == "cert" and ("stephen" in name.lower() or r2.random() < 0.35)) or r2.random() < 0.15
                if survives:
                    # pip and npm keep their own CA lists, so they still fail after a sync
                    src, text = PROBLEMS[t][1 + 3 * r2.randint(0, 1)] if t == "cert" else PROBLEMS[t][0]
                    out.extend([(src, _stamp(r2, src, name, 17, 17, 9000) + text)] * r2.randint(1, 3))
        return out


def _clock(r: random.Random, h0: int, h1: int) -> str:
    return f"Dec 30 {r.randint(h0, h1):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}"


def _stamp(r: random.Random, src: str, name: str, h0: int, h1: int, t0: float) -> str:
    """Timestamp prefix in the style of each log source."""
    if src == "syslog":
        return f"{_clock(r, h0, h1)} {name[:12]} "
    if src == "dmesg":
        return f"[{r.uniform(t0, t0 + 900):10.6f}] "
    return ""


ROUTINE = {  # everyday log lines that are not problems
    "dmesg": ["hv_vmbus: registering driver hv_storvsc", "EXT4-fs (sdc): mounted filesystem with ordered data mode",
              "WSL (1) ERROR: CheckConnection: getaddrinfo() failed: -5",
              "scsi 0:0:0:1: Direct-Access Msft Virtual Disk",
              "hv_pci: PCI Express Root Complex registered", "Adding 4194304k swap on /dev/sdb. Priority:-2",
              "WSL2: Performing memory compaction", "init: (1) ERROR: UtilCreateProcessAndWait:665 /bin/mount failed"],
    "syslog": ["systemd[1]: Started Daily apt download activities.",
               "systemd[1]: Starting Daily apt upgrade and clean activities...",
               "CRON[2381]: (root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)",
               "systemd[1]: Finished Daily apt upgrade and clean activities.",
               "systemd-resolved[212]: Using system hostname",
               "systemd[1]: Started Session 4 of User dev.", "sshd[1204]: Accepted publickey for dev from 127.0.0.1"],
    "apt": ["Preparing to unpack .../libssl3_3.0.13-0ubuntu3.4_amd64.deb ...",
            "Setting up ca-certificates (20240203) ...",
            "Updating certificates in /etc/ssl/certs...", "0 added, 0 removed; done.",
            "Processing triggers for man-db (2.12.0-4build2) ..."],
}

PROBLEMS = {
    "cert": [("syslog", "curl: (60) SSL certificate problem: unable to get local issuer certificate"),
             ("syslog", "pip._vendor.urllib3.exceptions.SSLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify "
                        "failed: unable to get local issuer certificate (_ssl.c:1006)"),
             ("syslog", "fatal: unable to access 'https://git.internal.example/platform/api.git/': server certificate "
                        "verification failed. CAfile: /etc/ssl/certs/ca-certificates.crt CRLfile: none"),
             ("apt", "Err:3 https://mirror.internal.example/ubuntu noble InRelease  Certificate verification failed: "
                     "The certificate is NOT trusted."),
             ("syslog", "npm ERR! code UNABLE_TO_GET_ISSUER_CERT_LOCALLY"),
             ("syslog", "Error response from daemon: Get \"https://registry.internal.example/v2/\": tls: failed to "
                        "verify certificate: x509: certificate signed by unknown authority")],
    "disk": [("dmesg", "EXT4-fs (sdc): ext4_write_inode: No space left on device"),
             ("syslog", "tar: node_modules/.cache/babel/9f2a.json: Cannot write: No space left on device"),
             ("apt", "dpkg: error processing archive /var/cache/apt/archives/linux-firmware.deb (--unpack): "
                     "cannot copy extracted data: No space left on device")],
    "oom": [("dmesg", "Out of memory: Killed process 4411 (java) total-vm:9421312kB, anon-rss:6021488kB"),
            ("dmesg", "oom_reaper: reaped process 4411 (java), now anon-rss:0kB"),
            ("syslog", "systemd[1]: gradle-daemon.service: Main process exited, code=exited, status=137")],
    "dns": [("syslog", "curl: (6) Could not resolve host: registry.internal.example"),
            ("syslog", "ping: github.com: Temporary failure in name resolution")],
    "clock": [("syslog", "curl: (60) SSL certificate problem: certificate is not yet valid"),
              ("syslog", "chronyd[311]: System clock wrong by 1814.3 seconds")],
}
