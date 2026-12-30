"""Managing distros: the wsl.exe commands (faked), the manager on the demo fleet, and the Distros view."""
from __future__ import annotations

from unittest import mock

import pytest

from tests.conftest import completed, status
from wslwatch import backend, engine
from wslwatch.demo import DemoFleet
from wslwatch.engine import DistroManager
from wslwatch.manage import ConfirmDialog, DistrosView, NewDistroDialog


def utf16(text: str) -> bytes:
    """wsl.exe's own output encoding."""
    return text.encode("utf-16-le")


# ---------------------------------------------------------------- backend commands

@pytest.mark.parametrize(("name", "ok"), [("stephen-munro-wsl", True), ("Ubuntu_2.0", True), ("", False),
                                          ("-leading-dash", False), ("has space", False), ("ubuntu", False),
                                          ("x" * 65, False)])
def test_name_rules(name, ok):
    assert (backend.name_problem(name, ["Ubuntu"]) == "") is ok


def test_stop_stop_all_and_delete_run_the_right_commands(fake_run):
    backend.stop_distro("dev")
    backend.stop_all()
    backend.delete_distro("dev")
    assert [c["args"] for c in fake_run.calls] == [["wsl", "--terminate", "dev"], ["wsl", "--shutdown"],
                                                  ["wsl", "--unregister", "dev"]]


def test_failures_carry_wsl_message(fake_run):
    fake_run.queue.append(completed(returncode=1, stdout=utf16("There is no distribution with the supplied name.")))
    with pytest.raises(RuntimeError, match="Couldn't stop dev: There is no distribution"):
        backend.stop_distro("dev")


def test_online_catalogue_is_parsed(fake_run):
    fake_run.queue.append(completed(utf16(
        "The following is a list of valid distributions that can be installed.\r\n"
        "Install using 'wsl.exe --install <Distro>'.\r\n\r\n"
        "NAME                            FRIENDLY NAME\r\n"
        "* Ubuntu                        Ubuntu\r\n"
        "Ubuntu-24.04                    Ubuntu 24.04 LTS\r\n"
        "Debian                          Debian GNU/Linux\r\n")))
    assert backend.online_distros() == [("Ubuntu", "Ubuntu"), ("Ubuntu-24.04", "Ubuntu 24.04 LTS"),
                                        ("Debian", "Debian GNU/Linux")]


def test_install_uses_the_new_name_and_does_not_open_a_shell(fake_run):
    backend.install_distro("Ubuntu-24.04", "stephen-munro-wsl")
    assert fake_run.calls[0]["args"] == ["wsl", "--install", "-d", "Ubuntu-24.04", "--name", "stephen-munro-wsl",
                                         "--no-launch"]


def test_clone_exports_then_imports_and_removes_the_export(fake_run, tmp_path):
    def handler(args, _input):
        if args[1] == "--export":
            (tmp_path / "copy.export.tar").write_bytes(b"tar")
        return completed()
    fake_run.handler = handler
    folder = backend.clone_distro("Ubuntu", "copy", root=tmp_path)
    tar = str(tmp_path / "copy.export.tar")
    assert [c["args"] for c in fake_run.calls] == [["wsl", "--export", "Ubuntu", tar],
                                                  ["wsl", "--import", "copy", str(folder), tar]]
    assert folder == tmp_path / "copy" and not (tmp_path / "copy.export.tar").exists()


def test_clone_cleans_up_when_the_import_fails(fake_run, tmp_path):
    def handler(args, _input):
        if args[1] == "--export":
            (tmp_path / "copy.export.tar").write_bytes(b"tar")
            return completed()
        return completed(returncode=1, stderr=b"disk full")
    fake_run.handler = handler
    with pytest.raises(RuntimeError, match="disk full"):
        backend.clone_distro("Ubuntu", "copy", root=tmp_path)
    assert not (tmp_path / "copy.export.tar").exists()


def test_start_keeps_the_distro_awake_and_waits_until_it_runs(monkeypatch):
    spawned = []
    monkeypatch.setattr(backend, "_spawn", spawned.append)
    answers = iter([[("dev", False)], [("dev", True)]])
    monkeypatch.setattr(backend, "list_distros", lambda: next(answers))
    monkeypatch.setattr(backend.time, "sleep", lambda _s: None)
    backend.start_distro("dev")
    assert spawned == [["wsl", "-d", "dev", "--exec", "sh", "-c", backend.KEEP_AWAKE]]


def test_start_gives_up_after_the_wait(monkeypatch):
    monkeypatch.setattr(backend, "_spawn", lambda _a: None)
    monkeypatch.setattr(backend, "list_distros", lambda: [("dev", False)])
    with pytest.raises(RuntimeError, match="didn't start"):
        backend.start_distro("dev", wait=0)


# ---------------------------------------------------------------- manager on the demo fleet

@pytest.fixture
def fleet():
    f = DemoFleet(8)
    f.pause = 0
    f.statuses({"A", "B"})
    return f


def running(fleet):
    return {s.name for s in fleet.statuses({"A", "B"}) if s.running}


def test_manager_starts_stops_and_stops_all(fleet):
    m = DistroManager(fleet)
    done = []
    m.done.connect(lambda *a: done.append(a))
    asleep = next(s.name for s in fleet.statuses({"A", "B"}) if not s.running)
    assert m.run_once("start", asleep) == "" and asleep in running(fleet)
    assert m.run_once("stop", asleep) == "" and asleep not in running(fleet)
    assert m.run_once("stop_all") == "" and running(fleet) == set()
    assert done[-1] == ("stop_all", "", "")


def test_manager_creates_with_certificates_and_deletes(fleet):
    m = DistroManager(fleet)
    assert m.run_once("create", "new-one", source="catalogue", base="Ubuntu-24.04", certs=True) == ""
    new = next(s for s in fleet._statuses if s.name == "new-one")
    assert new.installed == {"A", "B"} and new.missing == 0
    assert m.run_once("create", "copy-one", source="copy", base="new-one", certs=False) == ""
    copy = next(s for s in fleet._statuses if s.name == "copy-one")
    assert copy.missing == 2                                       # no certificates asked for
    assert m.run_once("delete", "new-one") == ""
    assert "new-one" not in {s.name for s in fleet._statuses}


def test_manager_reports_errors_instead_of_raising(fleet):
    m = DistroManager(fleet)
    assert "no distro called" in m.run_once("stop", "missing")
    with pytest.raises(ValueError):
        m.run_once("format_disk", "x")


def test_created_but_certificates_failed_says_so(monkeypatch):
    monkeypatch.setattr(backend, "install_distro", lambda base, name: None)
    monkeypatch.setattr(backend, "read_windows_certs", lambda: [])
    monkeypatch.setattr(backend, "sync_distro", mock.Mock(side_effect=RuntimeError("no update-ca-certificates")))
    err = DistroManager().run_once("create", "fedora-dev", source="catalogue", base="Fedora", certs=True)
    assert "fedora-dev was created" in err and "no update-ca-certificates" in err


def test_catalogue_errors_are_reported(monkeypatch):
    monkeypatch.setattr(backend, "online_distros", mock.Mock(side_effect=RuntimeError("proxy said no")))
    m = DistroManager()
    got = []
    m.catalogue.connect(lambda rows, err: got.append((rows, err)))
    m.load_catalogue_once()
    assert got == [([], "proxy said no")]


def test_a_check_asked_for_during_a_check_runs_afterwards(fleet, monkeypatch):
    monkeypatch.setattr(engine.backend, "read_windows_certs", lambda: [])
    e = engine.SyncEngine(fleet)
    rounds = []
    e.refreshed.connect(lambda snap: rounds.append(snap))
    real = e._statuses

    def slow(win):
        if len(rounds) == 0 and not e._again:
            assert e.run_once() is None            # someone asks while the first check runs
        return real(win)
    monkeypatch.setattr(e, "_statuses", slow)
    e.run_once()
    assert len(rounds) == 2


# ---------------------------------------------------------------- the view

@pytest.fixture
def view(qtbot):
    v = DistrosView()
    qtbot.addWidget(v)
    v.set_distros([status("dev", "synced"), status("ci", "outofsync"), status("old", "asleep")])
    v.sent = []
    v.action.connect(lambda a, n, kw: v.sent.append((a, n, kw)))
    v.asked = []
    v.answer = True
    v.ask = lambda title, text, action, typed="": (v.asked.append((title, typed)), v.answer)[1]
    return v


def test_tiles_show_state_and_the_right_button(view):
    assert view.summary.text() == "2 running · 1 asleep"
    assert view.tiles["dev"].toggle.text() == "Stop" and view.tiles["old"].toggle.text() == "Start"
    assert view.tiles["ci"].sub.text() == "Running · Needs a sync"


def test_start_needs_no_confirmation(view):
    view.tiles["old"].toggle.click()
    assert view.sent == [("start", "old", {})] and view.asked == []
    assert view.tiles["old"].sub.text() == "Starting…" and not view.tiles["old"].toggle.isEnabled()


def test_stop_all_asks_then_marks_every_running_distro(view):
    view.answer = False
    view.stop_all_btn.click()
    assert view.sent == [] and view.asked[0][0] == "Stop all distros?"
    view.answer = True
    view.stop_all_btn.click()
    assert view.sent == [("stop_all", "", {})]
    assert view.tiles["dev"].sub.text() == "Stopping…" and view.tiles["ci"].sub.text() == "Stopping…"
    assert view.tiles["old"].sub.text() == "Asleep" and not view.stop_all_btn.isEnabled()
    view.on_done("stop_all", "", "")
    assert view.tiles["dev"].sub.text() == "Stopping…"          # until the next check shows them stopped
    view.set_distros([status("dev", "asleep"), status("ci", "asleep"), status("old", "asleep")])
    assert view.summary.text() == "0 running · 3 asleep" and view.tiles["dev"].sub.text() == "Asleep"
    assert not view.stop_all_btn.isEnabled()


def test_delete_needs_the_name_typed(view):
    view.tiles["old"].delete.click()
    assert view.asked == [("Delete old?", "old")] and view.sent == [("delete", "old", {})]


def test_errors_are_shown_and_clear_busy(view):
    view.tiles["old"].toggle.click()
    view.on_done("start", "old", "old didn't start within 15 seconds")
    assert view.message.text() == "old didn't start within 15 seconds"
    assert view.tiles["old"].toggle.isEnabled()


def test_a_new_distro_shows_as_creating_until_it_appears(view):
    view.do("create", "fresh", source="catalogue", base="Debian", certs=True)
    assert view.tiles["fresh"].sub.text() == "Creating…"
    view.on_done("create", "fresh", "")
    view.set_distros([status("dev", "synced"), status("fresh", "asleep")])
    assert view.tiles["fresh"].sub.text() == "Asleep" and "old" not in view.tiles


def test_confirm_dialog_enables_only_on_the_exact_name(qtbot):
    d = ConfirmDialog("Delete dev?", "Gone for good.", "Delete for good", typed="dev")
    qtbot.addWidget(d)
    assert not d.go.isEnabled()
    d.field.setText("de")
    assert not d.go.isEnabled()
    d.field.setText("dev")
    assert d.go.isEnabled()


def test_new_distro_panel_validates_and_switches_source(qtbot):
    d = NewDistroDialog(["Ubuntu", "dev"], None)
    qtbot.addWidget(d)
    assert "Loading" in d.note.text() and not d.create.isEnabled()
    d.set_catalogue([("Ubuntu-24.04", "Ubuntu 24.04 LTS"), ("Debian", "Debian GNU/Linux")], "")
    d.name.setText("dev")
    assert "already" in d.problem.text() and not d.create.isEnabled()
    d.name.setText("stephen-munro-wsl")
    assert d.create.isEnabled()
    assert d.request() == {"source": "catalogue", "base": "Ubuntu-24.04", "certs": True}
    d.set_source("copy")
    d.choices.setCurrentRow(1)
    assert d.request()["base"] == "Ubuntu" and d.request()["source"] == "copy"


def test_new_distro_panel_explains_an_unreachable_catalogue(qtbot):
    d = NewDistroDialog(["Ubuntu"], None)
    qtbot.addWidget(d)
    d.set_catalogue([], "proxy said no")
    assert "proxy said no" in d.note.text() and "copy a distro" in d.note.text()
    d.name.setText("fine-name")
    assert not d.create.isEnabled()                 # nothing to pick from


# ---------------------------------------------------------------- opening a distro

@pytest.fixture
def opened(monkeypatch):
    calls = []
    monkeypatch.setattr(backend, "_open", lambda args, console=False: calls.append((args, console)))
    return calls


def test_terminal_opens_a_windows_terminal_tab_when_there_is_one(opened, monkeypatch):
    monkeypatch.setattr(backend.shutil, "which", lambda cmd: r"C:\WT\wt.exe" if cmd == "wt" else None)
    backend.open_distro("dev", "terminal")
    assert opened == [([r"C:\WT\wt.exe", "-w", "wsl-watch", "new-tab", "--title", "dev", "wsl.exe", "-d", "dev",
                        "--cd", "~"], False)]


def test_terminal_falls_back_to_a_console_window(opened, monkeypatch):
    monkeypatch.setattr(backend.shutil, "which", lambda cmd: None)
    backend.open_distro("dev", "terminal")
    assert opened == [(["wsl.exe", "-d", "dev", "--cd", "~"], True)]


def test_files_open_in_explorer(opened):
    backend.open_distro("dev", "files")
    assert opened == [(["explorer.exe", r"\\wsl.localhost\dev"], False)]


def test_vscode_is_offered_and_opened_only_when_installed(opened, monkeypatch, fake_run):
    fake_run.queue.append(completed("/home/stephen\n"))
    monkeypatch.setattr(backend.shutil, "which", lambda cmd: None)
    assert backend.open_tools() == ["terminal", "files"]
    with pytest.raises(RuntimeError, match="isn't installed"):
        backend.open_distro("dev", "vscode")
    monkeypatch.setattr(backend.shutil, "which", lambda cmd: r"C:\Code\code.cmd" if cmd == "code" else None)
    assert backend.open_tools() == ["terminal", "files", "vscode"]
    backend.open_distro("dev", "vscode")
    assert opened == [([r"C:\Code\code.cmd", "--new-window", "--remote", "wsl+dev", "/home/stephen"], False)]


def test_home_dir_falls_back_to_root(fake_run):
    fake_run.queue.append(completed(returncode=1))
    assert backend.home_dir("dev") == "/"


def test_opening_a_sleeping_demo_distro_wakes_it(fleet):
    asleep = next(s.name for s in fleet.statuses({"A", "B"}) if not s.running)
    assert DistroManager(fleet).run_once("open", asleep, kind="terminal") == ""
    assert asleep in running(fleet)


def test_open_menu_sends_the_chosen_tool(view):
    view.tools = ["terminal", "files", "vscode"]
    view.set_distros([status("dev", "synced"), status("fresh", "asleep")])
    menu = view.tiles["fresh"].menu
    assert [a.text() for a in menu.actions()] == ["Terminal", "Files", "VS Code"]
    menu.actions()[2].trigger()
    assert view.sent == [("open", "fresh", {"kind": "vscode"})]
    assert view.tiles["fresh"].sub.text() == "Opening…" and not view.tiles["fresh"].open.isEnabled()
