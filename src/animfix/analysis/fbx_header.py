"""Read FBX GlobalSettings (units, axes, frame rate) without Blender.

Blender's importer normalizes units and axes, so a re-import hides what an engine will see.
These values come straight from the file.
"""

from __future__ import annotations

import re
import struct

# FBX TimeMode enum -> frames per second
TIME_MODES = {
    1: 120.0,
    2: 100.0,
    3: 60.0,
    4: 50.0,
    5: 48.0,
    6: 30.0,
    7: 30.0,
    8: 29.97,
    9: 29.97,
    10: 25.0,
    11: 24.0,
    12: 1000.0,
    13: 23.976,
    15: 96.0,
    16: 72.0,
    17: 59.94,
    18: 119.88,
}
AXES = {0: "X", 1: "Y", 2: "Z"}
NUMBER_PROPS = [
    "UpAxis",
    "UpAxisSign",
    "FrontAxis",
    "FrontAxisSign",
    "CoordAxis",
    "CoordAxisSign",
    "OriginalUpAxis",
    "UnitScaleFactor",
    "OriginalUnitScaleFactor",
    "TimeMode",
    "CustomFrameRate",
]


def _binary_property(blob: bytes, name: str):
    """Value of a Properties70 'P' record whose first string is `name`."""
    marker = struct.pack("<I", len(name)) + name.encode()
    index = blob.find(b"S" + marker)
    if index < 0:
        return None
    pos = index + 1 + len(marker)
    for _ in range(8):
        code = blob[pos : pos + 1]
        pos += 1
        if code == b"S" or code == b"R":
            (length,) = struct.unpack_from("<I", blob, pos)
            pos += 4 + length
        elif code == b"D":
            return struct.unpack_from("<d", blob, pos)[0]
        elif code == b"F":
            return struct.unpack_from("<f", blob, pos)[0]
        elif code == b"I":
            return struct.unpack_from("<i", blob, pos)[0]
        elif code == b"L":
            return struct.unpack_from("<q", blob, pos)[0]
        elif code == b"Y":
            return struct.unpack_from("<h", blob, pos)[0]
        else:
            return None
    return None


def _ascii_property(text: str, name: str):
    match = re.search(rf'P:\s*"{re.escape(name)}"\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*([-\d.eE+]+)', text)
    if not match:
        return None
    value = match.group(1)
    return float(value) if any(c in value for c in ".eE") else int(value)


def read(path: str) -> dict:
    with open(path, "rb") as handle:
        head = handle.read(64)
        handle.seek(0)
        blob = handle.read()
    binary = head.startswith(b"Kaydara FBX Binary")
    info: dict = {"format": "binary" if binary else "ascii"}
    if binary:
        info["version"] = struct.unpack_from("<I", head, 23)[0]
        values = {name: _binary_property(blob, name) for name in NUMBER_PROPS}
        creator = re.search(rb"Creator\x00?.{0,8}?([\x20-\x7e]{4,80})", blob[:20000])
    else:
        text = blob.decode("utf-8", errors="replace")
        version = re.search(r"FBXVersion:\s*(\d+)", text)
        info["version"] = int(version.group(1)) if version else None
        values = {name: _ascii_property(text, name) for name in NUMBER_PROPS}
        creator = re.search(r'Creator:\s*"([^"]+)"', text)
    if creator:
        found = creator.group(1)
        info["creator"] = found.decode(errors="replace") if isinstance(found, bytes) else found
    info.update({k: v for k, v in values.items() if v is not None})
    unit = values.get("UnitScaleFactor")
    if unit is not None:
        info["unit"] = {1.0: "cm", 100.0: "m", 0.1: "mm", 2.54: "inch"}.get(round(unit, 4), f"{unit} cm")
    if values.get("UpAxis") is not None:
        sign = "-" if (values.get("UpAxisSign") or 1) < 0 else "+"
        info["up"] = sign + AXES.get(values["UpAxis"], "?")
    if values.get("FrontAxis") is not None:
        sign = "-" if (values.get("FrontAxisSign") or 1) < 0 else "+"
        info["front"] = sign + AXES.get(values["FrontAxis"], "?")
    mode = values.get("TimeMode")
    if mode == 14:
        info["fps"] = values.get("CustomFrameRate")
    elif mode in TIME_MODES:
        info["fps"] = TIME_MODES[mode]
    return info
