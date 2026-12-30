"""The demo fleet and the layout maths behind the treemap and bubble views."""
from __future__ import annotations

import itertools
import math

import pytest
from PySide6.QtCore import QRectF

from certsync.demo import DemoFleet, Profile
from certsync.inspect_ui import fmt_kb, pack_bubbles, squarify
from certsync.logdoctor import classify

# ---------------------------------------------------------------- demo


def test_profiles_are_deterministic_per_name():
    assert Profile.for_name("alex-dev-wsl") == Profile.for_name("alex-dev-wsl")
    assert Profile.for_name("alex-dev-wsl") != Profile.for_name("priya-data-science")


def test_bad_cert_profile_shows_up_in_health_and_logs():
    fleet = DemoFleet(14)
    name = "stephen-munro-wsl"                       # forced to have bad certificates
    assert fleet.profile(name).badcert
    assert fleet.sample(name, cntlm_up=True).trust_reason == "cert"
    _, findings = classify(fleet.logs(name))
    assert "cert_untrusted" in {f.rule.id for f in findings}


def test_after_sync_logs_extend_the_before_logs():
    fleet = DemoFleet(3)
    before, after = fleet.logs("alex-dev-wsl"), fleet.logs("alex-dev-wsl", after_sync=True)
    assert after[:len(before)] == before and len(after) > len(before)


def test_demo_fleet_is_stable_and_sync_fixes_it():
    fleet = DemoFleet(14)
    win = {f"T{i}" for i in range(30)}
    first = fleet.statuses(win)
    assert [s.name for s in fleet.statuses(win)] == [s.name for s in first]
    for s in first:
        fleet.sync(s, win, delay=False)
    assert {s.state for s in fleet.statuses(win)} == {"synced"}


def test_initial_known_leaves_three_certificates_new():
    assert len({"A", "B", "C", "D", "E"} - DemoFleet.initial_known({"A", "B", "C", "D", "E"})) == 3


def test_cntlm_outage_window():
    assert DemoFleet.cntlm_up(10) and not DemoFleet.cntlm_up(80)


# ---------------------------------------------------------------- layout

@pytest.mark.parametrize("sizes", [[5, 3, 1], [10, 7, 5, 4, 3, 2.5, 2, 1.5, 1, 0.8], [1]])
def test_squarify_tiles_the_rectangle_in_proportion(sizes):
    rect = QRectF(0, 0, 400, 300)
    rects = squarify(sizes, rect)
    total = sum(sizes)
    for s, r in zip(sizes, rects, strict=True):
        assert r.width() * r.height() == pytest.approx(rect.width() * rect.height() * s / total, rel=1e-6)
        assert rect.adjusted(-1e-6, -1e-6, 1e-6, 1e-6).contains(r)
    for a, b in itertools.combinations(rects, 2):
        inter = a.intersected(b)
        assert inter.width() * inter.height() == pytest.approx(0, abs=1e-6)


def test_squarify_handles_empty_input():
    assert squarify([0, 0], QRectF(0, 0, 10, 10)) == [QRectF(), QRectF()]


def test_pack_bubbles_fits_without_overlap():
    weights = [100, 80, 40, 20, 10, 10, 5, 2, 1]
    w, h = 420, 300
    circles = pack_bubbles(weights, w, h)
    for (x1, y1, r1), (x2, y2, r2) in itertools.combinations(circles, 2):
        assert math.hypot(x1 - x2, y1 - y2) >= r1 + r2 - 1e-6
    for x, y, r in circles:
        assert abs(x) + r <= w / 2 + 1e-6 and abs(y) + r <= h / 2 + 1e-6
    radii = [r for *_, r in circles]
    assert radii[0] == max(radii)                   # biggest weight, biggest bubble


@pytest.mark.parametrize("kb, text", [(512, "512 kB"), (2048, "2 MB"), (5 * 1024 * 1024, "5.0 GB"),
                                      (3 * 1024 ** 3, "3.0 TB")])
def test_fmt_kb(kb, text):
    assert fmt_kb(kb) == text
