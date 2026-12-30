"""Health scoring and diagnosis."""
from __future__ import annotations

import pytest

from certsync.health import diagnose, health_score, is_broken
from tests.conftest import sample


def test_healthy_distro_scores_100():
    assert health_score("synced", sample()) == 100


@pytest.mark.parametrize("state, s", [("stopped", sample()), ("synced", None), ("synced", sample(error="x"))])
def test_no_score_when_not_probed(state, s):
    assert health_score(state, s) is None


@pytest.mark.parametrize("state, kw, expected", [
    ("outofsync", {}, 75),
    ("synced", {"trust": "fail", "trust_reason": "cert"}, 70),
    ("synced", {"disk_pct": 95}, 85),
    ("synced", {"cpu": 95, "mem_pct": 95}, 73),
    ("error", {"trust": "fail", "trust_reason": "cert", "disk_pct": 95, "cpu": 95, "mem_pct": 95}, 0),
])
def test_score_penalties(state, kw, expected):
    assert health_score(state, sample(**kw)) == expected


@pytest.mark.parametrize("state, kw, cntlm, message, level", [
    ("stopped", None, None, "Asleep, not probed", "idle"),
    ("synced", {"error": "x"}, None, "Probe failed", "bad"),
    ("outofsync", {"trust": "fail", "trust_reason": "cert"}, None, "Certificates out of sync", "bad"),
    ("synced", {"trust": "fail", "trust_reason": "cert"}, None, "TLS rejected: untrusted certificate", "bad"),
    ("synced", {"trust": "fail", "trust_reason": "network", "proxy": "http://p:3128"}, False, "CNTLM is off", "bad"),
    ("synced", {"trust": "fail", "trust_reason": "network"}, None, "No proxy configured (proxyon?)", "bad"),
    ("synced", {"trust": "fail", "trust_reason": "network", "proxy": "http://p"}, True,
     "Network unreachable via proxy", "bad"),
    ("outofsync", {}, None, "Certificates out of sync", "warn"),
    ("synced", {"disk_pct": 91}, None, "Disk almost full", "warn"),
    ("synced", {}, None, "Healthy", "ok"),
])
def test_diagnose(state, kw, cntlm, message, level):
    s = None if kw is None else sample(**kw)
    assert diagnose(state, s, cntlm) == (message, level)


def test_cntlm_is_never_blamed_when_not_installed():
    s = sample(trust="fail", trust_reason="network", proxy="http://p:3128")
    assert diagnose("synced", s, None)[0] != "CNTLM is off"


def test_cpu_spike_is_not_broken_but_trust_failure_is():
    assert not is_broken("synced", sample(cpu=99), diagnose("synced", sample(cpu=99), None)[1])
    s = sample(trust="fail", trust_reason="cert")
    assert is_broken("synced", s, diagnose("synced", s, None)[1])
    assert not is_broken("outofsync", None, "idle")   # asleep distros are never counted
