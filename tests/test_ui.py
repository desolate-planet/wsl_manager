"""Offscreen tests of the window and tray, driven by the demo fleet."""
from __future__ import annotations

from unittest import mock

import pytest

from tests.conftest import cert
from wslwatch import AUTHOR, backdrop, engine, ui
from wslwatch.about_ui import AboutDialog
from wslwatch.backend import DistroStatus
from wslwatch.demo import DemoFleet
from wslwatch.settings import Settings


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
    with mock.patch("wslwatch.demo.time.sleep"):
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


def test_radar_dot_eases_to_its_new_colour(qtbot):
    radar = ui.Radar()
    qtbot.addWidget(radar)
    radar.set_statuses([DistroStatus("ubuntu", True, set())])
    radar.set_statuses([DistroStatus("ubuntu", True, set(), missing=3)])
    start = radar.fades["ubuntu"][2]
    green, amber = ui.QColor(ui.STATE_COLOR["synced"]), ui.QColor(ui.STATE_COLOR["outofsync"])
    assert radar.color("ubuntu", start) == green
    halfway = radar.color("ubuntu", start + ui.EASE_SECONDS / 2)
    assert halfway not in (green, amber)
    assert radar.color("ubuntu", start + ui.EASE_SECONDS) == amber


def test_background_glow_follows_the_state(tray, qtbot):
    tray.on_refreshed(tray.engine.run_once())
    amber = ui.QColor(ui.STATE_COLOR["outofsync"])
    qtbot.waitUntil(lambda: tray.win.mood == amber, timeout=2000)


def test_switching_views_fades_in_and_cleans_up(tray, qtbot):
    win = tray.win
    win.show()
    win.show_view(2)
    page = win.stack.widget(2)
    assert win.stack.currentIndex() == 2 and page.graphicsEffect() is not None
    qtbot.waitUntil(lambda: page.graphicsEffect() is None, timeout=2000)
    win.show_view(2)                                    # same view again: no fade
    assert page.graphicsEffect() is None


@pytest.mark.parametrize(("build", "ok"), [(19045, False), (22000, False), (22621, True), (26100, True)])
def test_mica_only_on_windows_11_22h2_or_later(monkeypatch, build, ok):
    monkeypatch.setattr(backdrop, "windows_build", lambda: build)
    assert backdrop.mica_supported() is ok


def test_backdrop_asks_dwm_for_mica_only_when_supported(monkeypatch):
    dwm = mock.Mock()
    dwm.DwmSetWindowAttribute.return_value = 0
    monkeypatch.setattr(backdrop.sys, "platform", "win32")
    monkeypatch.setattr(backdrop.ctypes, "windll", mock.Mock(dwmapi=dwm), raising=False)
    assert backdrop.apply(1234, mica=False) is False
    attrs = [c.args[1] for c in dwm.DwmSetWindowAttribute.call_args_list]
    assert attrs == [backdrop.DWMWA_USE_IMMERSIVE_DARK_MODE]          # Windows 10: dark title bar only
    dwm.reset_mock()
    assert backdrop.apply(1234, mica=True) is True
    attrs = [c.args[1] for c in dwm.DwmSetWindowAttribute.call_args_list]
    assert backdrop.DWMWA_SYSTEMBACKDROP_TYPE in attrs and dwm.DwmExtendFrameIntoClientArea.called


def test_backdrop_reports_failure_when_dwm_refuses(monkeypatch):
    dwm = mock.Mock()
    dwm.DwmSetWindowAttribute.return_value = -2147024809     # E_INVALIDARG, as older Windows returns
    monkeypatch.setattr(backdrop.sys, "platform", "win32")
    monkeypatch.setattr(backdrop.ctypes, "windll", mock.Mock(dwmapi=dwm), raising=False)
    assert backdrop.apply(1234, mica=True) is False


def test_tray_stop_all_opens_the_distros_view_and_asks(tray):
    tray.on_refreshed(tray.engine.run_once())
    asked = []
    tray.win.distros.ask = lambda *a, **k: asked.append(a[0]) or False
    tray.stop_all()
    assert tray.win.stack.currentIndex() == 3 and asked == ["Stop all distros?"]
    assert tray.win.distros.summary.text().endswith("asleep")
