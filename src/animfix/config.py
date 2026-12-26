"""Paths to the tools animfix drives. Override with environment variables."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

_CASCADEUR_GUESSES = [
    r"D:\Cascadeur",
    r"C:\Program Files\Cascadeur",
    r"C:\Program Files (x86)\Cascadeur",
]
_BLENDER_GUESSES = [r"D:\Blender5.1.2\blender.exe"]
_BLENDER_ROOT = Path(r"C:\Program Files\Blender Foundation")


def cascadeur_home() -> Path | None:
    env = os.environ.get("ANIMFIX_CASCADEUR_HOME")
    for candidate in ([env] if env else []) + _CASCADEUR_GUESSES:
        if candidate and (Path(candidate) / "cascadeur.exe").exists():
            return Path(candidate)
    return None


def cascadeur_scripts() -> Path | None:
    home = cascadeur_home()
    path = home / "resources" / "scripts" / "python" if home else None
    return path if path and path.is_dir() else None


def cascadeur_stubs() -> Path | None:
    home = cascadeur_home()
    path = home / "resources" / "scripts" / "stubs" if home else None
    return path if path and path.is_dir() else None


def _installed_blenders() -> list[str]:
    """blender.exe of every version in the default install folder, newest first."""

    def version(exe: Path) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", exe.parent.name)]

    return [str(exe) for exe in sorted(_BLENDER_ROOT.glob("Blender */blender.exe"), key=version, reverse=True)]


def blender_exe() -> Path | None:
    env = os.environ.get("ANIMFIX_BLENDER")
    candidates = ([env] if env else []) + _BLENDER_GUESSES + _installed_blenders()
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)
    found = shutil.which("blender")
    return Path(found) if found else None


def work_dir() -> Path:
    """Folder for exported/intermediate files (FBX, renders, reports)."""
    base = os.environ.get("ANIMFIX_WORK_DIR") or str(Path.home() / "animfix-work")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path
