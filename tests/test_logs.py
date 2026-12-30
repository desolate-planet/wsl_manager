"""Known-fix rules (logdoctor) and rule-free analysis (logmine)."""
from __future__ import annotations

import pytest

from certsync.demo import PROBLEMS, ROUTINE
from certsync.logdoctor import RULES, classify
from certsync.logmine import compare, fleet, line_sev, mine, template

RULE_SAMPLES = {
    "cert_untrusted": PROBLEMS["cert"],
    "disk_full": PROBLEMS["disk"],
    "dns": PROBLEMS["dns"],
    "oom": [PROBLEMS["oom"][0]],
    "clock": [PROBLEMS["clock"][1]],
    "cert_expired": [("x", "SSL routines::certificate has expired")],
    "proxy_auth": [("x", "HTTP/1.1 407 Proxy Authentication Required")],
    "proxy_down": [("x", "curl: (7) Failed to connect to proxy.corp port 8080")],
    "apt_lock": [("x", "E: Could not get lock /var/lib/dpkg/lock-frontend")],
}


# ---------------------------------------------------------------- rules

@pytest.mark.parametrize("rule_id, lines", RULE_SAMPLES.items())
def test_each_rule_recognises_its_messages(rule_id, lines):
    _, findings = classify(lines)
    assert rule_id in {f.rule.id for f in findings}


def test_routine_lines_match_no_rule():
    routine = [(src, text) for src, texts in ROUTINE.items() for text in texts if "ERROR" not in text]
    _, findings = classify(routine)
    assert findings == []


def test_every_rule_has_an_explanation():
    for rule in RULES:
        assert rule.title and len(rule.why) > 40, rule.id


def test_classify_marks_severity_span_and_finding():
    lines, findings = classify([("s", "all good"),
                                ("s", "curl: (60) SSL certificate problem: unable to get local issuer certificate"),
                                ("s", "warning: low battery")])
    assert [ln.sev for ln in lines] == ["info", "crit", "warn"]
    hit = lines[1]
    assert hit.finding == 0 and findings[0].rule.id == "cert_untrusted"
    assert hit.text[hit.span[0]:hit.span[1]] == "curl: (60)"      # the first matching part is highlighted
    assert lines[0].finding == -1 and lines[2].finding == -1


def test_findings_sorted_worst_first():
    _, findings = classify([("s", "Could not resolve host: x")] * 3 + [("s", "No space left on device")])
    assert [f.rule.id for f in findings] == ["disk_full", "dns"]
    assert findings[1].count == 3


# ---------------------------------------------------------------- templates and clusters

@pytest.mark.parametrize("raw, expected", [
    ("[   12.345678] EXT4-fs (sdc): mounted", "EXT4-fs (sdc): mounted"),
    ("Dec 30 09:12:01 host sshd[1204]: Accepted from 10.1.2.3 port 5555", "sshd[<n>]: Accepted from <ip> port <n>"),
    ("2025-12-30T09:12:01+0000 host app: open /var/lib/x.db failed", "app: open <path> failed"),
    ("layer 0x7f3a sha deadbeefcafe", "layer <hex> sha <hex>"),
])
def test_template_masks_variable_parts(raw, expected):
    assert template(raw) == expected


def test_mine_groups_repeats_and_ranks_rare_errors_first():
    raw = [("syslog", f"Dec 30 09:00:{i:02d} h cron[{i}]: job ran") for i in range(30)]
    raw += [("syslog", "Dec 30 09:01:00 h app: fatal error opening socket")]
    clusters = mine(raw)
    assert len(clusters) == 2
    assert clusters[0].sev == "crit" and clusters[0].count == 1
    assert clusters[1].count == 30 and clusters[1].idx == list(range(30))


def test_line_sev():
    assert (line_sev("kernel panic"), line_sev("Error: x"), line_sev("deprecated"), line_sev("ok")) == \
        ("crit", "err", "warn", "info")


# ---------------------------------------------------------------- fleet and since-baseline

CERT = "curl: (60) SSL certificate problem: unable to get local issuer certificate"
NOISE = "systemd: Started session"


def logs_for(*messages):
    return mine([("syslog", m) for m in messages])


def test_fleet_finds_message_only_broken_distros_share():
    per = {"bad1": logs_for(CERT, NOISE), "bad2": logs_for(CERT, NOISE),
           "ok1": logs_for(NOISE), "ok2": logs_for(NOISE, "Error: unrelated")}
    m = fleet(per, broken={"bad1", "bad2"})
    assert m.rows[:2] == ["bad1", "bad2"]
    top = m.cols[0]
    assert top.only_broken and top.sample == CERT and set(top.counts) == {"bad1", "bad2"}
    assert "2 of 2 broken distros" in m.headline


def test_fleet_says_so_when_nothing_is_unique():
    per = {"bad": logs_for("Error: shared"), "ok": logs_for("Error: shared")}
    m = fleet(per, broken={"bad"})
    assert not any(c.only_broken for c in m.cols)
    assert m.headline.startswith("No message is unique")


def test_fleet_without_contrast_lists_severe_messages():
    m = fleet({"a": logs_for("fatal: x", NOISE)}, broken=set())
    assert [c.sev for c in m.cols] == ["crit"]


def test_compare_splits_still_quiet_and_new():
    before = logs_for(CERT, "Could not resolve host: a", NOISE)
    after = logs_for(CERT, "No space left on device", NOISE)
    d = compare(before, after, new_lines=3)
    assert [c.sample for c in d.still] == [CERT]
    assert [c.sample for c in d.quiet] == ["Could not resolve host: a"]
    assert [c.sample for c in d.fresh] == ["No space left on device"]
    assert d.new_lines == 3
