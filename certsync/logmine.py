"""Rule-free log analysis: group lines into message types, compare distros, compare before/after a sync."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .logdoctor import GENERIC, RULES, SEV_ORDER

_TS = [
    re.compile(r"^\[\s*\d+\.\d+\]\s*"),                                              # dmesg: [  12.345678]
    re.compile(r"^[A-Z][a-z]{2}\s+\d+\s+\d\d:\d\d:\d\d\s+\S+\s+"),                    # syslog: Dec 30 09:12:01 host
    # ISO timestamp followed by a host name, as journalctl -o short-iso prints it
    re.compile(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.,\d]*(Z|[+-]\d\d:?\d\d)?\s+(\S+\s+)?"),
]
_MASKS = [
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b[0-9a-f]{8,}\b"), "<hex>"),
    (re.compile(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b"), "<ip>"),
    (re.compile(r"(?<=[\s'\"(=])/[\w.\-+@/]{2,}"), "<path>"),
    (re.compile(r"\b\d+(\.\d+)*\b"), "<n>"),
]


def template(text: str) -> str:
    """Strip the timestamp and replace numbers, addresses and paths so repeats of one message look identical."""
    for rx in _TS:
        text = rx.sub("", text, count=1)
    for rx, repl in _MASKS:
        text = rx.sub(repl, text)
    return re.sub(r"\s+", " ", text).strip()[:220]


def line_sev(text: str) -> str:
    """Severity of one line: the worst of its keyword severity and any known rule it matches."""
    sev = next((s for s, rx in GENERIC if rx.search(text)), "info")
    for rule in RULES:
        if SEV_ORDER[rule.severity] > SEV_ORDER[sev] and rule.pattern.search(text):
            sev = rule.severity
    return sev


@dataclass
class Cluster:
    """All lines that share one message template."""

    template: str
    sample: str
    sev: str = "info"
    count: int = 0
    sources: set[str] = field(default_factory=set)
    idx: list[int] = field(default_factory=list)

    @property
    def interest(self) -> float:
        """Severe and rare messages score high; frequent routine chatter scores low."""
        return SEV_ORDER[self.sev] * 2 + 1 / math.log2(2 + self.count)


def mine(raw: list[tuple[str, str]]) -> list[Cluster]:
    """Group (source, text) lines by template, most interesting first."""
    groups: dict[str, Cluster] = {}
    for i, (src, text) in enumerate(raw):
        t = template(text)
        if not t:
            continue
        c = groups.get(t)
        if c is None:
            c = groups[t] = Cluster(t, text.strip())
        c.count += 1
        c.idx.append(i)
        c.sources.add(src)
        s = line_sev(text)
        if SEV_ORDER[s] > SEV_ORDER[c.sev]:
            c.sev = s
    return sorted(groups.values(), key=lambda c: (-c.interest, -c.count))


# ---------------------------------------------------------------- fleet comparison

@dataclass
class Column:
    """One message type in a fleet comparison."""

    template: str
    sample: str
    sev: str
    lift: float                      # share of broken distros having it minus share of healthy ones
    counts: dict[str, int]
    only_broken: bool = False


@dataclass
class Matrix:
    """Fleet comparison result: distros (broken first), the telling message types and a summary."""

    rows: list[str]                  # broken distros first
    broken: set[str]
    cols: list[Column]
    headline: str = ""


def fleet(per: dict[str, list[Cluster]], broken: set[str], top: int = 12) -> Matrix:
    """Find the message types that set the broken distros apart from the healthy ones.

    `per` maps each distro to its clusters. A message's lift is the share of broken distros that log it minus
    the share of healthy ones. With nothing to contrast against, the most severe rare messages are used instead."""
    names = sorted(per, key=lambda n: (n not in broken, n.lower()))
    bad = [n for n in names if n in broken]
    good = [n for n in names if n not in broken]
    table: dict[str, dict] = {}
    for n, clusters in per.items():
        for c in clusters:
            e = table.setdefault(c.template, {"sample": c.sample, "sev": c.sev, "counts": {}})
            e["counts"][n] = c.count
            if SEV_ORDER[c.sev] > SEV_ORDER[e["sev"]]:
                e["sev"] = c.sev
    cols = []
    for t, e in table.items():
        have = e["counts"]
        pb = sum(n in have for n in bad) / len(bad) if bad else 0.0
        pg = sum(n in have for n in good) / len(good) if good else 0.0
        lift = pb - pg
        sev = SEV_ORDER[e["sev"]]
        if bad and good:
            score = lift * 2 + sev * 0.35
            if sev == 0 and lift < 0.5:
                continue
        else:  # nothing to contrast against: favour severe messages seen on few distros
            score = sev + (1 - len(have) / max(len(names), 1))
            if sev == 0:
                continue
        only_broken = bool(bad and good and pb >= 0.5 and pg == 0)
        cols.append((score, Column(t, e["sample"], e["sev"], lift, have, only_broken=only_broken)))
    cols = [c for _, c in sorted(cols, key=lambda x: -x[0])[:top]]
    m = Matrix(names, set(bad), cols)
    shared = next((c for c in cols if c.only_broken), None)
    if shared:
        k = sum(n in shared.counts for n in bad)
        m.headline = f"{k} of {len(bad)} broken distros show a message that no healthy distro does"
    elif bad and good:
        m.headline = "No message is unique to the broken distros. The cause may not leave a trace in these logs."
    elif not names:
        m.headline = ""
    else:
        m.headline = "Everything looks healthy, so there is nothing to contrast. Showing the most severe messages."
    return m


# ---------------------------------------------------------------- since-baseline comparison

@dataclass
class Diff:
    """What changed in the logs after a baseline."""

    still: list[Cluster]    # problem messages that appeared again after the baseline
    quiet: list[Cluster]    # problem messages from before that have not reappeared
    fresh: list[Cluster]    # problem messages that did not exist before
    new_lines: int = 0


def compare(before: list[Cluster], after_new: list[Cluster], new_lines: int) -> Diff:
    """Compare problem messages before a baseline with those in the lines written after it.

    Only warning and worse are compared, so routine chatter does not count as a change."""
    bad = lambda c: SEV_ORDER[c.sev] >= 1  # noqa: E731
    b = {c.template: c for c in before if bad(c)}
    a = {c.template: c for c in after_new if bad(c)}
    return Diff(still=[a[t] for t in a if t in b], quiet=[b[t] for t in b if t not in a],
                fresh=[a[t] for t in a if t not in b], new_lines=new_lines)
