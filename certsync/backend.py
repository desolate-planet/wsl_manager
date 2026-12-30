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
from dataclasses import dataclass, field

CREATE_NO_WINDOW = 0x08000000
DEST_DIR = "/usr/local/share/ca-certificates/wsl-certsync"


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
