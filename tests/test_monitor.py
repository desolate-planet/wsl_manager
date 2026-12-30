"""Health readings and logs: parsing, the Monitor engine, and the two views."""
from __future__ import annotations

from datetime import datetime
from unittest import mock

import pytest

from certsync import __version__, backend, engine, views
from certsync.backend import DistroStatus, Sample
from certsync.demo import DemoFleet
from certsync.engine import Monitor, cpu_percent, line_level
from certsync.views import HealthView, LogsView, dedupe, level_color, uptime_text
from tests.conftest import completed

PROBE_OUT = "up=3600\nmemtotal=16000\nmem=800\nprocs=42\njiffies=12345\ndisk=71\nncpu=8\n"


def test_probe_distro_parses_a_reading(fake_run):
    fake_run.queue.append(completed(PROBE_OUT))
    s = backend.probe_distro("Ubuntu")
    assert (s.uptime, s.procs, s.jiffies, s.disk_pct, s.ncpu, s.error) == (3600, 42, 12345, 71, 8, "")
    assert s.mem_pct == pytest.approx(5.0)
    assert fake_run.calls[0]["args"] == ["wsl", "-d", "Ubuntu", "--", "sh", "-s"]


def test_probe_distro_reports_an_empty_reading(fake_run):
    fake_run.queue.append(completed("warning: noisy profile\n"))
    assert backend.probe_distro("Ubuntu").error == "no reading"


def test_fetch_logs_tags_lines_with_their_source(fake_run):
    fake_run.queue.append(completed("##SRC journal\n-- No entries --\n##SRC dmesg\n[1.0] boot\n\n"
                                    "##SRC syslog\nDec 30 x: y\n"))
    assert backend.fetch_logs("Ubuntu") == [("dmesg", "[1.0] boot"), ("syslog", "Dec 30 x: y")]
    assert fake_run.calls[0]["args"][3:5] == ["-u", "root"]


@pytest.mark.parametrize("text, level", [
    ("curl: (60) SSL certificate problem: unable to get local issuer certificate", "error"),
    ("Out of memory: Killed process 4411 (java)", "error"),
    ("dockerd: level=warning msg=slow", "warn"),
    ("systemd[1]: Started Session 4 of User dev.", "info"),
])
def test_line_level(text, level):
    assert line_level(text) == level


def test_cpu_percent():
    s = Sample(jiffies=1400, ts=12.0, ncpu=4)
    assert cpu_percent(None, s) is None
    assert cpu_percent((1000, 10.0), s) == pytest.approx(50.0)      # 400 jiffies / 2 s / 4 CPUs
    assert cpu_percent((2000, 10.0), s) is None                      # counter went backwards: distro restarted


def test_small_helpers():
    assert (uptime_text(45 * 60), uptime_text(3 * 3600 + 120), uptime_text(2 * 86400 + 5 * 3600)) == \
        ("45m", "3h 2m", "2d 5h")
    assert (level_color(10), level_color(80), level_color(95)) == ("#2ee59d", "#ffb347", "#ff5470")


# ---------------------------------------------------------------- Monitor

def test_monitor_reads_only_while_watched_and_works_out_cpu(qapp):
    with mock.patch.object(engine, "backend") as b:
        readings = iter([Sample(jiffies=1000, ts=10.0, ncpu=2), Sample(jiffies=1200, ts=12.0, ncpu=2)])
        b.probe_distro.side_effect = lambda name: next(readings)
        m = Monitor()
        m.targets = ["u"]
        m.poll = mock.Mock()
        m.watch(True)
        assert m.timer.isActive() and m.poll.call_count == 1
        m.watch(False)
        assert not m.timer.isActive()
        got = []
        m.health.connect(got.append)
        m.poll_once()
        second = m.poll_once()
    assert second["u"].cpu == pytest.approx(50.0) and got[-1] is second


def test_monitor_logs_success_and_failure(qapp):
    with mock.patch.object(engine, "backend") as b:
        m = Monitor()
        got = []
        m.logs.connect(lambda *a: got.append(a))
        b.fetch_logs.return_value = [("dmesg", "boot")]
        m.fetch_logs_once("u")
        b.fetch_logs.side_effect = RuntimeError("wsl hung")
        m.fetch_logs_once("u")
    assert got == [("u", [("dmesg", "boot")], ""), ("u", None, "wsl hung")]


def test_demo_monitor_never_calls_wsl(qapp):
    with mock.patch.object(engine, "backend") as b:
        m = Monitor(DemoFleet(4))
        m.targets = ["alex-dev-wsl"]
        s = m.poll_once()["alex-dev-wsl"]
        b.probe_distro.assert_not_called()
    assert 0 <= s.cpu <= 100 and s.uptime > 0


# ---------------------------------------------------------------- views

def test_health_view_has_a_card_per_distro_and_sleeping_ones_last(qtbot):
    view = HealthView()
    qtbot.addWidget(view)
    view.set_distros([DistroStatus("zed", True), DistroStatus("asleep", False), DistroStatus("alpha", True)])
    view.on_health({"alpha": Sample(cpu=12, mem_pct=30, disk_pct=40, uptime=60)})
    assert set(view.cards) == {"zed", "asleep", "alpha"}
    assert view.cards["alpha"].history[-1] == 12
    order = [view.grid.itemAt(i).widget().name for i in range(view.grid.count())]
    assert order[-1] == "asleep"
    view.set_distros([DistroStatus("alpha", True)])
    assert set(view.cards) == {"alpha"}


def test_health_view_starts_and_stops_readings_with_visibility(qtbot):
    view = HealthView()
    qtbot.addWidget(view)
    seen = []
    view.watching.connect(seen.append)
    view.show()
    view.hide()
    assert seen == [True, False]


def test_logs_view_filters(qtbot):
    view = LogsView()
    qtbot.addWidget(view)
    view.set_distros([DistroStatus("u", True), DistroStatus("sleepy", False)])
    assert [view.distro.itemText(i) for i in range(view.distro.count())] == ["u"]   # only running distros
    view.on_logs("u", [("journal", "Started session"), ("journal", "curl: unable to get local issuer"),
                       ("dmesg", "warning: slow disk")], "")
    assert len(view.visible_lines()) == 3
    view.problems_btn.click()
    assert [t for _, t, _ in view.visible_lines()] == ["curl: unable to get local issuer", "warning: slow disk"]
    view.search.setText("CURL")
    assert len(view.visible_lines()) == 1
    assert "3 lines · 2 look like problems · showing 1" == view.count.text()


def test_logs_view_ignores_results_for_another_distro_and_shows_errors(qtbot):
    view = LogsView()
    qtbot.addWidget(view)
    view.set_distros([DistroStatus("u", True)])
    view.on_logs("other", [("journal", "x")], "")
    assert view.lines == []
    view.on_logs("u", None, "wsl hung")
    assert "wsl hung" in view.count.text()


# ---------------------------------------------------------------- sources and export

def logs_view(qtbot, lines, state="synced"):
    view = LogsView()
    qtbot.addWidget(view)
    view.set_distros([DistroStatus("u", True, installed=set() if state == "synced" else None)])
    view.on_logs("u", lines, "")
    return view


MIXED = [("journal", "Dec 30 sshd: Accepted"), ("syslog", "Dec 30 sshd: Accepted"),      # duplicate of the journal
         ("syslog", "Dec 30 cron: ran"), ("dmesg", "[1.0] Out of memory: Killed process 9")]


def test_syslog_copies_of_journal_lines_are_dropped():
    assert dedupe(MIXED) == [MIXED[0], MIXED[2], MIXED[3]]


def test_source_switch(qtbot):
    view = logs_view(qtbot, MIXED)
    assert view.src_pill.isVisibleTo(view)
    view.set_source("kernel")
    assert [s for s, _, _ in view.visible_lines()] == ["dmesg"]
    view.set_source("system")
    assert [s for s, _, _ in view.visible_lines()] == ["journal", "syslog"]


def test_source_switch_is_hidden_when_there_is_only_one_kind(qtbot):
    view = logs_view(qtbot, [("dmesg", "[1.0] boot")])
    assert not view.src_pill.isVisibleTo(view) and view.source == "all"


def test_export_has_a_header_and_exactly_the_shown_lines(qtbot):
    view = logs_view(qtbot, MIXED)
    view.problems_btn.click()
    text = view.export_contents(datetime(2026, 1, 5, 9, 30))
    head, body = text.split("-" * 72 + "\n")
    assert "Distro:      u" in head and "Sync state:  In sync" in head
    assert "Exported:    2026-01-05 09:30:00" in head and "Filters:     All sources, problems only" in head
    assert "Lines:       1 of 3" in head and f"version {__version__}" in head
    assert body == "[dmesg] [1.0] Out of memory: Killed process 9\n"


def test_export_writes_the_file(qtbot, tmp_path, monkeypatch):
    view = logs_view(qtbot, MIXED)
    target = tmp_path / "evidence.txt"
    monkeypatch.setattr(views.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    view.save()
    assert target.read_text(encoding="utf-8").startswith("WSL CertSync log export")
    assert str(target) in view.count.text()


def test_export_is_cancelled_quietly(qtbot, monkeypatch):
    view = logs_view(qtbot, MIXED)
    monkeypatch.setattr(views.QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    view.save()
    assert "Exported" not in view.count.text()


def test_default_export_name_is_safe_for_windows(qtbot):
    view = LogsView()
    qtbot.addWidget(view)
    view.set_distros([DistroStatus("Ubuntu 24.04:dev", True)])
    assert view.default_path(datetime(2026, 1, 5, 9, 30)).name == "Ubuntu-24.04-dev-logs-20260105-0930.txt"
