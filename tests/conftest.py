"""Shared fixtures. No test touches wsl.exe or PowerShell: `backend._run` and `backend._spawn` are faked."""
from __future__ import annotations

import os
import subprocess

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # before any Qt import

from wslwatch import backend  # noqa: E402
from wslwatch.backend import DistroStatus, WinCert  # noqa: E402


def completed(stdout: bytes | str = b"", returncode: int = 0, stderr: bytes = b"") -> subprocess.CompletedProcess:
    """A finished process as `subprocess.run` would return it."""
    if isinstance(stdout, str):
        stdout = stdout.encode()
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class FakeRun:
    """Stands in for `backend._run`: records every call and answers from a handler or a queue."""

    def __init__(self):
        self.calls: list[dict] = []
        self.queue: list[subprocess.CompletedProcess] = []
        self.handler = None

    def __call__(self, args, input=None, timeout=120):  # noqa: A002 - mirrors backend._run
        self.calls.append({"args": list(args), "input": input})
        if self.handler:
            return self.handler(list(args), input)
        return self.queue.pop(0) if self.queue else completed()


@pytest.fixture(autouse=True)
def no_real_processes(monkeypatch):
    """Fail loudly if any test reaches the real subprocess layer."""
    def refuse(*a, **k):
        raise AssertionError("test tried to run a real process")
    monkeypatch.setattr(backend, "_run", refuse)
    monkeypatch.setattr(backend, "_spawn", refuse)
    monkeypatch.setattr(backend, "_open", refuse)


@pytest.fixture
def fake_run(monkeypatch) -> FakeRun:
    """Install a FakeRun as `backend._run` and return it."""
    fake = FakeRun()
    monkeypatch.setattr(backend, "_run", fake)
    return fake


def cert(thumb: str, der: bytes = b"\x30\x82demo") -> WinCert:
    """A WinCert with a recognisable thumbprint."""
    return WinCert(thumb, f"CN={thumb}", der)


def status(name: str, state: str) -> DistroStatus:
    """A DistroStatus in the given state."""
    st = DistroStatus(name, running=state != "asleep")
    if state == "synced":
        st.installed = {"A"}
    elif state == "outofsync":
        st.installed, st.missing = set(), 1
    elif state == "error":
        st.error = "boom"
    return st
