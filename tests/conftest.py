"""Shared fixtures. No test touches wsl.exe, PowerShell or the network: `backend._run` is always faked."""
from __future__ import annotations

import os
import subprocess
from collections.abc import Callable

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # before any Qt import

from certsync import backend  # noqa: E402
from certsync.backend import DistroStatus, Sample, WinCert  # noqa: E402


def completed(stdout: bytes | str = b"", returncode: int = 0, stderr: bytes = b"") -> subprocess.CompletedProcess:
    """A finished process as `subprocess.run` would return it."""
    if isinstance(stdout, str):
        stdout = stdout.encode()
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class FakeRun:
    """Stands in for `backend._run`. Records every call; answers from a handler or a queue of results."""

    def __init__(self, handler: Callable[..., subprocess.CompletedProcess] | None = None):
        self.calls: list[dict] = []
        self.queue: list[subprocess.CompletedProcess] = []
        self.handler = handler

    def __call__(self, args, input=None, timeout=120):  # noqa: A002 - mirrors backend._run
        self.calls.append({"args": list(args), "input": input, "timeout": timeout})
        if self.handler:
            return self.handler(list(args), input)
        if self.queue:
            return self.queue.pop(0)
        return completed()


@pytest.fixture(autouse=True)
def no_real_processes(monkeypatch):
    """Fail loudly if any test reaches the real subprocess layer."""
    def refuse(*a, **k):
        raise AssertionError("test tried to run a real process")
    monkeypatch.setattr(backend, "_run", refuse)


@pytest.fixture
def fake_run(monkeypatch) -> FakeRun:
    """Install a FakeRun as `backend._run` and return it."""
    fake = FakeRun()
    monkeypatch.setattr(backend, "_run", fake)
    return fake


def cert(thumb: str, subject: str = "CN=Test Root", der: bytes = b"\x30\x82demo") -> WinCert:
    """A WinCert with a recognisable thumbprint."""
    return WinCert(thumb, subject, "2030-01-01", der)


def status(name: str, state: str = "synced", win: set[str] | None = None) -> DistroStatus:
    """A DistroStatus in the given state."""
    win = win or {"A", "B"}
    st = DistroStatus(name, running=state != "stopped")
    if state == "synced":
        st.installed = set(win)
    elif state == "outofsync":
        st.installed = set(list(win)[:-1])
        st.missing = 1
    elif state == "error":
        st.error = "boom"
    return st


def sample(**kw) -> Sample:
    """A healthy Sample, with any field overridden."""
    base = {"cpu": 10.0, "mem_pct": 20.0, "disk_pct": 30.0, "trust": "ok", "proxy": "", "used_mb": 1000.0}
    base.update(kw)
    return Sample(**base)
