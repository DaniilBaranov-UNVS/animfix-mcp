"""Read animation clip definitions from a Unity model .meta file.

Unity keeps several clips in one FBX take and stores their frame ranges in the importer
settings, so a clip check has to be done per range, not per file.
"""

from __future__ import annotations

import os
import re

_FIELD = re.compile(r"^\s+(name|firstFrame|lastFrame|loopTime|takeName):\s*(.*)$")


def clips(asset_path: str) -> list[dict]:
    """Clips defined for a model file: [{name, first, last, loop, take}] (frames of the take)."""
    meta = asset_path + ".meta"
    if not os.path.isfile(meta):
        return []
    out, current, inside = [], None, False
    with open(meta, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip().startswith("clipAnimations:"):
                inside = not line.strip().endswith("[]")
                continue
            if not inside:
                continue
            if re.match(r"^\s{0,4}\S", line) and not line.lstrip().startswith("-"):
                break  # left the clipAnimations block
            if re.match(r"^\s+- serializedVersion:", line):
                current = {}
                out.append(current)
                continue
            found = _FIELD.match(line)
            if found and current is not None:
                key, value = found.group(1), found.group(2).strip()
                if key == "name" and "name" in current:
                    continue  # nested curve/event names
                if key in ("firstFrame", "lastFrame"):
                    current["first" if key == "firstFrame" else "last"] = float(value)
                elif key == "loopTime":
                    current["loop"] = value == "1"
                elif key == "takeName":
                    current["take"] = value
                else:
                    current["name"] = value
    return [c for c in out if "name" in c and "first" in c and "last" in c and c["last"] > c["first"]]
