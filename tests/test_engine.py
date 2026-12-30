"""Engines and the pure helpers behind the tray, with every backend call mocked."""
from __future__ import annotations

from unittest import mock

import pytest

from certsync import engine
from certsync.backend import DistroStatus
from certsync.demo import DemoFleet
from certsync.engine import (
    Frame,
    HealthEngine,
    SyncEngine,
    cpu_percent,
    load_known,
    new_certificates,
    overall_state,
    save_known,
)
from tests.conftest import cert, sample, status

# ---------------------------------------------------------------- pure helpers

@pytest.mark.parametrize("states, expected", [
    ([], "stopped"),
    (["stopped", "stopped"], "stopped"),
    (["synced", "stopped"], "synced"),
    (["synced", "outofsync"], "outofsync"),
    (["outofsync", "error", "synced"], "error"),
])
def test_overall_state(states, expected):
    assert overall_state([status(f"d{i}", s) for i, s in enumerate(states)]) == expected


def test_new_certificates():
    certs = [cert("A"), cert("B"), cert("C")]
    assert new_certificates(None, certs) == []                     # first run: nothing is "new"
    assert [c.thumbprint for c in new_certificates({"A"}, certs)] == ["B", "C"]
    assert new_certificates({"A", "B", "C"}, certs) == []


def test_known_store_round_trip(tmp_path):
    path = tmp_path / "sub" / "known.json"
    assert load_known(path) is None
    save_known({"B", "A"}, path)
    assert load_known(path) == {"A", "B"}
    assert path.read_text() == '["A", "B"]'


def test_load_known_ignores_corrupt_file(tmp_path):
    path = tmp_path / "known.json"
    path.write_text("{not json")
    assert load_known(path) is None


def test_cpu_percent():
    s = sample(jiffies=1400, ts=12.0, ncpu=4)
    assert cpu_percent(None, s) is None
    assert cpu_percent((1000, 10.0), s) == pytest.approx(50.0)    # 400 jiffies / 2 s / 4 CPUs
    assert cpu_percent((2000, 10.0), s) is None                    # counter went backwards (distro restarted)


# ---------------------------------------------------------------- sync engine

@pytest.fixture
def backend_mock():
    """Patch every backend function the sync engine uses."""
    with mock.patch.object(engine, "backend") as b:
        b.read_windows_certs.return_value = [cert("A"), cert("B")]
        b.list_distros.return_value = [("good", True), ("drifted", True), ("asleep", False)]

        def check(name, running, win, wake):
            if not running and not wake:
                return DistroStatus(name, running)
            st = DistroStatus(name, True, installed=set(win))
            if name == "drifted" and not b.sync_distro.called:
                st.installed, st.missing = {"A"}, 1
            return st
        b.check_distro.side_effect = check
        yield b


def test_check_reports_states_without_syncing(qapp, backend_mock):
    eng = SyncEngine()
    got = []
    eng.refreshed.connect(got.append)
    snap = eng.run_once()
    assert got == [snap] and snap.error == ""
    assert {s.name: s.state for s in snap.statuses} == {"good": "synced", "drifted": "outofsync", "asleep": "stopped"}
    backend_mock.sync_distro.assert_not_called()


def test_sync_only_touches_out_of_sync_distros_and_reports_progress(qapp, backend_mock):
    eng = SyncEngine()
    busy, progress, log = [], [], []
    eng.busy.connect(busy.append)
    eng.progress.connect(lambda d, t: progress.append((d, t)))
    eng.log.connect(log.append)
    snap = eng.run_once(sync=True)
    qapp.processEvents()                                     # log lines are emitted from the worker pool
    backend_mock.sync_distro.assert_called_once()
    assert backend_mock.sync_distro.call_args.args[0] == "drifted"
    assert busy == [True, False]
    assert progress == [(1, 1)]
    assert any(line.startswith("ok    drifted") for line in log)
    assert all(s.state == "synced" for s in snap.statuses)    # a sync wakes and rechecks everything


def test_background_check_does_not_mark_busy(qapp, backend_mock):
    eng = SyncEngine()
    busy = []
    eng.busy.connect(busy.append)
    eng.run_once()
    assert busy == []        # the Sync button must not flicker on every poll


def test_one_failing_distro_does_not_stop_the_sync(qapp, backend_mock):
    backend_mock.list_distros.return_value = [("drifted", True), ("drifted2", True)]
    backend_mock.check_distro.side_effect = lambda n, r, w, wake: DistroStatus(n, True, installed={"A"}, missing=1)
    backend_mock.sync_distro.side_effect = [RuntimeError("disk full"), None]
    log = []
    eng = SyncEngine()
    eng.log.connect(log.append)
    eng.run_once(sync=True)
    qapp.processEvents()
    assert backend_mock.sync_distro.call_count == 2
    assert any("fail" in line and "disk full" in line for line in log)


def test_failure_becomes_an_error_snapshot(qapp, backend_mock):
    backend_mock.read_windows_certs.side_effect = RuntimeError("PowerShell blocked")
    snap = SyncEngine().run_once()
    assert snap.statuses == [] and "PowerShell blocked" in snap.error


def test_overlapping_rounds_are_skipped(qapp, backend_mock):
    eng = SyncEngine()
    eng._lock.acquire()
    assert eng.run_once() is None
    eng._lock.release()


def test_demo_sync_brings_everything_into_sync(qapp, backend_mock):
    eng = SyncEngine(DemoFleet(14))
    with mock.patch("certsync.demo.time.sleep"):
        before = eng.run_once()
        before_state = overall_state(before.statuses)
        after = eng.run_once(sync=True)
    assert before_state != "synced"
    assert overall_state(before.statuses) == before_state      # a later sync must not rewrite an old snapshot
    assert {s.state for s in after.statuses} == {"synced"}
    backend_mock.list_distros.assert_not_called()


# ---------------------------------------------------------------- health engine

def test_health_poll_probes_targets_and_computes_cpu(qapp):
    with mock.patch.object(engine, "backend") as b:
        b.cntlm_installed.return_value = False
        b.vhdx_sizes.return_value = {"u": 123}
        readings = iter([sample(jiffies=1000, ts=10.0, ncpu=2), sample(jiffies=1200, ts=12.0, ncpu=2)])
        b.probe_distro.side_effect = lambda name, url: next(readings)
        eng = HealthEngine(trust_url="https://t.example", autostart=False)
        eng.targets = ["u"]
        frames = []
        eng.frame.connect(frames.append)
        first, second = eng.poll_once(), eng.poll_once()
    assert isinstance(first, Frame) and frames == [first, second]
    assert first.cntlm is None and first.vhdx == {"u": 123}
    assert second.samples["u"].cpu == pytest.approx(50.0)    # 200 jiffies / 2 s / 2 CPUs
    b.probe_distro.assert_called_with("u", "https://t.example")
    assert b.vhdx_sizes.call_count == 1                       # cached between polls


def test_disk_scan_reports_result_or_error(qapp):
    with mock.patch.object(engine, "backend") as b:
        b.cntlm_installed.return_value = False
        eng = HealthEngine(autostart=False)
        got = []
        eng.disk.connect(lambda *a: got.append(a))
        b.disk_scan.return_value = (10.0, [("a", "/a", 10.0)])
        eng.scan_disk_once("u", "/")
        b.disk_scan.side_effect = ValueError("invalid path")
        eng.scan_disk_once("u", "/..")
    assert got[0] == ("u", "/", (10.0, [("a", "/a", 10.0)]), "")
    assert got[1][2] is None and "invalid path" in got[1][3]
