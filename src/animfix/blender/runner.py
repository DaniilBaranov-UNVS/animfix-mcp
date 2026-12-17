"""Run fbx_tool.py in a headless Blender process and return its JSON result."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .. import config

SCRIPT = Path(__file__).with_name("fbx_tool.py")


class BlenderError(RuntimeError):
    pass


def _cache_key(command: str, request: dict) -> str | None:
    source = request.get("input")
    if command == "convert" or not source or not os.path.exists(source):
        return None
    stat = os.stat(source)
    blob = json.dumps([command, os.path.abspath(source), stat.st_mtime_ns, stat.st_size, request], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()


def run(command: str, timeout: float = 300.0, **request) -> dict:
    exe = config.blender_exe()
    if exe is None:
        raise BlenderError("Blender not found; set ANIMFIX_BLENDER to blender.exe")
    if "input" in request:
        request["input"] = os.path.abspath(request["input"])
        if not os.path.exists(request["input"]):
            raise BlenderError(f"File not found: {request['input']}")
    key = _cache_key(command, request)
    cache_dir = config.work_dir() / "cache"
    cached = cache_dir / f"{key}.json" if key else None
    if cached and cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="animfix_") as tmp:
        request_path = Path(tmp) / "request.json"
        result_path = Path(tmp) / "result.json"
        request_path.write_text(
            json.dumps({**request, "command": command, "result": str(result_path)}), encoding="utf-8"
        )
        proc = subprocess.run(
            [str(exe), "-b", "--factory-startup", "-noaudio", "--python", str(SCRIPT), "--", str(request_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        if not result_path.exists():
            tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-30:])
            raise BlenderError(f"Blender produced no result (exit {proc.returncode}):\n{tail}")
        result = json.loads(result_path.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise BlenderError(result.get("error", "unknown error") + "\n" + result.get("traceback", "")[-2000:])
    data = result["data"]
    if cached:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data), encoding="utf-8")
    return data
