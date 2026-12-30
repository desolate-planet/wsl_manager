"""Health scoring and plain-language diagnosis for one distro. Pure functions, no I/O."""
from __future__ import annotations

from .backend import Sample


def health_score(state: str, s: Sample | None) -> int | None:
    """Score 0-100 from sync state, TLS check, disk, CPU and memory. None when the distro was not probed."""
    if s is None or state == "stopped" or s.error:
        return None
    sc = 100
    sc -= {"outofsync": 25, "error": 40}.get(state, 0)
    if s.trust == "fail":
        sc -= 30 if s.trust_reason == "cert" else 25
    sc -= 15 if s.disk_pct >= 90 else 6 if s.disk_pct >= 80 else 0
    sc -= 12 if s.cpu >= 90 else 5 if s.cpu >= 70 else 0
    sc -= 15 if s.mem_pct >= 90 else 6 if s.mem_pct >= 75 else 0
    return max(sc, 0)


def diagnose(state: str, s: Sample | None, cntlm: bool | None) -> tuple[str, str]:
    """The single most important thing wrong with a distro, as (message, level).

    Level is ``ok``, ``warn``, ``bad`` or ``idle``. Trust failures outrank resource warnings, because they are
    what stops work. `cntlm` is None when no CNTLM service exists, in which case it is never blamed.
    """
    if state == "stopped" or s is None:
        return "Asleep, not probed", "idle"
    if s.error:
        return "Probe failed", "bad"
    if s.trust == "fail":
        if s.trust_reason == "cert":
            if state == "outofsync":
                return "Certificates out of sync", "bad"
            return "TLS rejected: untrusted certificate", "bad"
        if s.proxy and cntlm is False:
            return "CNTLM is off", "bad"
        if not s.proxy:
            return "No proxy configured (proxyon?)", "bad"
        return "Network unreachable via proxy", "bad"
    if state == "outofsync":
        return "Certificates out of sync", "warn"
    if state == "error":
        return "Sync check failed", "bad"
    if s.disk_pct >= 90:
        return "Disk almost full", "warn"
    if s.mem_pct >= 90:
        return "Memory pressure", "warn"
    if s.cpu >= 90:
        return "CPU saturated", "warn"
    return "Healthy", "ok"


def is_broken(state: str, s: Sample | None, level: str) -> bool:
    """A real fault (failed TLS check, probe error, out of sync), not a passing CPU or memory spike."""
    return s is not None and (level == "bad" or state in ("outofsync", "error"))
