"""Entry point: ``python -m certsync [--demo N] [--hidden]``."""
import argparse
import ctypes
import sys

from PySide6.QtWidgets import QApplication

from .demo import DemoFleet
from .raccoon import raccoon_icon
from .ui import Tray

APP_ID = "WslCertSync.Raccoon.1"


def main() -> int:
    """Parse arguments, start the Qt app with the tray icon and run the event loop."""
    ap = argparse.ArgumentParser(prog="certsync")
    ap.add_argument("--hidden", action="store_true", help="start in the tray only")
    ap.add_argument("--demo", type=int, metavar="N", default=0,
                    help="simulate N WSL distros (no wsl.exe calls, nothing is changed)")
    ap.add_argument("--trust-url", default=None, help="HTTPS URL each distro requests to prove it trusts the right CAs")
    ap.add_argument("--cntlm-port", type=int, default=3128, help="local CNTLM proxy port (default 3128)")
    args, qt_args = ap.parse_known_args()
    if sys.platform == "win32":
        # Without its own app ID Windows files this window under python.exe and shows the Python icon on the taskbar.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("WSL CertSync")
    app.setWindowIcon(raccoon_icon())
    app.setQuitOnLastWindowClosed(False)
    demo = DemoFleet(args.demo) if args.demo > 0 else None
    tray = Tray(app, demo=demo, trust_url=args.trust_url, cntlm_port=args.cntlm_port)
    if not args.hidden:
        tray.show_window()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
