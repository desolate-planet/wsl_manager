"""User settings, kept in one JSON file, and the Start with Windows registry entry."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "wsl-certsync"
SETTINGS_FILE = APP_DIR / "settings.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "WSL CertSync"


@dataclass
class Settings:
    """Everything the user can change that should survive a restart."""

    trust_url: str = "https://example.com"   # address the Health TLS check and the chain viewer use
    auto_sync: bool = False                  # sync as soon as new Windows certificates are detected

    @classmethod
    def load(cls, path: Path = SETTINGS_FILE) -> "Settings":
        """Read the settings file. Missing file, bad JSON or unknown keys fall back to defaults."""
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
    return f'"{pythonw if pythonw.exists() else exe}" -m certsync --hidden'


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
