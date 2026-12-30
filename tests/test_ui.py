"""Offscreen tests of the window and tray, driven by the demo fleet."""
from __future__ import annotations

from unittest import mock

import pytest

from certsync import AUTHOR, engine, ui
from certsync.about_ui import AboutDialog
from certsync.demo import DemoFleet
from certsync.settings import Settings
from tests.conftest import cert


@pytest.fixture
def tray(qtbot, qapp, monkeypatch):
    """A Tray on a 14-distro demo, with no background threads; tests call run_once themselves."""
    monkeypatch.setattr(engine.backend, "read_windows_certs", lambda: [cert(f"T{i:02d}") for i in range(30)])
    monkeypatch.setattr(engine.SyncEngine, "refresh", lambda self, *a, **k: None)
    t = ui.Tray(qapp, demo=DemoFleet(14), settings=Settings())
    qtbot.addWidget(t.win)
    t.tray.showMessage = mock.Mock()
    yield t
    t.tray.hide()
    t.timer.stop()


def test_needs_a_sync_shows_one_button_and_alerts_once(tray):
    tray.on_refreshed(tray.engine.run_once())
    win = tray.win
    assert "need a sync" in win.headline.text() and win.button.isVisibleTo(win)
    assert win.rows.count() == 14
    tray.on_refreshed(tray.engine.run_once())
    assert tray.tray.showMessage.call_count == 1          # no repeat alert while nothing changes


def test_sync_clears_it(tray):
    tray.on_refreshed(tray.engine.run_once())
    with mock.patch("certsync.demo.time.sleep"):
        tray.on_refreshed(tray.engine.run_once(sync=True))
    assert tray.win.headline.text() == "Everything is in sync"
    assert not tray.win.button.isVisibleTo(tray.win)


def test_auto_sync_syncs_instead_of_alerting(tray, monkeypatch):
    tray.settings.auto_sync = True
    calls = []
    monkeypatch.setattr(tray.engine, "refresh", lambda sync=False: calls.append(sync))
    tray.on_refreshed(tray.engine.run_once())
    assert calls == [True] and tray.tray.showMessage.call_count == 0


def test_about_panel_credits_the_author(qtbot):
    dlg = AboutDialog()
    qtbot.addWidget(dlg)
    assert AUTHOR == "Stephen Munro" and AUTHOR in dlg.credit.text()
