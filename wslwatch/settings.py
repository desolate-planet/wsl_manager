"""User settings, kept in one JSON file, and the Start with Windows registry entry."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "wsl-watch"
SETTINGS_FILE = APP_DIR / "settings.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "WSL Watch"
# Before 0.2.0 the app was called WSL CertSync.
LEGACY_SETTINGS_FILE = APP_DIR.with_name("wsl-certsync") / "settings.json"
LEGACY_RUN_VALUE = "WSL CertSync"


@dataclass
class Settings:
    """Everything the user can change that should survive a restart."""

    auto_sync: bool = False          # sync as soon as a distro is found to need it

    @classmethod
    def load(cls, path: Path | None = None, legacy: Path | None = None) -> "Settings":
        """Read the settings file. With no `path`, read the app's own file, or the old CertSync one (or `legacy`)
        if there is none yet. Missing file, bad JSON or unknown keys fall back to defaults."""
        if path is None:
            path, legacy = SETTINGS_FILE, legacy or LEGACY_SETTINGS_FILE
        if legacy is not None and not path.exists() and legacy.exists():
            path = legacy
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name: f.type for f in fields(cls)}
        s = cls()
        for key, value in raw.items() if isinstance(raw, dict) else ():
            if key in known and isinstance(value, type(getattr(s, key))):
                setattr(s, key, value)
        return s

    def save(self, path: Path = SETTINGS_FILE) -> None:
        """Write the settings file, creating its folder if needed."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        tmp.replace(path)


def launch_command() -> str:
    """Command line that starts this app hidden in the tray: the packaged exe, or pythonw for a source install."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --hidden'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" -m wslwatch --hidden'


def _winreg():
    import winreg  # Windows only; imported lazily so the module loads anywhere
    return winreg


def autostart_enabled(reg=None) -> bool:
    """True if a Start with Windows entry exists for the current user."""
    reg = reg or _winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
            reg.QueryValueEx(key, RUN_VALUE)
        return True
    except OSError:
        return False


def migrate_autostart(reg=None) -> bool:
    """Replace an old WSL CertSync autostart entry, which runs a module that no longer exists. True if found."""
    reg = reg or _winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
            reg.QueryValueEx(key, LEGACY_RUN_VALUE)
    except OSError:
        return False
    with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
        reg.DeleteValue(key, LEGACY_RUN_VALUE)
    set_autostart(True, reg)
    return True


def set_autostart(on: bool, reg=None, command: str | None = None) -> None:
    """Add or remove the per-user Start with Windows entry. Needs no admin rights."""
    reg = reg or _winreg()
    with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            reg.SetValueEx(key, RUN_VALUE, 0, reg.REG_SZ, command or launch_command())
        else:
            try:
                reg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
