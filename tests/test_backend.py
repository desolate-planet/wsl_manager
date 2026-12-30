"""Parsing and command construction in backend.py, with wsl.exe and PowerShell faked."""
from __future__ import annotations

import base64
import io
import json
import tarfile

import pytest

from certsync import backend
from tests.conftest import cert, completed

# ---------------------------------------------------------------- certificates

def test_pem_wraps_base64_at_64_columns():
    c = cert("AB", der=bytes(range(100)))
    lines = c.pem.decode().splitlines()
    assert lines[0] == "-----BEGIN CERTIFICATE-----"
    assert lines[-1] == "-----END CERTIFICATE-----"
    body = lines[1:-1]
    assert all(len(line) <= 64 for line in body)
    assert base64.b64decode("".join(body)) == bytes(range(100))


def test_read_windows_certs_parses_json_with_bom_and_uppercases(fake_run):
    payload = [{"t": "ab12", "s": "CN=Corp Root", "e": "2031-05-01", "r": base64.b64encode(b"der").decode()}]
    fake_run.queue.append(completed(b"\xef\xbb\xbf" + json.dumps(payload).encode()))
    certs = backend.read_windows_certs()
    got = [(c.thumbprint, c.subject, c.not_after, c.der) for c in certs]
    assert got == [("AB12", "CN=Corp Root", "2031-05-01", b"der")]
    assert fake_run.calls[0]["args"][0] == "powershell"


def test_read_windows_certs_raises_with_powershell_error(fake_run):
    fake_run.queue.append(completed(returncode=1, stderr=b"Access denied"))
    with pytest.raises(RuntimeError, match="Access denied"):
        backend.read_windows_certs()


# ---------------------------------------------------------------- distros

def utf16(text: str) -> bytes:
    return text.encode("utf-16-le")


def test_list_distros_decodes_utf16_and_marks_running(fake_run):
    def handler(args, _input):
        return completed(utf16("Ubuntu\r\n") if "--running" in args else utf16("Ubuntu\r\nDebian\r\n\r\n"))
    fake_run.handler = handler
    assert backend.list_distros() == [("Ubuntu", True), ("Debian", False)]


def test_check_distro_leaves_stopped_distro_asleep(fake_run):
    st = backend.check_distro("Debian", running=False, win={"A"})
    assert st.state == "stopped"
    assert fake_run.calls == []


@pytest.mark.parametrize("listing, missing, extra, state", [
    (b"A.crt\nB.crt\n", 0, 0, "synced"),
    (b"a.crt\n", 1, 0, "outofsync"),             # file names are compared case-insensitively
    (b"A.crt\nB.crt\nOLD.crt\nreadme\n", 0, 1, "outofsync"),
])
def test_check_distro_counts_missing_and_stale(fake_run, listing, missing, extra, state):
    fake_run.queue.append(completed(listing))
    st = backend.check_distro("Ubuntu", running=True, win={"A", "B"})
    assert (st.missing, st.extra, st.state) == (missing, extra, state)
    assert backend.DEST_DIR in fake_run.calls[0]["args"]


def test_check_distro_with_no_folder_yet_is_all_missing(fake_run):
    fake_run.queue.append(completed(returncode=2))
    st = backend.check_distro("Ubuntu", running=True, win={"A", "B"})
    assert (st.installed, st.missing, st.state) == (set(), 2, "outofsync")


def test_check_distro_reports_errors(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("wsl hung")
    monkeypatch.setattr(backend, "_run", boom)
    st = backend.check_distro("Ubuntu", running=True, win={"A"})
    assert st.state == "error" and "wsl hung" in st.error


def test_sync_distro_sends_one_crt_per_certificate(fake_run):
    certs = [cert("AAA", der=b"one"), cert("BBB", der=b"two")]
    backend.sync_distro("Ubuntu", certs)
    call = fake_run.calls[0]
    assert call["args"][:6] == ["wsl", "-d", "Ubuntu", "-u", "root", "--"]
    assert "update-ca-certificates" in call["args"][-1]
    with tarfile.open(fileobj=io.BytesIO(call["input"])) as tar:
        names = sorted(tar.getnames())
        assert names == ["AAA.crt", "BBB.crt"]
        assert tar.extractfile("AAA.crt").read() == certs[0].pem


def test_sync_distro_raises_on_failure(fake_run):
    fake_run.queue.append(completed(returncode=1, stderr=b"permission denied"))
    with pytest.raises(RuntimeError, match="permission denied"):
        backend.sync_distro("Ubuntu", [cert("A")])


# ---------------------------------------------------------------- health probe

PROBE_OUT = """up=3600
memtotal=16000
mem=800
procs=42
jiffies=12345
disk=71
dfused=20480
proc=409600 java
proc=102400 node
proc=102400 node
ncpu=8
proxy=http://127.0.0.1:3128
trust_rc={rc}
trust_out={out}
"""


@pytest.mark.parametrize("rc, out, trust, reason", [
    (0, "200 0.123", "ok", ""),
    (60, "curl: (60) SSL certificate problem", "fail", "cert"),
    (7, "curl: (7) Failed to connect", "fail", "network"),
    (0, "000 0.000", "fail", "network"),          # curl exit 0 but no HTTP response
])
def test_probe_distro_parses_readings_and_trust(fake_run, rc, out, trust, reason):
    fake_run.queue.append(completed(PROBE_OUT.format(rc=rc, out=out)))
    s = backend.probe_distro("Ubuntu", "https://example.com")
    assert (s.uptime, s.procs, s.ncpu, s.disk_pct, s.jiffies, s.used_mb) == (3600, 42, 8, 71, 12345, 20480)
    assert s.mem_pct == pytest.approx(5.0)
    assert s.proxy == "http://127.0.0.1:3128"
    assert s.top == [("java", 400.0), ("node", 200.0)]  # same-name processes merged, heaviest first
    assert (s.trust, s.trust_reason) == (trust, reason)
    if trust == "ok":
        assert s.trust_ms == pytest.approx(123)


def test_probe_distro_falls_back_to_sh_when_login_shell_prints_nothing(fake_run):
    fake_run.queue += [completed(b"warning: noisy profile\n"), completed(PROBE_OUT.format(rc=0, out="200 0.1"))]
    s = backend.probe_distro("podman", "https://example.com")
    assert s.uptime == 3600
    assert [c["args"][4] for c in fake_run.calls] == ["bash", "sh"]


def test_probe_distro_passes_url_on_stdin_quoted(fake_run):
    fake_run.queue.append(completed(PROBE_OUT.format(rc=0, out="200 0.1")))
    backend.probe_distro("Ubuntu", "https://intranet.example/health?x=1&y=2")
    script = fake_run.calls[0]["input"].decode()
    assert script.startswith("TRUST_URL='https://intranet.example/health?x=1&y=2'\n")
    assert "https://intranet" not in " ".join(fake_run.calls[0]["args"])


@pytest.mark.parametrize("url", ["ftp://example.com", "https://x.example/$(reboot)", "https://a b", "example.com"])
def test_probe_distro_rejects_unsafe_urls_without_running_anything(fake_run, url):
    s = backend.probe_distro("Ubuntu", url)
    assert s.error == "invalid trust URL"
    assert fake_run.calls == []


# ---------------------------------------------------------------- disk and logs

def test_disk_scan_parses_du_and_sorts_largest_first(fake_run):
    fake_run.queue.append(completed("100\t/home/dev/a\n900\t/home/dev/b\n1200\t/home/dev\n"))
    total, kids = backend.disk_scan("Ubuntu", "/home/dev/")
    assert total == 1200
    assert kids == [("b", "/home/dev/b", 900), ("a", "/home/dev/a", 100)]
    assert "du -x -k -d 1 /home/dev" in fake_run.calls[0]["input"].decode()


def test_disk_scan_root(fake_run):
    fake_run.queue.append(completed("50\t/usr\n80\t/\n"))
    assert backend.disk_scan("Ubuntu", "/") == (80, [("usr", "/usr", 50)])


@pytest.mark.parametrize("path", ["/../etc", "relative", "/home/$(id)", "/tmp;rm -rf /"])
def test_disk_scan_rejects_bad_paths(fake_run, path):
    with pytest.raises(ValueError):
        backend.disk_scan("Ubuntu", path)
    assert fake_run.calls == []


def test_fetch_logs_tags_lines_with_their_source(fake_run):
    fake_run.queue.append(completed("##SRC dmesg\n[1.0] boot\n##SRC syslog\n\n##SRC journal\n-- No entries --\n"
                                    "##SRC apt\nSetting up curl\n"))
    assert backend.fetch_logs("Ubuntu") == [("dmesg", "[1.0] boot"), ("apt", "Setting up curl")]


def test_vhdx_sizes(fake_run):
    fake_run.queue.append(completed(json.dumps([{"n": "Ubuntu", "s": 9178185728}, {"n": "Old", "s": 0}])))
    assert backend.vhdx_sizes() == {"Ubuntu": 9178185728, "Old": 0}


def test_vhdx_sizes_empty_on_failure(fake_run):
    fake_run.queue.append(completed(returncode=1))
    assert backend.vhdx_sizes() == {}


def test_cntlm_installed(fake_run):
    fake_run.queue += [completed(returncode=0), completed(returncode=1060)]
    assert backend.cntlm_installed() is True
    assert backend.cntlm_installed() is False
