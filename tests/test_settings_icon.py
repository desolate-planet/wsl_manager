"""Settings file, Start with Windows (registry faked) and the .ico writer."""
from __future__ import annotations

import json
import struct
import sys

import pytest

from wslwatch import settings
from wslwatch.icon import ICO_SIZES, ico_bytes, raccoon_pngs
from wslwatch.settings import Settings, autostart_enabled, launch_command, migrate_autostart, set_autostart

# ---------------------------------------------------------------- settings file

def test_defaults_when_missing_or_corrupt(tmp_path):
    assert Settings.load(tmp_path / "none.json") == Settings()
    bad = tmp_path / "bad.json"
    bad.write_text("{oops")
    assert Settings.load(bad) == Settings()


def test_round_trip(tmp_path):
    path = tmp_path / "dir" / "settings.json"
    Settings(auto_sync=True).save(path)
    assert Settings.load(path) == Settings(auto_sync=True)
    assert not path.with_suffix(".tmp").exists()


def test_unknown_keys_and_wrong_types_are_ignored(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"auto_sync": "yes", "calm": False, "colour": "pink", "trust_url": 5}))
    assert Settings.load(path) == Settings()          # old "calm" key from earlier versions is ignored too


# ---------------------------------------------------------------- autostart

class FakeReg:
    """Just enough of winreg for the Run key."""

    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self):
        self.values: dict[str, str] = {}

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, path):  # noqa: N802 - winreg's names
        assert (root, path) == ("HKCU", settings.RUN_KEY)
        return self._Key()

    CreateKey = OpenKey

    def QueryValueEx(self, key, name):  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, _reserved, kind, value):  # noqa: N802
        assert kind == self.REG_SZ
        self.values[name] = value

    def DeleteValue(self, key, name):  # noqa: N802
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_autostart_on_off():
    reg = FakeReg()
    assert not autostart_enabled(reg)
    set_autostart(True, reg, command='"C:\\Apps\\WSL Watch.exe" --hidden')
    assert autostart_enabled(reg) and reg.values["WSL Watch"] == '"C:\\Apps\\WSL Watch.exe" --hidden'
    set_autostart(False, reg)
    set_autostart(False, reg)          # removing twice is fine
    assert not autostart_enabled(reg)



def test_old_certsync_settings_carry_over(tmp_path, monkeypatch):
    new, old = tmp_path / "wsl-watch" / "settings.json", tmp_path / "wsl-certsync" / "settings.json"
    old.parent.mkdir()
    old.write_text(json.dumps({"auto_sync": True}), encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_FILE", new)
    assert Settings.load(legacy=old).auto_sync is True          # no new file yet: read the old one
    Settings(auto_sync=False).save(new)
    assert Settings.load(legacy=old).auto_sync is False         # once saved, the new file wins


def test_old_certsync_autostart_entry_is_replaced():
    reg = FakeReg()
    assert migrate_autostart(reg) is False and reg.values == {}
    reg.values["WSL CertSync"] = '"C:\\Python\\pythonw.exe" -m certsync --hidden'
    assert migrate_autostart(reg) is True
    assert "WSL CertSync" not in reg.values
    assert reg.values["WSL Watch"].endswith(("-m wslwatch --hidden", '" --hidden'))

def test_launch_command_for_source_and_exe(monkeypatch):
    assert launch_command().endswith("-m wslwatch --hidden")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\WSL Watch.exe")
    assert launch_command() == '"C:\\Apps\\WSL Watch.exe" --hidden'


# ---------------------------------------------------------------- icon

def test_ico_layout():
    pngs = {16: b"a" * 10, 256: b"b" * 20}
    data = ico_bytes(pngs)
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind, count) == (0, 1, 2)
    entries = [struct.unpack_from("<BBBBHHII", data, 6 + 16 * i) for i in range(count)]
    assert [(e[0], e[6]) for e in entries] == [(16, 10), (0, 20)]            # 256 is stored as 0
    assert data[entries[0][7]:entries[0][7] + 10] == b"a" * 10
    assert data[entries[1][7]:] == b"b" * 20


@pytest.mark.usefixtures("qapp")
def test_raccoon_renders_as_png_at_every_size():
    pngs = raccoon_pngs()
    assert sorted(pngs) == sorted(ICO_SIZES)
    assert all(p.startswith(b"\x89PNG") for p in pngs.values())
