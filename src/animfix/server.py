"""animfix MCP server: Cascadeur (+ Blender) tools for fixing game animations."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP, Image

from . import config, pipeline
from .blender.runner import BlenderError
from .cascadeur import api_docs
from .cascadeur.actions import KNOWN_ACTIONS
from .cascadeur.client import CascadeurClient, CascadeurError, log_tail
from .engines import unreal

GUIDE = (Path(__file__).with_name("GUIDE.md")).read_text(encoding="utf-8")

mcp = FastMCP("animfix", instructions=GUIDE)
_client = CascadeurClient(timeout=90)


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
    if health is None and subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower().count(
        "cascadeur.exe"
    ):
        return {"connected": False, "busy": True, "hint": "Cascadeur is running but busy; try again in a few seconds."}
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
    # A crashed Cascadeur can linger and keep the port: start the new one on the next free port.
    import socket
    from urllib.parse import urlparse

    port = urlparse(_client.url).port or 8765
    for candidate in range(port, port + 10):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                continue  # taken, possibly by a dead Cascadeur
            port = candidate
            break
    _client.url = f"http://127.0.0.1:{port}"
    args = [str(home / "cascadeur.exe")] + ([scene_path] if scene_path else [])
    subprocess.Popen(
        args,
        cwd=str(home),
        env={**os.environ, "ANIMFIX_CASCADEUR_PORT": str(port)},
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
    )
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
def cascadeur_render(
    frame: int | None = None,
    view: str = "three_quarter",
    focus: list[str] | None = None,
    width: int = 960,
    height: int = 720,
) -> Image:
    """Render the character at a frame and return the picture.

    The camera is aimed at the skeleton first. view: front | back | left | right |
    three_quarter | top (relative to the character's facing). focus: joint names or regexes to
    zoom on (e.g. ['_l$'] for the left side, ['calf_l', 'foot_l', 'toe_l']). Clears the selection.
    Takes 5-30 s; Cascadeur's window must not be minimized.
    """
    framing = _call("frame_camera", frame=frame, focus=focus, view=view, aspect=width / height)
    time.sleep(1.0)  # let the viewport draw the new frame and camera before capturing
    name = f"frame_{framing['frame']}_{view}{'_focus' if focus else ''}.png"
    path = str(config.work_dir() / "renders" / name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _call("render_image", path=path, width=width, height=height)
    if not _client.wait_for_file(path, timeout=60):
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
def cascadeur_controllers(pattern: str | None = None) -> dict:
    """Rig Point controllers grouped by timeline track (Pelvis, Foot_L, Hand_R ...) with each
    track's key frames. These are what you move; joints are solved from them."""
    return _call("controllers", pattern=pattern)


@mcp.tool()
def cascadeur_select(
    objects: list[str] | None = None,
    tracks: list[str] | None = None,
    start: int | None = None,
    end: int | None = None,
) -> dict:
    """Select objects and a timeline interval (frames start..end on the tracks) so that
    cascadeur_action works on them. Without tracks, the objects' tracks are used."""
    return _call("select", objects=objects, tracks=tracks, start=start, end=end)


@mcp.tool()
def cascadeur_move(
    targets: list[str],
    frames: list[int] | None = None,
    offset: list[float] | None = None,
    falloff: int = 0,
    per_frame: dict[str, list[float]] | None = None,
    position: list[float] | None = None,
) -> dict:
    """Move rig controllers and key them. One undo step.

    targets: track names (all points of the body part, e.g. 'Foot_L'), Point names, or joint
    names (their MainPoint). Vectors are Cascadeur world cm, Y-up ([0, 10, 0] = 10 cm up).
    Give one of: offset (+ frames, eased to 0 over `falloff` frames on both sides),
    per_frame {frame: vector}, or position (absolute, one controller, + frames).
    Read cascadeur_handbook('editing') first; measure with clip_check before and after.
    """
    return _call(
        "move_points",
        targets=targets,
        frames=frames,
        offset=offset,
        falloff=falloff,
        per_frame=per_frame,
        position=position,
    )


@mcp.tool()
def cascadeur_rotate(
    targets: list[str],
    pivot: str,
    frames: list[int] | None = None,
    axis: str | list[float] = "bend",
    angle_deg: float | None = None,
    falloff: int = 0,
    per_frame: dict[str, float] | None = None,
    above_floor: float | None = None,
    hold: list[str] | None = None,
) -> dict:
    """Rotate rig controllers around a joint (e.g. a foot around the knee) and key them.
    Distances to the pivot stay the same, so bones keep their length. One undo step.

    axis: 'bend' (the joint's own folding plane, from its parent joint, the joint and the
    targets), x|y|z|up, side|forward (from the hips), or a vector. Give angle_deg + frames
    (eased over falloff), per_frame {frame: degrees}, or above_floor (floor height, Y cm): each
    frame then gets the smallest rotation that lifts the targets above the floor, chosen so the
    limb moves least between frames. hold: points keyed unchanged (e.g. the knee point).
    Check pivot_moved_cm and largest_turn_between_frames in the result, then clip_check.
    """
    return _call(
        "rotate_points",
        targets=targets,
        pivot=pivot,
        axis=axis,
        frames=frames,
        angle_deg=angle_deg,
        falloff=falloff,
        per_frame=per_frame,
        above_floor=above_floor,
        hold=hold,
    )


@mcp.tool()
def cascadeur_interpolation(
    tracks: list[str] | None = None,
    start: int | None = None,
    end: int | None = None,
    interpolation: str | None = None,
    ik_fk: str | None = None,
) -> dict:
    """Set interpolation (step|linear|bezier|low_amplitude_bezier|clamped|fixed) and/or IK/FK
    mode (ik|fk|gr) on the key sections of tracks between start and end. Sections that did not
    take the change are listed in `unchanged`."""
    return _call("set_interpolation", tracks=tracks, start=start, end=end, interpolation=interpolation, ik_fk=ik_fk)


HANDBOOK = (Path(__file__).with_name("HANDBOOK.md")).read_text(encoding="utf-8")


@mcp.tool()
def cascadeur_handbook(topic: str | None = None) -> str:
    """How Cascadeur works and how to edit animation with these tools. Topics: rig, keys,
    editing, selection, tools, workflows, api. Without a topic: the list of topics."""
    sections = {}
    for chunk in HANDBOOK.split("\n## ")[0:]:
        name, _, body = chunk.lstrip("# ").partition("\n")
        sections[name.strip()] = body.strip()
    if not topic:
        return "Topics: " + ", ".join(f"{k} ({v.splitlines()[0]})" for k, v in sections.items())
    if topic not in sections:
        raise ValueError(f"Unknown topic {topic!r}; one of {', '.join(sections)}")
    return sections[topic]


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
def cascadeur_undo(steps: int = 1) -> dict:
    """Undo the last `steps` edits in Cascadeur.

    Cascadeur also records frame changes and selections as undo steps; those are skipped, so one
    step here is one real edit. Returns the names of the undone commands. After a timeline edit
    that changed the clip length use cascadeur_timeline(op='restore') instead.
    """
    import re

    trivial = ("change frame", "select", "set current frame", "key boundaries", "repair last frame", "trajectory")
    undone: list[str] = []
    real = repaired = pending_repairs = 0
    for _ in range(max(1, steps) * 8):
        if real >= max(1, steps):
            break
        before = len(log_tail(400, contains="'Undo' of command"))
        _call("call_action", action="Scene.Undo")
        time.sleep(0.4)
        rows = log_tail(400, contains="'Undo' of command")
        if len(rows) <= before and (not rows or (undone and rows[-1].endswith(f"'{undone[-1]}'"))):
            break  # nothing left to undo
        match = re.search(r"'Undo' of command '(.*)'", rows[-1]) if rows else None
        name = match.group(1) if match else "?"
        undone.append(name)
        if name.startswith("animfix:"):
            # Cascadeur's undo leaves the last frame of the clip as it was after the edit.
            repaired += _call("undo_repair", label=name).get("repaired", 0)
        if "repair last frame" in name:
            pending_repairs += 1
        elif not any(word in name.lower() for word in trivial):
            real += 1
            pending_repairs = 0
    for _ in range(pending_repairs):  # a repair was undone with no edit before it: put it back
        _call("call_action", action="Scene.Redo")
    return {"undone": undone, "edits_undone": real, "last_frame_controllers_repaired": repaired}


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_fbx_import(path: str, mode: str = "scene", new_scene: bool = False) -> dict:
    """Import FBX. mode: scene | model | animation | animation_to_selected_objects | animation_to_selected_frames.
    new_scene=True imports into a fresh scene tab instead of merging into the open scene.

    Loader errors are only logged: check cascadeur_log and cascadeur_scene_info afterwards.
    """
    return _call("fbx_import", path=path, mode=mode, new_scene=new_scene)


@mcp.tool()
def cascadeur_fbx_export(path: str, mode: str = "all", up_axis: str = "Y", binary: bool = True) -> dict:
    """Export FBX. mode: all | model | joints | joints_selected | joints_selected_frames |
    scene_selected | scene_selected_frames. Needs an Indie/Pro license."""
    result = _call("fbx_export", path=path, mode=mode, up_axis=up_axis, binary=binary)
    result["exists"] = _client.wait_for_file(path, timeout=15)
    return result


@mcp.tool()
def cascadeur_open(path: str) -> dict:
    """Open a .casc scene in a new Cascadeur tab (it becomes the current scene)."""
    return _call("open_scene", path=path)


@mcp.tool()
def cascadeur_save(path: str | None = None) -> dict:
    """Save the current scene (.casc). Without path, saves in place."""
    return _call("save_scene", path=path)


# ---------------------------------------------------------------------------
# Clip check and export guard
# ---------------------------------------------------------------------------


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (CascadeurError, BlenderError) as error:
        raise RuntimeError(str(error)) from None


@mcp.tool()
def clip_check(
    source: str = "cascadeur",
    feet: list[str] | None = None,
    loop: bool | None = None,
    target_speed_cm_s: float | None = None,
    start: int | None = None,
    end: int | None = None,
    contact_height_cm: float = 3.0,
    slide_tolerance_cm: float = 2.0,
    floor_z_cm: float = 0.0,
) -> dict:
    """Health check of an animation clip. source: 'cascadeur' (open scene) or a path to FBX/GLB.

    Reports root motion mode (in place / root motion / body travels without root), foot sliding
    (against the treadmill speed for in-place clips, in the world otherwise), floor penetration,
    loop seam, sudden jumps (pops), hard foot impacts, jitter, rotation flips and bones that change
    length. For in-place clips it gives the movement speed at which feet stay planted; pass
    target_speed_cm_s (the game's speed) to get the play rate that removes sliding.
    Foot joints are detected by name; pass feet=[...] for creatures. Run it before and after
    every fix and compare.
    """
    return _guard(
        pipeline.clip_check,
        source,
        _client,
        feet=feet,
        loop=loop,
        target_speed_cm_s=target_speed_cm_s,
        start=start,
        end=end,
        contact_height_cm=contact_height_cm,
        slide_tolerance_cm=slide_tolerance_cm,
        floor_z_cm=floor_z_cm,
    )


@mcp.tool()
def fbx_inspect(path: str, list_bones: bool = False) -> dict:
    """What an FBX contains: units, axes and fps from the file header, frame range, bone count,
    roots, leaf/end bones, non-deform bones, top node transforms (scale 0.01 etc.)."""
    return _guard(pipeline.fbx_inspect, path, list_bones)


@mcp.tool()
def fbx_compare(reference: str, candidate: str, motion: bool = True) -> dict:
    """Export guard: compare a candidate FBX with the reference (the engine's original export or
    the last good one). Finds unit/axis/fps changes, x100 scale, missing/extra/renamed bones,
    leaf bones, reparenting, rest pose changes, root node transform changes and, with motion=True,
    how far each bone's animation moved. verdict: match | differs | broken."""
    return _guard(pipeline.fbx_compare, reference, candidate, motion)


@mcp.tool()
def fbx_convert(
    source: str,
    output: str,
    preset: str = "ue",
    remove_bones: str | None = None,
    rename: dict[str, str] | None = None,
    only_deform: bool = False,
    verify_against: str | None = None,
) -> dict:
    """Clean an FBX in headless Blender and re-export it for the engine, then verify it.

    preset: ue | unity | generic. remove_bones: regex of leaf bones to delete (e.g. '_end$').
    rename: {old: new} bone names. The result is compared with verify_against (default: source),
    so a broken export is reported instead of reaching the engine.
    """
    return _guard(pipeline.fbx_convert, source, output, preset, remove_bones, rename, only_deform, verify_against)


# ---------------------------------------------------------------------------
# Project audit and engine bridge
# ---------------------------------------------------------------------------


def _guard_engine(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (CascadeurError, BlenderError, unreal.UnrealError, ValueError) as error:
        raise RuntimeError(str(error)) from None


@mcp.tool()
def clips_audit(folder: str, pattern: str | None = None, limit: int = 60) -> dict:
    """Check every animation file (FBX/GLB) in a folder and rank the worst clips.

    For Unity projects the clip ranges from each model's .meta are used, so every named clip
    inside a multi-clip FBX is checked on its own (with Unity's loop flag). pattern: regex on the
    path. Returns counts per kind of problem and the 25 worst clips; the full table is saved to
    full_report. For Unreal, export the clips first with unreal_export and audit that folder.
    """
    return _guard_engine(pipeline.clips_audit, folder, pattern, limit)


@mcp.tool()
def asset_replace(original: str, fixed: str, force: bool = False) -> dict:
    """Put a fixed FBX in place of a project file (Unity reimports it by itself and keeps the
    .meta with clip ranges). The fixed file is compared with the original first: a broken
    skeleton, scale or units blocks the swap unless force=True. The original is saved to backup."""
    return _guard_engine(pipeline.asset_replace, original, fixed, force)


@mcp.tool()
def unreal_animations(project: str, path: str = "/Game", pattern: str | None = None, limit: int = 100) -> dict:
    """List AnimSequence assets of an Unreal project (folder or .uproject) with skeleton, length
    and root motion flag. Runs the editor headless (20-60 s); the editor may stay open."""
    return _guard_engine(unreal.list_animations, project, path, pattern, limit)


@mcp.tool()
def unreal_export(project: str, assets: list[str]) -> dict:
    """Export AnimSequences (asset paths like /Game/Anims/Run) to FBX (skeleton + animation, no
    mesh) in the work folder. Then clip_check / clips_audit the files or open them in Cascadeur."""
    return _guard_engine(unreal.export_animations, project, assets)


@mcp.tool()
def unreal_import(
    project: str,
    file: str,
    skeleton: str,
    destination_path: str,
    destination_name: str,
    overwrite: bool = False,
) -> dict:
    """Import an FBX animation into an Unreal project on an existing skeleton (the skeleton path
    comes from unreal_animations / unreal_export). By default it creates a new asset; pass
    overwrite=True to replace an existing AnimSequence. The project must be closed in the editor.
    Run fbx_compare against the original export first."""
    return _guard_engine(
        unreal.import_animation, project, file, skeleton, destination_path, destination_name, overwrite
    )


# ---------------------------------------------------------------------------
# Locomotion
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_travel(
    direction: str = "add",
    cm_per_frame: list[float] | None = None,
    speed_cm_s: float | None = None,
) -> dict:
    """Convert between an in-place clip and a travelling one by sliding the whole character
    linearly in time. direction: add (in place -> travelling) | remove (travelling -> in place).

    Without cm_per_frame the vector is measured: for add, from the feet (the treadmill speed, or
    speed_cm_s if the game speed is fixed); for remove, from the net travel of the clip.
    cm_per_frame is [x, y] on the ground in clip_check axes. One undo step.
    """
    return _guard_engine(pipeline.travel, _client, direction, cm_per_frame, speed_cm_s)


@mcp.tool()
def feet_fix_in_place(speed_cm_s: float | None = None, keep_keys: bool = False) -> dict:
    """Remove foot sliding from an in-place walk/run cycle open in Cascadeur.

    Cascadeur's Fulcrum Motion Cleaning pins feet in the world and makes in-place cycles worse,
    so this makes the clip travel at its treadmill speed (or speed_cm_s, the speed the game
    moves the character), runs the cleaning and puts the clip back in place. Returns foot slide
    before and after. Three undo steps. Check the loop seam afterwards.
    """
    return _guard_engine(pipeline.feet_fix_in_place, _client, speed_cm_s, keep_keys)


@mcp.tool()
def cascadeur_loop_close(
    blend: int = 4,
    travel_cm_per_frame: list[float] | None = None,
    start: int | None = None,
    end: int | None = None,
) -> dict:
    """Close a loop seam: the last frame is made to repeat the first one, the difference is
    eased in over the last `blend` frames. For a travelling cycle pass travel_cm_per_frame
    (from clip_check feet.travel_cm_per_frame). One undo step."""
    return _call("loop_close", blend=blend, travel_cm_per_frame=travel_cm_per_frame, start=start, end=end)


@mcp.tool()
def locomotion_set(sources: list[str]) -> dict:
    """Compare locomotion cycles (FBX files or folders; Unity clip ranges are respected): speed,
    cycle length, which foot lands first and at what phase, sliding, loop seam. Notes say when
    clips of one blend space are out of phase."""
    return _guard_engine(pipeline.locomotion_set, sources)


# ---------------------------------------------------------------------------
# Timeline, poses, previews, batching
# ---------------------------------------------------------------------------


@mcp.tool()
def cascadeur_timeline(
    op: str,
    frame: int | None = None,
    count: int | None = None,
    start: int | None = None,
    end: int | None = None,
    new_length: int | None = None,
    shift: int | None = None,
) -> dict:
    """Edit the timeline of the open clip. Keys keep their poses and settings; in-betweens are
    re-interpolated by Cascadeur. Works on all tracks at once.

    op: insert (frame, count: add frames before `frame`) | delete (start, end) |
    retime (start, end, new_length: stretch or squeeze the range to new_length frames) |
    shift_cycle (shift: frame `shift` becomes frame 0 of an in-place loop) |
    restore (bring back the timeline as it was before the last of these edits).
    Undo these with op='restore', not cascadeur_undo. Each takes 10-20 s.
    """
    calls = {
        "insert": ("timeline_insert", {"frame": frame, "count": count or 1}),
        "delete": ("timeline_delete", {"start": start, "end": end}),
        "retime": ("timeline_retime", {"start": start, "end": end, "new_length": new_length}),
        "shift_cycle": ("cycle_shift", {"shift": shift}),
        "restore": ("timeline_restore", {}),
    }
    if op not in calls:
        raise RuntimeError(f"op must be one of {', '.join(calls)}")
    function, params = calls[op]
    missing = [name for name, value in params.items() if value is None]
    if missing:
        raise RuntimeError(f"{op} needs: {', '.join(missing)}")
    return _call(function, **params)


@mcp.tool()
def cascadeur_pose(
    op: str,
    frame: int | None = None,
    to_frames: list[int] | None = None,
    end: int | None = None,
    tracks: list[str] | None = None,
) -> dict:
    """Copy or mirror poses. op: copy (pose of `frame` -> each of to_frames, keyed there) |
    mirror (swap left and right on `frame`, or on the interval frame..end). tracks limits it to
    some tracks (names from cascadeur_controllers); default is the whole character."""
    if frame is None:
        raise RuntimeError("frame is required")
    if op == "copy":
        if not to_frames:
            raise RuntimeError("copy needs to_frames")
        return _call("copy_pose", source_frame=frame, target_frames=to_frames, tracks=tracks)
    if op == "mirror":
        return _call("mirror", start=frame, end=end, tracks=tracks)
    raise RuntimeError("op must be copy or mirror")


@mcp.tool()
def cascadeur_preview(
    label: str,
    start: int | None = None,
    end: int | None = None,
    max_frames: int = 12,
    view: str = "three_quarter",
    focus: list[str] | None = None,
    follow: bool = False,
    compare_with: str | None = None,
) -> dict:
    """Render the open clip to a contact sheet (and an mp4) under ~/animfix-work/previews/<label>.

    About 5 s per frame; frames are spread evenly over start..end. The rig controllers are
    hidden. follow=True re-aims the camera on every frame (travelling clips). Typical use: make
    a preview named 'before', edit, make 'after' with compare_with='before' to also get a
    side-by-side video and a two-row sheet. Returns file paths, not pictures: show them to the
    user or look at the sheet only when numbers are not enough.
    """

    def work():
        out = pipeline.preview_render(
            _client, label, start=start, end=end, step=1, view=view, focus=focus, follow=follow, max_frames=max_frames
        )
        if compare_with:
            out["compare"] = pipeline.preview_compare(compare_with, label)
        return out

    return _guard_engine(work)


@mcp.tool()
def cascadeur_rig(template: str | None = None) -> dict:
    """Build a Cascadeur rig on an imported FBX skeleton (an import has joints only, and the
    editing tools work through rig controllers). Uses a Quick Rigging template: guessed from the
    bone names (Mixamo, UE4, UE5), or pass one of the names it lists (Metahuman, Quadruped,
    Daz3d_..., CC3_char, ...). Takes about 30 s. Save the scene afterwards before exporting.
    """
    return _guard_engine(pipeline.auto_rig, _client, template)


@mcp.tool()
def cascadeur_polish(
    op: str,
    targets: list[str],
    start: int | None = None,
    end: int | None = None,
    amount: float = 1.0,
    delay: float = 1.0,
    relative_to: str | None = "auto",
    loop: bool = False,
    every_frame: bool = False,
) -> dict:
    """Polish the motion of some body parts on a rigged character, one undo step.

    op: smooth (amount = passes, 1-3: removes shake, softens a pop) | amplify (amount = scale
    of the arcs around their average, 1.1-1.4 reads as more energy, below 1 calms it down) |
    overlap (delay in frames, 1-3: the part follows the body late, i.e. follow-through on arms,
    head, tail, weapon). targets: track names ('Arm_L', 'Head'), Point or joint names.
    The motion is measured from the pelvis by default, so body travel is untouched; feet that
    must stay planted should not be targets. loop=True for cycles (wraps around the seam);
    otherwise the edit eases in and out at the ends of the range. Check with clip_check after.
    """
    return _call(
        "polish",
        op=op,
        targets=targets,
        start=start,
        end=end,
        amount=amount,
        delay=delay,
        relative_to=relative_to,
        loop=loop,
        every_frame=every_frame,
    )


@mcp.tool()
def cascadeur_batch(steps: list[dict]) -> list:
    """Run several Cascadeur operations in one round trip (every separate call waits 3-5 s for
    Cascadeur to become idle). steps: [{"call": name, "args": {...}}, ...] with the runtime
    names: set_frame, select, keys_set, move_points, rotate_points, set_interpolation,
    copy_pose, mirror, polish, travel, loop_close, call_action, sample, controllers, status.
    Stops at the first failing step and says which one."""
    return _call("batch", steps=steps)


# ---------------------------------------------------------------------------
# Unreal: one-call round trips and cinematics
# ---------------------------------------------------------------------------


@mcp.tool()
def unreal_fetch(project: str, asset: str, open_in_cascadeur: bool = True) -> dict:
    """Bring one Unreal AnimSequence to work on: export it to FBX, check it, and (by default)
    import it into Cascadeur as a new scene. Returns the reference FBX path, the skeleton path
    (needed for unreal_send) and the list of problems found."""

    def work():
        item = unreal.export_animations(project, [asset])["items"][0]
        if not item.get("exported"):
            raise ValueError(f"Export failed: {item}")
        report = pipeline.clip_check(item["file"], _client)
        out = {
            "reference_fbx": item["file"],
            "skeleton": item["skeleton"],
            "frames": report["timing"]["frames"],
            "mode": report["root"].get("mode"),
            "issues": [f"{i['severity']}: {i['message'][:140]}" for i in report["issues"]][:10],
        }
        if open_in_cascadeur:
            out["cascadeur"] = _client.call("fbx_import", path=item["file"], mode="scene", new_scene=True)
        return out

    return _guard_engine(work)


@mcp.tool()
def unreal_send(
    project: str,
    reference_fbx: str,
    skeleton: str,
    destination_path: str,
    destination_name: str,
    overwrite: bool = False,
    force: bool = False,
) -> dict:
    """Send the clip open in Cascadeur back to Unreal: export FBX, compare it with the reference
    export (a broken skeleton, scale or units stops here unless force=True), then import it on
    the skeleton. Use a new destination_name first; overwrite=True replaces an asset. The
    project must be closed in the editor."""

    def work():
        out_path = str(config.work_dir() / "exports" / f"{destination_name}.fbx")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        _client.call("fbx_export", path=out_path, mode="all", up_axis="Y", binary=True)
        if not _client.wait_for_file(out_path, timeout=30):
            raise ValueError("Cascadeur did not write the FBX")
        verdict = pipeline.fbx_compare(reference_fbx, out_path)
        summary = {
            "fbx": out_path,
            "verdict": verdict["verdict"],
            "issues": [f"{i['severity']}: {i['message'][:140]}" for i in verdict["issues"]][:10],
        }
        extra = any("extra bone" in i["message"] for i in verdict["issues"])
        if (verdict["verdict"] == "broken" or extra) and not force:
            summary["imported"] = False
            summary["note"] = (
                "Not imported: fix the issues (extra bones usually mean another character is in the "
                "scene) or pass force=True"
            )
            return summary
        summary.update(
            unreal.import_animation(project, out_path, skeleton, destination_path, destination_name, overwrite)
        )
        return summary

    return _guard_engine(work)


@mcp.tool()
def unreal_meshes(project: str, skeleton: str | None = None) -> dict:
    """Skeletal meshes of an Unreal project, optionally only those on a skeleton (name part)."""
    return _guard_engine(unreal.skeletal_meshes, project, skeleton)


@mcp.tool()
def unreal_sequence(
    project: str,
    destination_path: str,
    destination_name: str,
    actors: list[dict],
    camera: list[dict] | None = None,
    fps: int = 30,
    length: int | None = None,
    overwrite: bool = False,
) -> dict:
    """Create a Level Sequence for a cinematic shot (project closed in the editor).

    actors: [{"name", "mesh": skeletal mesh path, "animations": [AnimSequence paths, played back
    to back], "start": frame, "transform": [{"frame", "location": [x, y, z], "rotation": [roll,
    pitch, yaw]}]}]. camera: keys in the same form for one CineCamera with a camera cut over the
    whole shot. Units are Unreal's (cm, degrees). Open the sequence in the editor to check
    framing; this tool does not render it.
    """
    return _guard_engine(
        unreal.create_sequence,
        project,
        destination_path,
        destination_name,
        actors,
        camera,
        fps,
        length,
        None,
        overwrite,
    )


def main() -> None:
    mcp.run()
