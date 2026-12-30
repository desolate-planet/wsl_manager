"""Entry script for the packaged exe (PyInstaller needs a plain script, not ``-m wslwatch``)."""
import sys

from wslwatch.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
