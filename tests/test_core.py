"""backend.py and engine.py, with wsl.exe and PowerShell faked."""
from __future__ import annotations

import base64
import io
import json
import tarfile
from unittest import mock

import pytest

from certsync import backend, engine
from certsync.backend import DistroStatus
from certsync.demo import DemoFleet
from certsync.engine import Snapshot, SyncEngine, verdict
from tests.conftest import cert, completed, status

# ---------------------------------------------------------------- backend


def test_pem_wraps_at_64_columns():
    lines = cert("A", der=bytes(range(100))).pem.decode().splitlines()
    assert lines[0] == "-----BEGIN CERTIFICATE-----" and lines[-1] == "-----END CERTIFICATE-----"
    assert all(len(line) <= 64 for line in lines[1:-1])
    assert base64.b64decode("".join(lines[1:-1])) == bytes(range(100))


def test_read_windows_certs(fake_run):
    payload = [{"t": "ab12", "s": "CN=Corp Root", "r": base64.b64encode(b"der").decode()}]
    fake_run.queue.append(completed(b"\xef\xbb\xbf" + json.dumps(payload).encode()))
    [c] = backend.read_windows_certs()
    assert (c.thumbprint, c.subject, c.der) == ("AB12", "CN=Corp Root", b"der")


def test_read_windows_certs_error(fake_run):
    fake_run.queue.append(completed(returncode=1, stderr=b"Access denied"))
    with pytest.raises(RuntimeError, match="Access denied"):
        backend.read_windows_certs()


def test_list_distros_decodes_utf16(fake_run):
    fake_run.handler = lambda args, _i: completed(
        ("Ubuntu\r\n" if "--running" in args else "Ubuntu\r\nDebian\r\n\r\n").encode("utf-16-le"))
    assert backend.list_distros() == [("Ubuntu", True), ("Debian", False)]


def test_asleep_distro_is_never_started(fake_run):
    assert backend.check_distro("Debian", False, {"A"}).state == "asleep"
    assert fake_run.calls == []


@pytest.mark.parametrize("listing, code, state, missing, extra", [
    (b"A.crt\nB.crt\n", 0, "synced", 0, 0),
    (b"a.crt\n", 0, "outofsync", 1, 0),
    (b"A.crt\nB.crt\nOLD.crt\n", 0, "outofsync", 0, 1),
    (b"", 2, "outofsync", 2, 0),                  # folder not there yet: everything is missing
])
def test_check_distro(fake_run, listing, code, state, missing, extra):
    fake_run.queue.append(completed(listing, returncode=code))
    st = backend.check_distro("Ubuntu", True, {"A", "B"})
    assert (st.state, st.missing, st.extra) == (state, missing, extra)


def test_check_distro_error(monkeypatch):
    monkeypatch.setattr(backend, "_run", mock.Mock(side_effect=TimeoutError("wsl hung")))
    st = backend.check_distro("Ubuntu", True, {"A"})
    assert st.state == "error" and "wsl hung" in st.error


def test_sync_sends_one_crt_per_certificate(fake_run):
    certs = [cert("AAA", b"one"), cert("BBB", b"two")]
    backend.sync_distro("Ubuntu", certs)
    call = fake_run.calls[0]
    assert call["args"][:6] == ["wsl", "-d", "Ubuntu", "-u", "root", "--"]
    assert "update-ca-certificates" in call["args"][-1]
    with tarfile.open(fileobj=io.BytesIO(call["input"])) as tar:
        assert sorted(tar.getnames()) == ["AAA.crt", "BBB.crt"]
        assert tar.extractfile("AAA.crt").read() == certs[0].pem


def test_sync_failure_raises(fake_run):
    fake_run.queue.append(completed(returncode=1, stderr=b"permission denied"))
    with pytest.raises(RuntimeError, match="permission denied"):
        backend.sync_distro("Ubuntu", [cert("A")])


# ---------------------------------------------------------------- verdict

@pytest.mark.parametrize("states, state, headline", [
    ([], "asleep", "No distros running"),
    (["asleep"], "asleep", "No distros running"),
    (["synced", "asleep"], "synced", "Everything is in sync"),
    (["synced", "outofsync"], "outofsync", "1 distro needs a sync"),
    (["outofsync", "outofsync", "error"], "outofsync", "2 distros need a sync"),
    (["synced", "error"], "error", "1 distro couldn't be checked"),
])
def test_verdict(states, state, headline):
    v = verdict(Snapshot([], [status(f"d{i}", s) for i, s in enumerate(states)]))
    assert (v.state, v.headline) == (state, headline)


def test_verdict_mentions_asleep_distros():
    v = verdict(Snapshot([], [status("a", "synced"), status("b", "asleep"), status("c", "asleep")]))
    assert v.detail == "2 distros asleep, checked when started."


def test_verdict_when_windows_store_fails():
    assert verdict(Snapshot([], [], "PowerShell blocked")).state == "error"
    assert verdict(None).headline == "Checking…"


# ---------------------------------------------------------------- engine

@pytest.fixture
def b():
    with mock.patch.object(engine, "backend") as b:
        b.read_windows_certs.return_value = [cert("A"), cert("B")]
        b.list_distros.return_value = [("good", True), ("drifted", True), ("asleep", False)]

        def check(name, running, win):
            if not running:
                return DistroStatus(name, False)
            st = DistroStatus(name, True, installed=set(win))
            if name == "drifted" and not b.sync_distro.called:
                st.installed, st.missing = {"A"}, 1
            return st
        b.check_distro.side_effect = check
        yield b


def test_check_does_not_sync(qapp, b):
    snap = SyncEngine().run_once()
    assert {s.name: s.state for s in snap.statuses} == {"good": "synced", "drifted": "outofsync", "asleep": "asleep"}
    b.sync_distro.assert_not_called()


def test_sync_updates_only_distros_that_need_it(qapp, b):
    eng = SyncEngine()
    busy, synced = [], []
    eng.busy.connect(busy.append)
    eng.synced.connect(synced.append)
    snap = eng.run_once(sync=True)
    assert [c.args[0] for c in b.sync_distro.call_args_list] == ["drifted"]
    assert busy == [True, False] and synced == [1]
    assert verdict(snap).state == "synced"


def test_background_check_does_not_mark_busy(qapp, b):
    eng = SyncEngine()
    busy = []
    eng.busy.connect(busy.append)
    eng.run_once()
    assert busy == []


def test_a_failed_distro_does_not_stop_the_others(qapp, b):
    b.list_distros.return_value = [("x", True), ("y", True)]
    b.check_distro.side_effect = lambda n, r, w: DistroStatus(n, True, installed=set(), missing=2)
    b.sync_distro.side_effect = [RuntimeError("disk full"), None]
    eng = SyncEngine()
    synced = []
    eng.synced.connect(synced.append)
    eng.run_once(sync=True)
    assert b.sync_distro.call_count == 2 and synced == [1]


def test_failure_becomes_an_error_snapshot(qapp, b):
    b.read_windows_certs.side_effect = RuntimeError("PowerShell blocked")
    snap = SyncEngine().run_once()
    assert snap.statuses == [] and "PowerShell blocked" in snap.error


def test_overlapping_rounds_are_skipped(qapp, b):
    eng = SyncEngine()
    eng._lock.acquire()
    assert eng.run_once() is None
    eng._lock.release()


def test_demo_sync(qapp, b):
    eng = SyncEngine(DemoFleet(14))
    with mock.patch("certsync.demo.time.sleep"):
        before = eng.run_once()
        state = verdict(before).state
        after = eng.run_once(sync=True)
    assert state == "outofsync" and verdict(before).state == state     # old snapshots never change
    assert verdict(after).state == "synced"
    b.list_distros.assert_not_called()
