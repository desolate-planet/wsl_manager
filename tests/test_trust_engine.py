"""Trust features through the health engine and the Trust tab, with the backend mocked or the demo fleet."""
from __future__ import annotations

from unittest import mock

import pytest

from certsync import engine, trust
from certsync.demo import DemoFleet
from certsync.engine import HealthEngine
from certsync.trust_ui import TrustView
from tests.conftest import cert


@pytest.fixture
def heng(qapp):
    with mock.patch.object(engine, "backend") as b:
        b.cntlm_installed.return_value = False
        eng = HealthEngine(autostart=False)
        got = {"tools": [], "chain": []}
        eng.tools.connect(lambda *a: got["tools"].append(a))
        eng.chain.connect(lambda *a: got["chain"].append(a))
        yield eng, b, got


def test_check_tools_runs_the_script_in_a_login_shell(heng):
    eng, b, got = heng
    b.run_script.return_value = "curl=yes\ngit=no\npython=no\nnode=yes\njava=no\n"
    eng.check_tools_once("u")
    b.run_script.assert_called_once_with("u", trust.TOOLS_SCRIPT, login=True)
    name, result, error = got["tools"][0]
    assert name == "u" and error == "" and {t.tool: t.status for t in result}["node"] == "own"


def test_fix_tools_runs_as_root_then_rechecks(heng):
    eng, b, got = heng
    b.run_script.side_effect = ["", "node=yes\nnode_extra=/etc/ssl/certs/ca-certificates.crt\n"]
    eng.fix_tools_once("u", {"node"})
    first, second = b.run_script.call_args_list
    assert first.args == ("u", trust.fix_script({"node"})) and first.kwargs["root"] is True
    assert second.args[1] == trust.TOOLS_SCRIPT
    assert {t.tool: t.status for t in got["tools"][-1][1]}["node"] == "ok"


def test_fix_failure_is_reported(heng):
    eng, b, got = heng
    b.run_script.side_effect = RuntimeError("keytool error: password was incorrect")
    eng.fix_tools_once("u", {"java"})
    assert got["tools"] == [("u", None, "Fix failed: keytool error: password was incorrect")]


def test_inspect_chain_judges_against_windows_roots(heng):
    eng, b, got = heng
    b.run_script.return_value = ("verify=20 unable to get local issuer certificate\ncert\n"
                                 "subject=CN=corp.example\nissuer=CN=Corp Root,O=Corp\n")
    eng.inspect_chain_once("u", "https://corp.example", [cert("AB", "CN=Corp Root, O=Corp")])
    assert "-verify_hostname" in b.run_script.call_args.args[1]
    name, verdict, error = got["chain"][0]
    assert error == "" and verdict.can_sync


def test_inspect_chain_rejects_bad_url_without_running_anything(heng):
    eng, b, got = heng
    eng.inspect_chain_once("u", "ftp://nope", [])
    b.run_script.assert_not_called()
    assert got["chain"][0][1] is None and "https" in got["chain"][0][2]


def test_demo_tools_fix_and_undo(qapp):
    fleet = DemoFleet(14)
    with mock.patch("certsync.demo.time.sleep"):
        before = {t.tool: t.status for t in fleet.tools("stephen-munro-wsl")}
        fleet.fix_tools("stephen-munro-wsl", {"python", "node", "java"})
        after = {t.tool: t.status for t in fleet.tools("stephen-munro-wsl")}
        fleet.undo_tools("stephen-munro-wsl")
    assert {before[k] for k in ("python", "node", "java")} == {"own"}
    assert {after[k] for k in ("python", "node", "java")} == {"ok"}
    assert {t.tool: t.status for t in fleet.tools("stephen-munro-wsl")} == before


def test_demo_chain_needs_sync_until_synced(qapp):
    fleet = DemoFleet(14)
    with mock.patch("certsync.demo.time.sleep"):
        v = trust.judge_chain(fleet.chain("stephen-munro-wsl", "https://registry.internal.example"),
                              fleet.windows_roots())
        assert v.can_sync and v.nodes[-1].in_windows
        st = next(s for s in fleet.statuses({"A"}) if s.name == "stephen-munro-wsl")
        fleet.sync(st, {"A"}, delay=False)
        assert trust.judge_chain(fleet.chain("stephen-munro-wsl", "https://x.example"), []).trusted


def test_trust_view_flow(qtbot):
    view = TrustView()
    qtbot.addWidget(view)
    asked = []
    view.tools_requested.connect(asked.append)
    view.set_distro("u", running=True)
    view.ensure_checked()
    view.ensure_checked()
    assert asked == ["u"]                         # checked once, not every time the tab is shown
    view.on_tools("u", trust.assess_tools(trust.parse_kv("curl=yes\npython=yes\npython_certifi=/c.pem\n"
                                                         "node=yes\n")), "")
    assert view.rows.count() == 5 and view.fix_all.isVisibleTo(view)
    fixes = []
    view.fix_requested.connect(lambda n, t: fixes.append((n, t)))
    view.fix_all.click()
    assert fixes == [("u", {"python", "node"})]


def test_trust_view_asleep_distro_is_not_checked(qtbot):
    view = TrustView()
    qtbot.addWidget(view)
    asked = []
    view.tools_requested.connect(asked.append)
    view.set_distro("sleepy", running=False)
    view.ensure_checked()
    assert asked == [] and "asleep" in view.tools_note.text()
