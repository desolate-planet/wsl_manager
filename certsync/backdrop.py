"""Windows window chrome: a dark title bar everywhere, plus Mica and rounded corners on Windows 11 22H2 or later.

Every call here is best effort. On older Windows the attributes are unknown and DWM returns an error, which we
ignore, so the window keeps its normal painted background.
"""
from __future__ import annotations

import ctypes
import sys

MICA_BUILD = 22621                     # Windows 11 22H2: first build with DWMWA_SYSTEMBACKDROP_TYPE
DWMWA_USE_IMMERSIVE_DARK_MODE = 20     # Windows 10 20H1 and later
DWMWA_WINDOW_CORNER_PREFERENCE = 33    # Windows 11
DWMWA_SYSTEMBACKDROP_TYPE = 38         # Windows 11 22H2
DWMWCP_ROUND = 2
DWMSBT_MAINWINDOW = 2                  # Mica


class _Margins(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


def windows_build() -> int:
    """The Windows build number, or 0 when not on Windows."""
    return sys.getwindowsversion().build if sys.platform == "win32" else 0


def mica_supported() -> bool:
    """Whether this Windows can draw Mica behind a window."""
    return windows_build() >= MICA_BUILD


def _set(dwm, hwnd: int, attr: int, value: int) -> bool:
    v = ctypes.c_int(value)
    return dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v)) == 0


def apply(hwnd: int, mica: bool) -> bool:
    """Give the window a dark title bar, and Mica with rounded corners if `mica`. Returns True if Mica took."""
    if sys.platform != "win32":
        return False
    try:
        dwm = ctypes.windll.dwmapi
    except (AttributeError, OSError):
        return False
    _set(dwm, hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
    if not mica:
        return False
    _set(dwm, hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    margins = _Margins(-1, -1, -1, -1)                 # let the backdrop show through the whole client area
    dwm.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
    return _set(dwm, hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW)
