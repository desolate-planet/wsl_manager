"""Reading the Windows certificate store and checking or syncing WSL distros.

Every call to wsl.exe and PowerShell goes through `_run`, which is the one thing the tests replace.
"""
from __future__ import annotations

import base64
import io
import json
import subprocess
import tarfile
import textwrap
import time
from dataclasses import dataclass, field

CREATE_NO_WINDOW = 0x08000000
DEST_DIR = "/usr/local/share/ca-certificates/wsl-certsync"   # the app's old name; kept so existing syncs still count


@dataclass(frozen=True)
class WinCert:
    """A trusted root certificate from the Windows store."""

    thumbprint: str
    subject: str
    der: bytes = field(repr=False, compare=False)

    @property
    def pem(self) -> bytes:
        """The certificate in PEM form, as update-ca-certificates expects it."""
        b64 = base64.b64encode(self.der).decode()
        body = "\n".join(textwrap.wrap(b64, 64))
        return f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n".encode()


@dataclass
class DistroStatus:
    """Whether one WSL distro has the Windows certificates."""

    name: str
    running: bool
    installed: set[str] | None = None   # thumbprints found in the distro; None if it was not checked
    missing: int = 0
    extra: int = 0
    error: str = ""

    @property
    def state(self) -> str:
        """``synced``, ``outofsync`` (needs a sync), ``error`` (could not check) or ``asleep``."""
        if self.error:
            return "error"
        if self.installed is None:
            return "asleep"
        return "synced" if self.missing == 0 and self.extra == 0 else "outofsync"


def _run(args: list[str], input: bytes | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    """Run a command without flashing a console window."""
    return subprocess.run(args, input=input, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)


def read_windows_certs() -> list[WinCert]:
    """Unexpired certificates from the LocalMachine and CurrentUser Root stores."""
    script = (
        "$ErrorActionPreference='Stop';"
        "$n=Get-Date;"
        "$c=@(Get-ChildItem Cert:\\LocalMachine\\Root;Get-ChildItem Cert:\\CurrentUser\\Root)"
        "|Where-Object{$_.NotAfter -gt $n}|Sort-Object Thumbprint -Unique|ForEach-Object{"
        "[pscustomobject]@{t=$_.Thumbprint;s=$_.Subject;r=[Convert]::ToBase64String($_.RawData)}};"
        "ConvertTo-Json -Compress -InputObject @($c)"
    )
    p = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip() or "PowerShell failed")
    return [WinCert(i["t"].upper(), i["s"], base64.b64decode(i["r"]))
            for i in json.loads(p.stdout.decode("utf-8-sig"))]


def list_distros() -> list[tuple[str, bool]]:
    """All installed distros as (name, running). wsl.exe prints UTF-16, which is decoded here."""
    def names(extra: list[str]) -> list[str]:
        p = _run(["wsl", "-l", "-q", *extra], timeout=20)
        text = p.stdout.decode("utf-16-le", errors="ignore").replace("\x00", "")
        return [n.strip() for n in text.splitlines() if n.strip()]

    running = set(names(["--running"]))
    return [(n, n in running) for n in names([])]


def check_distro(name: str, running: bool, win: set[str]) -> DistroStatus:
    """Compare the certificates synced into a running distro with the Windows set `win`.

    A distro that is not running is reported as asleep and is never started.
    """
    st = DistroStatus(name, running)
    if not running:
        return st
    try:
        p = _run(["wsl", "-d", name, "-u", "root", "--", "ls", "-1", DEST_DIR], timeout=60)
        out = p.stdout.decode(errors="replace").split()
        st.installed = {f[:-4].upper() for f in out if f.endswith(".crt")} if p.returncode == 0 else set()
        st.missing = len(win - st.installed)
        st.extra = len(st.installed - win)
    except Exception as e:  # noqa: BLE001 - reported as "could not check"
        st.error = str(e)
    return st


def sync_distro(name: str, certs: list[WinCert]) -> None:
    """Replace the synced certificate set in the distro with exactly `certs`, then rebuild its trust store."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for c in certs:
            data = c.pem
            info = tarfile.TarInfo(f"{c.thumbprint}.crt")
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    cmd = f"mkdir -p {DEST_DIR} && rm -f {DEST_DIR}/*.crt && tar -x -C {DEST_DIR} && update-ca-certificates"
    p = _run(["wsl", "-d", name, "-u", "root", "--", "sh", "-c", cmd], input=buf.getvalue(), timeout=300)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).decode(errors="replace").strip()[-300:])


# ---------------------------------------------------------------- health and logs

@dataclass
class Sample:
    """One health reading from a running distro."""

    ts: float = 0.0
    cpu: float = 0.0          # percent of the WSL VM's CPU used by this distro's processes
    mem_pct: float = 0.0      # of the WSL VM's memory
    mem_mb: float = 0.0
    disk_pct: float = 0.0
    uptime: int = 0           # seconds
    procs: int = 0
    jiffies: int = 0          # CPU time counter, for working out `cpu` between two readings
    ncpu: int = 1
    error: str = ""


# Read-only; sent on stdin so nothing is quoted on a command line.
_PROBE = r"""
awk '{printf "up=%d\n",$1}' /proc/uptime
awk '/MemTotal/{printf "memtotal=%d\n",$2/1024}' /proc/meminfo
ps -eo rss= 2>/dev/null | awk '{m+=$1;n++} END{printf "mem=%.0f\nprocs=%d\n",m/1024,n}'
cat /proc/[0-9]*/stat 2>/dev/null | awk '{t+=$14+$15} END{printf "jiffies=%d\n",t}'
df -P / | awk 'NR==2{gsub("%","",$5);print "disk="$5}'
echo "ncpu=$(nproc 2>/dev/null || echo 1)"
"""


def probe_distro(name: str) -> Sample:
    """Take one health reading inside a running distro."""
    s = Sample(ts=time.time())
    try:
        p = _run(["wsl", "-d", name, "--", "sh", "-s"], input=_PROBE.encode(), timeout=25)
        kv = dict(line.split("=", 1) for line in p.stdout.decode(errors="replace").splitlines() if "=" in line)
        num = lambda k, d=0.0: float(kv.get(k, "").strip() or d)  # noqa: E731
        s.uptime, s.procs, s.jiffies = int(num("up")), int(num("procs")), int(num("jiffies"))
        s.mem_mb, s.disk_pct, s.ncpu = num("mem"), num("disk"), max(int(num("ncpu", 1)), 1)
        s.mem_pct = 100 * s.mem_mb / max(num("memtotal", 1), 1)
        if "up" not in kv:
            s.error = "no reading"
    except Exception as e:  # noqa: BLE001 - shown on the distro's card
        s.error = str(e)
    return s


_LOGS = """
for s in journal dmesg syslog; do
  echo "##SRC $s"
  case $s in
    journal) journalctl --no-pager -o short -n {n} 2>/dev/null ;;
    dmesg)   dmesg 2>/dev/null | tail -n {n} ;;
    syslog)  [ -f /var/log/syslog ] && tail -n {n} /var/log/syslog ;;
  esac
done
"""


def fetch_logs(name: str, lines: int = 300) -> list[tuple[str, str]]:
    """Recent lines from the distro's journal, kernel log and syslog, as (source, text). Read-only; runs as root."""
    p = _run(["wsl", "-d", name, "-u", "root", "--", "sh", "-s"], input=_LOGS.format(n=int(lines)).encode(),
             timeout=60)
    out: list[tuple[str, str]] = []
    src = "log"
    for line in p.stdout.decode(errors="replace").splitlines():
        if line.startswith("##SRC "):
            src = line[6:].strip()
        elif line.strip() and not line.startswith("-- No entries --"):
            out.append((src, line))
    return out
