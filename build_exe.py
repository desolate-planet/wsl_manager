"""Build a single-file ``dist/WSL CertSync.exe`` with the raccoon icon.

    .venv\\Scripts\\pip install -r requirements-dev.txt
    .venv\\Scripts\\python build_exe.py

The exe needs no Python on the target PC. Copy it anywhere (for example ``%LOCALAPPDATA%\\Programs``) and run it;
"Start with Windows" in the tray menu then points at wherever it lives.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "WSL CertSync"


def main() -> int:
    """Render the icon, then run PyInstaller."""
    from PySide6.QtGui import QGuiApplication

    from certsync.icon import write_ico

    app = QGuiApplication([])  # noqa: F841 - painting the icon needs a Qt application
    ico = write_ico(ROOT / "build" / "raccoon.ico")

    import PyInstaller.__main__
    PyInstaller.__main__.run([
        str(ROOT / "launcher.py"),
        "--name", NAME,
        "--onefile",
        "--windowed",                 # no console window
        "--icon", str(ico),
        "--noconfirm",
        "--clean",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build" / "pyinstaller"),
        "--specpath", str(ROOT / "build"),
        # Only the Qt modules the app uses; leaving the rest out keeps the exe much smaller.
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.QtMultimedia",
        "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "tkinter",
    ])
    exe = ROOT / "dist" / f"{NAME}.exe"
    print(f"built {exe} ({exe.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
