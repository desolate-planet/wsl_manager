"""Offscreen smoke tests of the main window, driven by the demo fleet. They catch crashes and wiring mistakes."""
from __future__ import annotations

from unittest import mock

import pytest

from certsync import engine, ui
from certsync.demo import DemoFleet
from certsync.engine import Frame
from certsync.settings import Settings
from tests.conftest import cert


@pytest.fixture
def tray(qtbot, qapp, monkeypatch):
    """A Tray on a 14-distro demo fleet, with the certificate read mocked and no background threads started."""
    monkeypatch.setattr(engine.backend, "read_windows_certs", lambda: [cert(f"T{i:02d}") for i in range(30)])
    monkeypatch.setattr(engine.backend, "cntlm_installed", lambda: False)
    monkeypatch.setattr(ui, "save_known", lambda *a, **k: None)
    monkeypatch.setattr(engine.SyncEngine, "refresh", lambda self, *a, **k: None)   # tests call run_once instead
    monkeypatch.setattr(engine.HealthEngine, "poll", lambda self: None)
    t = ui.Tray(qapp, demo=DemoFleet(14), settings=Settings())
    qtbot.addWidget(t.win)
    yield t
    t.tray.hide()
    t.timer.stop()


def test_demo_start_up_shows_new_certificate_alert(tray):
    snap = tray.engine.run_once()
    tray.on_refreshed(snap)
    assert len(tray.pending) == 3 and tray.win.banner.isVisibleTo(tray.win)
    assert tray.win.rows.count() == 14
    assert tray.overall in ("outofsync", "error")


def test_sync_clears_the_alert(tray):
    tray.on_refreshed(tray.engine.run_once())
    with mock.patch("certsync.demo.time.sleep"):
        tray.on_refreshed(tray.engine.run_once(sync=True))
    assert tray.overall == "synced" and tray.pending == []
    assert not tray.win.banner.isVisibleTo(tray.win)


def test_health_page_builds_a_tile_per_distro_and_scores_running_ones(tray):
    tray.on_refreshed(tray.engine.run_once())
    page = tray.win.health
    assert len(page.tiles) == 14
    running = [n for n, t in page.tiles.items() if t.state != "stopped"]
    tray.hengine.targets = running
    page.on_frame(tray.hengine.poll_once())
    assert all(page.tiles[n].score is not None for n in running)
    page.select(running[0])
    assert page.inspector.detail.tile is page.tiles[running[0]]


def test_logs_page_diagnoses_pasted_error(tray):
    logs = tray.win.logs
    logs.paste.setPlainText("Get https://registry/v2/: x509: certificate signed by unknown authority")
    logs.analyze_pasted()
    assert [f.rule.id for f in logs.findings] == ["cert_untrusted"]
    assert logs.cards and logs.view.focus == {0}


def test_log_fix_button_starts_a_sync(tray):
    with mock.patch.object(tray.engine, "refresh") as refresh:
        tray.win.on_log_action("sync", "alex-dev-wsl")
    refresh.assert_called_once_with(sync=True)
    assert tray.win.stack.currentIndex() == 0


def test_empty_frame_does_not_crash(tray):
    tray.win.health.on_frame(Frame({}, None))
    assert tray.win.health.heavy.text() == ""


def test_about_panel_credits_the_author(qtbot):
    from certsync import AUTHOR, __version__
    from certsync.about_ui import AboutDialog, details_text
    dlg = AboutDialog()
    qtbot.addWidget(dlg)
    assert AUTHOR == "Stephen Munro" and AUTHOR in dlg.credit.text()
    assert __version__ in details_text() and "PySide6" in details_text()
