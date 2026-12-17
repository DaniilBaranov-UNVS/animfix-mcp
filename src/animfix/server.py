"""animfix MCP server: Cascadeur (+ Blender) tools for fixing game animations."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP, Image

from . import config
from .cascadeur import api_docs
from .cascadeur.actions import KNOWN_ACTIONS
from .cascadeur.client import CascadeurClient, CascadeurError, log_tail

GUIDE = (Path(__file__).with_name("GUIDE.md")).read_text(encoding="utf-8")

mcp = FastMCP("animfix", instructions=GUIDE)
_client = CascadeurClient()


def _call(function: str, **params):
    try:
        return _client.call(function, **params)
    except CascadeurError as error:
        raise RuntimeError(str(error)) from None


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_status() -> dict:
    """Check that Cascadeur and its script server are up; returns scene name, frames, fps."""
    health = _client.health()
    if health is None:
        return {
            "connected": False,
            "cascadeur_home": str(config.cascadeur_home()),
            "hint": "Run cascadeur_launch, or start Cascadeur and use Commands > MCP > Start script server.",
        }
    return {"connected": True, "server": health, **_call("status")}


@mcp.tool()
def cascadeur_launch(scene_path: str | None = None, wait_seconds: int = 90) -> dict:
    """Start Cascadeur (optionally opening a .casc/.fbx) and wait for the script server.

    Needs the autostart hook (`animfix-mcp install-autostart`) so the server starts by itself.
    """
    if _client.health() is not None:
        return {"already_running": True, **_call("status")}
    home = config.cascadeur_home()
    if home is None:
        raise RuntimeError("Cascadeur not found; set ANIMFIX_CASCADEUR_HOME")
    args = [str(home / "cascadeur.exe")] + ([scene_path] if scene_path else [])
    subprocess.Popen(args, cwd=str(home), creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        time.sleep(2)
        if _client.health() is not None:
            return {"started": True, **_call("status")}
    return {
        "started": True,
        "connected": False,
        "hint": "Cascadeur is starting but the script server did not answer. "
        "Log in if asked, then run Commands > MCP > Start script server.",
    }


# ---------------------------------------------------------------------------
# Generic access: run code, look up the API
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_python(code: str) -> dict:
    """Run Python inside Cascadeur on its main thread.

    In scope: `csc`, `json`, `math`, `re`, `os` and helpers `_ctx()` -> (app, view_scene, domain_scene),
    `_resolve(ds, name)`, `_transform_ref(ds, obj, 'global_position')`, `_read(dv, ref, frame)`,
    `_vec`, `_quat`, `_modify(ds, label, fn(model, updater))`, `_fps(view)`, `_frames(ds)`.
    Assign `result = ...` to return data. Edits must go through `_modify` so they are undoable.
    Each call must finish in under 30 s. Look up APIs first with cascadeur_api_search.
    """
    try:
        return _client.python(code)
    except CascadeurError as error:
        raise RuntimeError(str(error)) from None


@mcp.tool()
def cascadeur_api_search(query: str, scope: str = "all", max_hits: int = 25) -> dict:
    """Search Cascadeur's Python API stubs (scope='api') and bundled example commands
    (scope='examples') with a regex. Use before writing cascadeur_python code."""
    return api_docs.search(query, scope=scope, max_hits=max_hits)


@mcp.tool()
def cascadeur_api_class(name: str) -> dict:
    """Return the full stub (methods + docstrings) of a Cascadeur API class, e.g. 'Editor', 'FbxLoader'."""
    return api_docs.read_class(name)


@mcp.tool()
def cascadeur_log(lines: int = 60, contains: str | None = None) -> list[str]:
    """Tail Cascadeur's event log file. Many native failures are only reported there."""
    return log_tail(lines, contains)


# ---------------------------------------------------------------------------
# Scene inspection
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_scene_info() -> dict:
    """Scene name, frame count, fps, playback range, object counts by type, joint names."""
    return _call("scene_info")


@mcp.tool()
def cascadeur_find_objects(pattern: str | None = None, types: list[str] | None = None, limit: int = 200) -> list:
    """Find scene objects by name regex and/or type (e.g. 'Joint', 'Point', 'Box')."""
    return _call("find_objects", pattern=pattern, types=types, limit=limit)


@mcp.tool()
def cascadeur_sample(
    objects: list[str],
    start: int | None = None,
    end: int | None = None,
    step: int = 1,
    rotations: bool = False,
) -> dict:
    """Global positions (cm, Y-up) and optionally rotations (wxyz) of objects per frame."""
    return _call("sample", objects=objects, start=start, end=end, step=step, rotations=rotations)


@mcp.tool()
def cascadeur_tracks(pattern: str | None = None, limit: int = 200) -> list:
    """List animation tracks with their key frames."""
    return _call("tracks", pattern=pattern, limit=limit)


@mcp.tool()
def cascadeur_render(frame: int | None = None, width: int = 960, height: int = 540) -> Image:
    """Render the viewport (optionally at a frame) and return the picture.

    Cascadeur's window must not be minimized.
    """
    path = str(config.work_dir() / "renders" / f"frame_{frame if frame is not None else 'current'}.png")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _call("render_image", path=path, width=width, height=height, frame=frame)
    if not _client.wait_for_file(path):
        raise RuntimeError("Render did not finish; is Cascadeur's window minimized?")
    return Image(path=path)


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_set_frame(frame: int) -> dict:
    """Move the playhead."""
    return _call("set_frame", frame=frame)


@mcp.tool()
def cascadeur_keys(tracks: list[str], frames: list[int], mode: str = "insert") -> dict:
    """Insert or delete keys on tracks (track names/ids or object names). mode: insert|delete."""
    return _call("keys_set", tracks_or_objects=tracks, frames=frames, mode=mode)


@mcp.tool()
def cascadeur_actions() -> dict:
    """List known Cascadeur action ids for cascadeur_action."""
    return KNOWN_ACTIONS


@mcp.tool()
def cascadeur_action(action: str) -> dict:
    """Call a Cascadeur menu action by id (see cascadeur_actions), e.g. 'View.FixFoot'.

    Actions work on the current selection and selected frames, like the menu item, and report
    nothing back: measure or render before and after.
    """
    return _call("call_action", action=action)


@mcp.tool()
def cascadeur_undo() -> dict:
    """Undo the last change in Cascadeur."""
    return _call("call_action", action="Scene.Undo")


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_fbx_import(path: str, mode: str = "scene") -> dict:
    """Import FBX. mode: scene | model | animation | animation_to_selected_objects | animation_to_selected_frames.

    Loader errors are only logged: check cascadeur_log and cascadeur_scene_info afterwards.
    """
    return _call("fbx_import", path=path, mode=mode)


@mcp.tool()
def cascadeur_fbx_export(path: str, mode: str = "all", up_axis: str = "Y", binary: bool = True) -> dict:
    """Export FBX. mode: all | model | joints | joints_selected | joints_selected_frames |
    scene_selected | scene_selected_frames. Needs an Indie/Pro license."""
    result = _call("fbx_export", path=path, mode=mode, up_axis=up_axis, binary=binary)
    result["exists"] = _client.wait_for_file(path, timeout=15)
    return result


@mcp.tool()
def cascadeur_save(path: str | None = None) -> dict:
    """Save the current scene (.casc). Without path, saves in place."""
    return _call("save_scene", path=path)


def main() -> None:
    mcp.run()
