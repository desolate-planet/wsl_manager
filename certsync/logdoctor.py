"""Log doctor: classify log lines and recognise well-known failure signatures."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SEV_ORDER = {"info": 0, "warn": 1, "err": 2, "crit": 3}


@dataclass(frozen=True)
class Rule:
    """A known failure signature and what to tell the user about it."""

    id: str
    pattern: re.Pattern
    title: str
    severity: str
    why: str
    fix: tuple[str, str] | None = None  # (action id, button label)


def _r(pat: str) -> re.Pattern:
    """Case-insensitive pattern."""
    return re.compile(pat, re.I)


RULES: list[Rule] = [
    Rule("cert_untrusted",
         _r(r"unable to get local issuer certificate|certificate signed by unknown authority|CERTIFICATE_VERIFY_FAILED|"
            r"self[- ]signed certificate|UNABLE_TO_GET_ISSUER_CERT|SSL certificate problem|curl: \(60\)|"
            r"server certificate verification failed|certificate verification failed|certificate is NOT trusted|"
            r"failed to verify certificate"),
         "Untrusted certificate authority", "crit",
         "A connection presented a certificate chain this distro does not trust. This is the classic symptom of a new "
         "company root certificate that was installed on Windows but never copied into WSL. "
         "If a sync does not clear it, "
         "the failing tool probably uses its own store (Python certifi, Node, Java).",
         ("sync", "Sync certificates now")),
    Rule("cert_expired", _r(r"certificate has expired|CERT_HAS_EXPIRED|expired certificate"),
         "Expired certificate", "err",
         "The server or a CA certificate in the chain is past its end date. Syncing will not help; the certificate "
         "itself has to be renewed, or the system clock is wrong."),
    Rule("clock", _r(r"certificate is not yet valid|not yet valid|clock skew|time went backwards|clock wrong by"),
         "System clock looks wrong", "err",
         "WSL clocks can drift after the PC sleeps. Certificates then look 'not yet valid' or expired. Running "
         "'wsl --shutdown' and reopening the distro resyncs the clock."),
    Rule("hostname", _r(r"no alternative certificate subject name|hostname mismatch|does not match certificate|"
                        r"SSL: no alternative"),
         "Certificate does not match the host name", "warn",
         "The certificate is trusted but was issued for a different name than the one being used. Check the URL "
         "or any proxy that re-signs traffic."),
    Rule("proxy_auth", _r(r"407 Proxy Authentication Required|Proxy Authentication Required"),
         "Proxy wants credentials", "err",
         "A proxy answered but rejected the request because it did not receive valid credentials."),
    Rule("proxy_down", _r(r"Connection refused.*(3128|8080|proxy)|Failed to connect to .*proxy|Could not resolve proxy|"
                          r"Proxy CONNECT aborted|Cannot connect to proxy|ProxyError"),
         "Proxy unreachable", "err",
         "The distro tried to use a proxy and could not reach it. Check that the proxy is running and that the "
         "distro's proxy settings point at an address it can reach."),
    Rule("dns", _r(r"Temporary failure in name resolution|Could not resolve host|Name or service not known"),
         "DNS lookups are failing", "err",
         "Host names are not resolving. After connecting to or leaving a VPN, 'wsl --shutdown' often clears it."),
    Rule("disk_full", _r(r"No space left on device|disk quota exceeded"),
         "Disk is full", "crit",
         "A write failed because the distro's disk has no free space. The Disk tab shows what is using it and "
         "whether the VHDX can be compacted.",
         ("disk", "Open disk map")),
    Rule("oom", _r(r"Out of memory: Killed process|oom-kill|oom_reaper|Memory cgroup out of memory"),
         "Processes killed for lack of memory", "crit",
         "The kernel ran out of memory and killed a process. The Memory tab shows what is using it; the VM limit "
         "can be raised in .wslconfig.",
         ("memory", "Open memory view")),
    Rule("net_timeout", _r(r"Network is unreachable|Connection timed out|Operation timed out|Connection reset by peer"),
         "Network timeouts", "warn",
         "Connections are timing out or being cut. Look for a VPN change, a firewall, or a proxy that needs to be on."),
    Rule("apt_lock", _r(r"Could not get lock /var/lib/dpkg|dpkg was interrupted|Unable to acquire the dpkg"),
         "Package manager is locked", "warn",
         "Another apt or dpkg process holds the lock, or a previous run was interrupted. 'sudo dpkg --configure -a' "
         "usually repairs it."),
    Rule("unit_failed", _r(r"Failed to start|Main process exited, code=exited, status=[1-9]|entered failed state"),
         "A service failed to start", "warn",
         "A systemd unit did not start cleanly. The lines show which one."),
]

GENERIC = [  # fallback severity from keywords, worst first
    ("crit", re.compile(r"\b(fatal|panic|segfault|critical)\b", re.I)),
    ("err", re.compile(r"\b(error|failed|failure|denied|refused|cannot|unable)\b", re.I)),
    ("warn", re.compile(r"\b(warn|warning|timeout|timed out|deprecated)\b", re.I)),
]


@dataclass
class Line:
    """One log line with its classification."""

    n: int
    src: str
    text: str
    sev: str = "info"
    finding: int = -1                       # index of the first finding that matched
    span: tuple[int, int] | None = None     # matched part, for highlighting


@dataclass
class Finding:
    """All lines that matched one rule."""

    rule: Rule
    lines: list[int] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Number of matching lines."""
        return len(self.lines)


def classify(raw: list[tuple[str, str]]) -> tuple[list[Line], list[Finding]]:
    """Give every (source, text) line a severity and group the lines that match a known rule.

    Returns the lines in order and the findings, worst first. A line's severity is the highest of its keyword
    severity and the severity of any rule it matches; `span` marks the first rule match for highlighting.
    """
    lines = [Line(i, src, text.rstrip()) for i, (src, text) in enumerate(raw)]
    by_rule: dict[str, Finding] = {}
    for ln in lines:
        for sev, rx in GENERIC:
            if rx.search(ln.text):
                ln.sev = sev
                break
        for rule in RULES:
            m = rule.pattern.search(ln.text)
            if not m:
                continue
            f = by_rule.setdefault(rule.id, Finding(rule))
            f.lines.append(ln.n)
            if SEV_ORDER[rule.severity] >= SEV_ORDER[ln.sev]:
                ln.sev = rule.severity
            if ln.span is None:
                ln.span = m.span()
    findings = sorted(by_rule.values(), key=lambda f: (-SEV_ORDER[f.rule.severity], -f.count))
    for i in reversed(range(len(findings))):  # reversed, so a line in several findings keeps the first one
        for n in findings[i].lines:
            lines[n].finding = i
    return lines, findings
