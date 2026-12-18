"""Unreal bridge: run editor Python headless (commandlet) to list, export and import animations.

Works with the project closed. With the project open in the editor, listing and export are fine;
import while the editor is open is refused, because two processes would write the same assets.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .. import config

SCRIPT = Path(__file__).with_name("ue_script.py")


class UnrealError(RuntimeError):
    pass


def find_project(project: str) -> Path:
    path = Path(project)
    if path.is_dir():
        found = sorted(path.glob("*.uproject"))
        if not found:
            raise UnrealError(f"No .uproject in {project}")
        path = found[0]
    if not path.is_file():
        raise UnrealError(f"Project not found: {project}")
    return path


def engine_for(uproject: Path) -> Path:
    """UnrealEditor-Cmd.exe for the project's engine version (ANIMFIX_UNREAL overrides)."""
    override = os.environ.get("ANIMFIX_UNREAL")
    if override and Path(override).is_file():
        return Path(override)
    version = json.loads(uproject.read_text(encoding="utf-8-sig")).get("EngineAssociation", "")
    roots = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\EpicGames\Unreal Engine\{version}") as key:
            roots.append(Path(winreg.QueryValueEx(key, "InstalledDirectory")[0]))
    except OSError:
        pass
    for base in (r"C:\Program Files\Epic Games", r"D:\Epic Games", r"D:\Program Files\Epic Games"):
        roots.append(Path(base) / f"UE_{version}")
    for root in roots:
        exe = root / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe"
        if exe.is_file():
            return exe
    raise UnrealError(f"Unreal Engine {version or '?'} not found; set ANIMFIX_UNREAL to UnrealEditor-Cmd.exe")


def editor_has_open(uproject: Path) -> bool:
    try:
        out = subprocess.run(
            ["wmic", "process", "where", "name='UnrealEditor.exe'", "get", "CommandLine"],
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return uproject.name.lower() in out.lower()


def run(project: str, command: str, timeout: float = 900.0, **request) -> dict:
    uproject = find_project(project)
    exe = engine_for(uproject)
    with tempfile.TemporaryDirectory(prefix="animfix_ue_") as tmp:
        request_path = Path(tmp) / "request.json"
        result_path = Path(tmp) / "result.json"
        request_path.write_text(
            json.dumps({**request, "command": command, "result_path": str(result_path)}), encoding="utf-8"
        )
        env = {**os.environ, "ANIMFIX_UE_REQUEST": str(request_path)}
        args = [
            str(exe),
            str(uproject),
            "-run=pythonscript",
            f"-script={SCRIPT}",
            "-unattended",
            "-nosplash",
            "-nullrhi",
        ]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env, errors="replace")
        except subprocess.TimeoutExpired:
            raise UnrealError(f"Unreal did not finish in {timeout:.0f} s") from None
        if not result_path.exists():
            tail = "\n".join((proc.stdout or "").splitlines()[-15:])
            raise UnrealError(f"Unreal produced no result (exit {proc.returncode}). Log tail:\n{tail}")
        result = json.loads(result_path.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise UnrealError(result.get("error", "Unreal script failed") + "\n" + result.get("traceback", ""))
    result.pop("ok", None)
    return result


def list_animations(project: str, path: str = "/Game", pattern: str | None = None, limit: int = 200) -> dict:
    return run(project, "list", path=path, pattern=pattern, limit=limit)


def export_animations(project: str, assets: list[str]) -> dict:
    """Export AnimSequences (skeleton + animation, no mesh) to FBX files in the work folder."""
    uproject = find_project(project)
    out_dir = config.work_dir() / "unreal" / uproject.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for asset in assets:
        name = re.sub(r"[^A-Za-z0-9_]+", "_", asset.rsplit("/", 1)[-1])
        items.append({"asset": asset, "file": str(out_dir / f"{name}.fbx")})
    return run(project, "export", items=items)


def import_animation(
    project: str, file: str, skeleton: str, destination_path: str, destination_name: str, overwrite: bool = False
) -> dict:
    uproject = find_project(project)
    if not os.path.isfile(file):
        raise UnrealError(f"File not found: {file}")
    if editor_has_open(uproject):
        raise UnrealError("The project is open in Unreal Editor; close it (or import by hand) before importing")
    return run(
        project,
        "import",
        file=os.path.abspath(file),
        skeleton=skeleton,
        destination_path=destination_path,
        destination_name=destination_name,
        overwrite=overwrite,
    )


def skeletal_meshes(project: str, skeleton: str | None = None, path: str = "/Game") -> dict:
    return run(project, "meshes", skeleton=skeleton, path=path)


def create_sequence(
    project: str,
    destination_path: str,
    destination_name: str,
    actors: list[dict],
    camera: list[dict] | None = None,
    fps: int = 30,
    length: int | None = None,
    focal_length: float | None = None,
    overwrite: bool = False,
) -> dict:
    """Level Sequence with spawnable characters playing clips back to back and one keyed camera."""
    uproject = find_project(project)
    if editor_has_open(uproject):
        raise UnrealError("The project is open in Unreal Editor; close it before creating assets")
    return run(
        project,
        "sequence",
        destination_path=destination_path,
        destination_name=destination_name,
        actors=actors,
        camera=camera,
        fps=fps,
        length=length,
        focal_length=focal_length,
        overwrite=overwrite,
    )
