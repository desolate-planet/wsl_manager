"""Write the raccoon as a multi-size Windows .ico file, for the packaged exe and shortcuts."""
from __future__ import annotations

import struct
from pathlib import Path

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def ico_bytes(pngs: dict[int, bytes]) -> bytes:
    """Build an .ico file from PNG images keyed by their (square) size.

    Each entry is stored as PNG, which Windows Vista and later read directly. A size of 256 is written as 0 in
    the directory, as the format requires.
    """
    sizes = sorted(pngs)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    directory, images = b"", b""
    for s in sizes:
        data = pngs[s]
        dim = 0 if s >= 256 else s
        directory += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(images))
        images += data
    return header + directory + images


def raccoon_pngs(sizes=ICO_SIZES) -> dict[int, bytes]:
    """The raccoon rendered at each size, as PNG bytes. Needs a QGuiApplication."""
    from PySide6.QtCore import QBuffer, QIODevice

    from .raccoon import raccoon_pixmap
    out = {}
    for s in sizes:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        raccoon_pixmap(s).save(buf, "PNG")
        out[s] = bytes(buf.data())
    return out


def write_ico(path: Path) -> Path:
    """Render the raccoon and write it to `path` as an .ico file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ico_bytes(raccoon_pngs()))
    return path
