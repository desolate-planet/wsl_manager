"""Windows certificate store reading and WSL synchronisation."""
from __future__ import annotations

import base64
import io
import json
import re
import shlex
import socket
import subprocess
import tarfile
import textwrap
import time
from dataclasses import dataclass, field
from datetime import datetime

CREATE_NO_WINDOW = 0x08000000
DEST_DIR = "/usr/local/share/ca-certificates/wsl-certsync"


@dataclass(frozen=True)
class WinCert:
    """A trusted root certificate from the Windows store."""

    thumbprint: str
    subject: str
    not_after: str
    der: bytes = field(repr=False, compare=False)

    @property
    def pem(self) -> bytes:
        """The certificate in PEM form, as update-ca-certificates expects it."""
        b64 = base64.b64encode(self.der).decode()
        body = "\n".join(textwrap.wrap(b64, 64))
        return f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n".encode()


@dataclass
class DistroStatus:
    """Certificate sync state of one WSL distro."""

    name: str
    running: bool
    installed: set[str] | None = None  # None = not checked (distro stopped)
    missing: int = 0
    extra: int = 0
    error: str = ""
    check_ms: float = 0.0

    @property
    def state(self) -> str:
        """One of ``synced``, ``outofsync``, ``error`` or ``stopped`` (not checked)."""
        if self.error:
            return "error"
        if self.installed is None:
            return "stopped"
        return "synced" if self.missing == 0 and self.extra == 0 else "outofsync"


def _run(args: list[str], input: bytes | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    """Run a command without flashing a console window. Every wsl.exe and PowerShell call goes through here."""
    return subprocess.run(args, input=input, capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW)


def read_windows_certs() -> list[WinCert]:
    """Valid certificates from the CurrentUser and LocalMachine Root stores."""
    script = (
        "$ErrorActionPreference='Stop';"
        "$n=Get-Date;"
        "$c=@(Get-ChildItem Cert:\\LocalMachine\\Root;Get-ChildItem Cert:\\CurrentUser\\Root)"
        "|Where-Object{$_.NotAfter -gt $n}|Sort-Object Thumbprint -Unique|ForEach-Object{"
        "[pscustomobject]@{t=$_.Thumbprint;s=$_.Subject;e=$_.NotAfter.ToString('yyyy-MM-dd');"
        "r=[Convert]::ToBase64String($_.RawData)}};"
        "ConvertTo-Json -Compress -InputObject @($c)"
    )
    p = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip() or "PowerShell failed")
    return [WinCert(i["t"].upper(), i["s"], i["e"], base64.b64decode(i["r"]))
            for i in json.loads(p.stdout.decode("utf-8-sig"))]


def list_distros() -> list[tuple[str, bool]]:
    """All installed distros as (name, running). wsl.exe prints UTF-16, which is decoded here."""
    def names(extra: list[str]) -> list[str]:
        p = _run(["wsl", "-l", "-q", *extra], timeout=20)
        text = p.stdout.decode("utf-16-le", errors="ignore").replace("\x00", "")
        return [n.strip() for n in text.splitlines() if n.strip()]

    running = set(names(["--running"]))
    return [(n, n in running) for n in names([])]


def check_distro(name: str, running: bool, win: set[str], wake: bool = False) -> DistroStatus:
    """Compare the certificates synced into a distro with the Windows set `win`.

    A stopped distro is left asleep (state ``stopped``) unless `wake` is true."""
    st = DistroStatus(name, running)
    if not running and not wake:
        return st
    t0 = datetime.now()
    try:
        p = _run(["wsl", "-d", name, "-u", "root", "--", "ls", "-1", DEST_DIR], timeout=60)
        st.running = True
        out = p.stdout.decode(errors="replace").split()
        st.installed = {f[:-4].upper() for f in out if f.endswith(".crt")} if p.returncode == 0 else set()
        st.missing = len(win - st.installed)
        st.extra = len(st.installed - win)
    except Exception as e:  # noqa: BLE001 - surface any failure in the UI
        st.error = str(e)
    st.check_ms = (datetime.now() - t0).total_seconds() * 1000
    return st


@dataclass
class Sample:
    """One health reading from a running distro."""

    ts: float = 0.0
    cpu: float = 0.0          # percent of the whole VM's CPU used by this distro's processes
    mem_mb: float = 0.0       # resident memory of this distro's processes
    mem_pct: float = 0.0      # of the WSL VM's total memory
    procs: int = 0
    disk_pct: float = 0.0
    uptime: int = 0
    proxy: str = ""
    trust: str = "unknown"    # ok | fail | unknown
    trust_reason: str = ""    # cert | network
    trust_ms: float = 0.0
    jiffies: int = 0
    ncpu: int = 1
    used_mb: float = 0.0
    top: list = field(default_factory=list)  # [(process name, MB)] heaviest first
    error: str = ""


# Runs inside the distro (sent on stdin, so no shell quoting is involved). Read-only apart from one HTTPS request.
_PROBE = r"""
awk '{printf "up=%d\n",$1}' /proc/uptime
awk '/MemTotal/{printf "memtotal=%d\n",$2/1024}' /proc/meminfo
ps -eo rss= 2>/dev/null | awk '{m+=$1;n++} END{printf "mem=%.0f\nprocs=%d\n",m/1024,n}'
cat /proc/[0-9]*/stat 2>/dev/null | awk '{t+=$14+$15} END{printf "jiffies=%d\n",t}'
df -P / | awk 'NR==2{gsub("%","",$5);print "disk="$5}'
df -P -k / | awk 'NR==2{printf "dfused=%d\n",$3/1024}'
ps -eo rss=,comm= --sort=-rss 2>/dev/null | head -n 60 | sed 's/^ */proc=/'
echo "ncpu=$(nproc 2>/dev/null || echo 1)"
echo "proxy=${https_proxy:-${HTTPS_PROXY:-${http_proxy:-$HTTP_PROXY}}}"
if command -v curl >/dev/null 2>&1; then
  out=$(curl -sS -o /dev/null -m 6 -w '%{http_code} %{time_total}' "$TRUST_URL" 2>&1)
  echo "trust_rc=$?"
  echo "trust_out=$out"
fi
"""
_CERT_RCS = {35, 51, 58, 60, 77, 82, 83}  # curl exit codes meaning "TLS/certificate problem"


def probe_distro(name: str, trust_url: str) -> Sample:
    """Take one health reading inside a running distro.

    The probe script is sent on stdin, so nothing is quoted on a command line. It is read-only apart from one
    HTTPS request to `trust_url`, which tests whether the distro trusts the certificate chain it is given."""
    s = Sample(ts=time.time())
    if not re.match(r"^https?://[\w.\-:/%?=&]+$", trust_url):
        s.error = "invalid trust URL"
        return s
    script = f"TRUST_URL={shlex.quote(trust_url)}\n{_PROBE}".encode()
    try:
        kv: dict[str, str] = {}
        # Prefer a login shell so profile-defined proxy settings are visible; some distros hijack it
        # (e.g. podman machines), so fall back to a plain sh if nothing usable comes back.
        for shell in (["bash", "-l", "-s"], ["sh", "-s"]):
            p = _run(["wsl", "-d", name, "--", *shell], input=script, timeout=25)
            kv, procs = {}, []
            for line in p.stdout.decode(errors="replace").splitlines():
                if line.startswith("proc="):
                    procs.append(line[5:])
                elif "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
            if "up" in kv:
                break
        num = lambda k, d=0.0: float(kv.get(k) or d)  # noqa: E731
        s.uptime, s.mem_mb, s.procs = int(num("up")), num("mem"), int(num("procs"))
        s.disk_pct, s.jiffies, s.ncpu = num("disk"), int(num("jiffies")), max(int(num("ncpu", 1)), 1)
        s.mem_pct = 100 * s.mem_mb / max(num("memtotal", 1), 1)
        s.used_mb = num("dfused")
        agg: dict[str, float] = {}
        for row in procs:  # "<rss kB> <command>": merge processes sharing a name
            parts = row.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                agg[parts[1].strip()] = agg.get(parts[1].strip(), 0) + int(parts[0]) / 1024
        s.top = sorted(agg.items(), key=lambda kv_: -kv_[1])[:8]
        s.proxy = kv.get("proxy", "")
        if "trust_rc" in kv:
            rc = int(kv["trust_rc"])
            m = re.search(r"(\d{3}) ([\d.]+)\s*$", kv.get("trust_out", ""))
            if rc == 0 and m and m.group(1) != "000":
                s.trust, s.trust_ms = "ok", float(m.group(2)) * 1000
            else:
                s.trust, s.trust_reason = "fail", "cert" if rc in _CERT_RCS else "network"
    except Exception as e:  # noqa: BLE001
        s.error = str(e)
    return s


def fetch_logs(name: str, per_source: int = 300) -> list[tuple[str, str]]:
    """Recent lines from the logs a distro has, as (source, text). Read-only; runs as root."""
    script = f"""
for s in dmesg syslog journal apt; do
  echo "##SRC $s"
  case $s in
    dmesg)   dmesg 2>/dev/null | tail -n {per_source} ;;
    syslog)  tail -n {per_source} /var/log/syslog 2>/dev/null ;;
    journal) journalctl --no-pager -n {per_source} -p warning 2>/dev/null ;;
    apt)     tail -n {per_source // 2} /var/log/apt/term.log 2>/dev/null ;;
  esac
done
"""
    p = _run(["wsl", "-d", name, "-u", "root", "--", "sh", "-s"], input=script.encode(), timeout=60)
    out: list[tuple[str, str]] = []
    src = "log"
    for line in p.stdout.decode(errors="replace").splitlines():
        if line.startswith("##SRC "):
            src = line[6:].strip()
        elif line.strip() and not line.startswith("-- No entries --"):
            out.append((src, line))
    return out


def run_script(name: str, script: str, root: bool = False, login: bool = False, timeout: int = 60) -> str:
    """Run a shell script inside a distro, sent on stdin, and return what it printed.

    With `login` the script runs in the user's login shell, so profile settings such as proxy and CA variables
    are visible. Some distros (podman machines) print nothing from a login shell, so a plain ``sh`` is tried next.
    Raises RuntimeError if the script fails.
    """
    user = ["-u", "root"] if root else []
    shells = [["bash", "-l", "-s"], ["sh", "-s"]] if login else [["sh", "-s"]]
    out, p = "", None
    for shell in shells:
        p = _run(["wsl", "-d", name, *user, "--", *shell], input=script.encode(), timeout=timeout)
        out = p.stdout.decode(errors="replace")
        if p.returncode == 0 and out.strip():
            return out
    if p is not None and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).decode(errors="replace").strip()[-300:] or "script failed")
    return out


def disk_scan(name: str, path: str, timeout: int = 240) -> tuple[float, list[tuple[str, str, float]]]:
    """Sizes (kB) of the direct children of `path` inside a distro. Returns (total_kb, [(name, path, kb)])."""
    if not re.match(r"^/[\w./\-+@ ]*$", path) or ".." in path:
        raise ValueError("invalid path")
    norm = path.rstrip("/") or "/"
    p = _run(["wsl", "-d", name, "-u", "root", "--", "sh", "-s"],
             input=f"du -x -k -d 1 {shlex.quote(norm)} 2>/dev/null\n".encode(), timeout=timeout)
    total, kids = 0.0, []
    for line in p.stdout.decode(errors="replace").splitlines():
        m = re.match(r"^(\d+)\s+(.+)$", line)
        if not m:
            continue
        kb, where = float(m.group(1)), m.group(2).rstrip("/") or "/"
        if where == norm:
            total = kb
        else:
            kids.append((where.rsplit("/", 1)[-1], where, kb))
    kids.sort(key=lambda k: -k[2])
    return total, kids


def vhdx_sizes() -> dict[str, int]:
    """Size on the Windows disk of each distro's ext4.vhdx, by distro name."""
    script = r"""
$r = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' | ForEach-Object {
  $p = Get-ItemProperty $_.PSPath
  if ($p.DistributionName -and $p.BasePath) {
    $b = $p.BasePath -replace '^\\\\\?\\', ''
    $f = Join-Path $b 'ext4.vhdx'
    $s = 0
    if (Test-Path -LiteralPath $f) { $s = (Get-Item -LiteralPath $f).Length }
    [pscustomobject]@{ n = $p.DistributionName; s = $s }
  } })
ConvertTo-Json -Compress -InputObject $r
"""
    p = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=30)
    if p.returncode != 0:
        return {}
    return {i["n"]: int(i["s"]) for i in json.loads(p.stdout.decode("utf-8-sig") or "[]")}


def cntlm_installed() -> bool:
    """True if a Windows service called ``cntlm`` exists."""
    try:
        return _run(["sc", "query", "cntlm"], timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    """True if something accepts TCP connections on `host`:`port` within 0.4 seconds."""
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def sync_distro(name: str, certs: list[WinCert]) -> None:
    """Replace the synced certificate set in the distro with exactly `certs`."""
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
