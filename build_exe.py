"""Build ``dist/WSL Watch.exe``, and with ``--installer`` also ``dist/WSL Watch Setup <version>.exe``.

    .venv\\Scripts\\pip install -r requirements-dev.txt
    .venv\\Scripts\\python build_exe.py --installer

The exe needs no Python on the target PC. The installer needs Inno Setup 6 on the build PC
(``winget install JRSoftware.InnoSetup``); set ISCC to its ISCC.exe if it is somewhere unusual.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "WSL Watch"


def main() -> int:
    """Render the icon, then run PyInstaller."""
    from PySide6.QtGui import QGuiApplication

    from wslwatch.icon import write_ico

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
    return build_installer() if "--installer" in sys.argv[1:] else 0


def find_iscc() -> str | None:
    """The Inno Setup compiler: $ISCC, then PATH, then the usual install folders."""
    candidates = [os.environ.get("ISCC"), shutil.which("iscc"),
                  str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"),
                  str(Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe")]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def build_installer() -> int:
    """Wrap the exe in a per-user installer, versioned from the package."""
    from wslwatch import __version__

    iscc = find_iscc()
    if not iscc:
        print("Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup", file=sys.stderr)
        return 1
    subprocess.run([iscc, "/Q", f"/DAppVersion={__version__}", str(ROOT / "installer" / "wslwatch.iss")], check=True)
    setup = ROOT / "dist" / f"{NAME} Setup {__version__}.exe"
    print(f"built {setup} ({setup.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
