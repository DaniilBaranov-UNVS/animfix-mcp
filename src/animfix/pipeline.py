"""High-level operations behind the MCP tools: load a clip, check it, guard exports."""

from __future__ import annotations

import json
import os

from . import config
from .analysis import clip as clip_mod
from .analysis import compare, fbx_header
from .blender import runner
from .cascadeur.client import CascadeurClient

CHUNK_FRAMES = 60


def cascadeur_clip(client: CascadeurClient, start: int = 0, end: int | None = None) -> dict:
    """Sample every joint of the open Cascadeur scene in chunks (the script server allows 30 s a call)."""
    first = client.call("skeleton_sample", start=start, end=start + CHUNK_FRAMES - 1)
    total = first["total_frames"]
    last = total - 1 if end is None else min(total - 1, end)
    clip = {"fps": first["fps"], "frames": list(first["frames"]), "joints": first["joints"], "source": "cascadeur"}
    cursor = clip["frames"][-1] + 1 if clip["frames"] else last + 1
    while cursor <= last:
        part = client.call("skeleton_sample", start=cursor, end=min(last, cursor + CHUNK_FRAMES - 1))
        clip["frames"].extend(part["frames"])
        for name, joint in part["joints"].items():
            clip["joints"][name]["p"].extend(joint["p"])
            if "q" in joint:
                clip["joints"][name].setdefault("q", []).extend(joint["q"])
        cursor = part["frames"][-1] + 1
    if end is not None and len(clip["frames"]) > last - start + 1:
        keep = last - start + 1
        clip["frames"] = clip["frames"][:keep]
        for joint in clip["joints"].values():
            joint["p"] = joint["p"][:keep]
            if "q" in joint:
                joint["q"] = joint["q"][:keep]
    return clip_mod.from_y_up(clip)


def file_clip(path: str) -> dict:
    data = runner.run("sample", input=path)
    data["source"] = path
    return data


def load_clip(source: str, client: CascadeurClient, start: int = 0, end: int | None = None) -> dict:
    if source == "cascadeur":
        return cascadeur_clip(client, start, end)
    return file_clip(source)


def clip_check(source: str, client: CascadeurClient, **options) -> dict:
    start, end = options.pop("start", 0) or 0, options.pop("end", None)
    clip = load_clip(source, client, start, end)
    report = clip_mod.analyze(clip, **options)
    report["source"] = source
    if source != "cascadeur" and source.lower().endswith(".fbx"):
        report["file"] = fbx_header.read(source)
    return report


def _short_header(header: dict) -> dict:
    keys = ("format", "version", "creator", "unit", "UnitScaleFactor", "up", "front", "fps")
    return {k: header[k] for k in keys if k in header}


def fbx_inspect(path: str, list_bones: bool = False) -> dict:
    info = runner.run("inspect", input=path)
    header = _short_header(fbx_header.read(path)) if path.lower().endswith(".fbx") else {}
    joints = [j for j in info["joints"] if j["kind"] != "armature"]
    summary = {
        "file": header,
        "fps_in_blender": info["fps"],
        "frames": [info["frame_start"], info["frame_end"]],
        "frame_count": info["frame_count"],
        "meshes": info["mesh_count"],
        "bones": len(joints),
        "non_deform_bones": [j["name"] for j in joints if j.get("deform") is False][:40],
        "roots": info["roots"],
        "leaf_like": [n for n in info["leaves"] if compare.LEAF_RX.search(n)][:40],
        "actions": {"count": len(info["actions"]), "first": [a["name"] for a in info["actions"][:3]]},
        "top_nodes": [o for o in info["objects"] if o["parent"] is None and o["type"] in ("ARMATURE", "EMPTY")],
    }
    if list_bones:
        summary["bone_list"] = [{"name": j["name"], "parent": j["parent"]} for j in joints]
    return summary


def _expected(info: dict, ignore: set, rename: dict) -> dict:
    """Reference as it should look after intentional removals/renames."""
    out = dict(info)
    if "joints" in info and isinstance(info["joints"], list):
        rows = []
        for j in info["joints"]:
            if j["name"] in ignore:
                continue
            row = dict(j, name=rename.get(j["name"], j["name"]))
            row["parent"] = rename.get(j["parent"], j["parent"])
            rows.append(row)
        out["joints"] = rows
    else:
        out["joints"] = {
            rename.get(n, n): dict(j, parent=rename.get(j["parent"], j["parent"]))
            for n, j in info["joints"].items()
            if n not in ignore
        }
    return out


def fbx_compare(
    reference: str,
    candidate: str,
    motion: bool = True,
    ignore_bones: list[str] | None = None,
    rename: dict | None = None,
) -> dict:
    ignore, rename = set(ignore_bones or []), rename or {}
    ref_info = _expected(runner.run("inspect", input=reference), ignore, rename)
    cand_info = runner.run("inspect", input=candidate)
    result = {"reference": reference, "candidate": candidate}
    issues = []
    if reference.lower().endswith(".fbx") and candidate.lower().endswith(".fbx"):
        ref_h, cand_h = fbx_header.read(reference), fbx_header.read(candidate)
        result["file"] = {"reference": _short_header(ref_h), "candidate": _short_header(cand_h)}
        issues += compare.compare_headers(ref_h, cand_h)
    skeleton = compare.compare_skeletons(ref_info, cand_info)
    issues += skeleton.pop("issues")
    result["skeleton"] = skeleton
    if motion:
        moved = compare.compare_motion(
            _expected(runner.run("sample", input=reference), ignore, rename),
            runner.run("sample", input=candidate),
            skeleton["scale"],
        )
        issues += moved.pop("issues")
        result["motion"] = moved
    order = {"problem": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    result["verdict"] = "match" if not issues else ("broken" if issues[0]["severity"] == "problem" else "differs")
    result["issues"] = issues
    return result


def fbx_convert(
    source: str,
    output: str,
    preset: str = "ue",
    remove_bones: str | None = None,
    rename: dict | None = None,
    only_deform: bool = False,
    verify_against: str | None = None,
) -> dict:
    report = runner.run(
        "convert",
        input=source,
        output=os.path.abspath(output),
        preset=preset,
        remove_bones=remove_bones,
        rename=rename or {},
        only_deform=only_deform,
    )
    reference = verify_against or source
    report["verification"] = fbx_compare(
        reference, output, motion=True, ignore_bones=report["removed_bones"], rename=report["renamed"]
    )
    return report


# ---------------------------------------------------------------------------
# Project audit and engine bridge
# ---------------------------------------------------------------------------

ANIM_EXTENSIONS = (".fbx", ".glb", ".gltf")


def slice_clip(clip: dict, first: int, last: int) -> dict:
    """Frames first..last (indices into the take) of a sampled clip."""
    first, last = max(0, int(first)), min(len(clip["frames"]) - 1, int(last))
    joints = {}
    for name, joint in clip["joints"].items():
        part = dict(joint)
        for key in ("p", "q"):
            if joint.get(key):
                part[key] = joint[key][first : last + 1]
        joints[name] = part
    return {**clip, "frames": clip["frames"][first : last + 1], "joints": joints}


def _audit_one(path: str, options: dict) -> list[dict]:
    from .engines import unity

    try:
        clip = file_clip(path)
    except Exception as error:  # one broken file must not stop the audit
        return [{"file": path, "error": str(error).strip().splitlines()[-1][:200]}]
    if len(clip.get("frames", [])) < 3 or not clip.get("joints"):
        return [{"file": path, "skipped": "no animation"}]
    parts = unity.clips(path)
    if not parts:
        return [_audit_clip({"file": path}, clip, options)]
    rows = []
    for part in parts:
        opts = {**options, "loop": part.get("loop")} if options.get("loop") is None else dict(options)
        piece = slice_clip(clip, round(part["first"]), round(part["last"]))
        rows.append(
            _audit_clip({"file": path, "clip": part["name"], "range": [part["first"], part["last"]]}, piece, opts)
        )
    return rows


def _audit_clip(row: dict, clip: dict, options: dict) -> dict:
    frames = len(clip.get("frames", []))
    if frames < 3:
        return {**row, "skipped": "too short"}
    try:
        report = clip_mod.analyze(clip, **options)
    except Exception as error:
        return {**row, "error": str(error).strip().splitlines()[-1][:200]}
    problems = [i for i in report["issues"] if i["severity"] == "problem"]
    warnings = [i for i in report["issues"] if i["severity"] != "problem"]
    slides = [v.get("worst_slide_cm", 0.0) for v in report.get("feet", {}).get("joints", {}).values()]
    return {
        **row,
        "loop": report.get("loop", {}).get("looks_like_loop"),
        "frames": frames,
        "fps": report["timing"].get("fps"),
        "mode": report["root"].get("mode"),
        "problems": len(problems),
        "warnings": len(warnings),
        "worst_slide_cm": max(slides, default=0.0),
        "checks": sorted({i["check"] for i in problems}),
        "top": [i["message"][:140] for i in problems[:3]],
    }


def clips_audit(folder: str, pattern: str | None = None, limit: int = 60, workers: int = 4, **options) -> dict:
    """Run the clip check over every animation file in a folder and rank the worst ones."""
    import json
    import re
    from concurrent.futures import ThreadPoolExecutor

    from . import config

    if not os.path.isdir(folder):
        raise ValueError(f"Folder not found: {folder}")
    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    files = []
    for base, _dirs, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            if name.lower().endswith(ANIM_EXTENSIONS) and (rx is None or rx.search(full)):
                files.append(full)
    files.sort()
    total = len(files)
    files = files[: max(1, int(limit))]
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        rows = [row for group in pool.map(lambda f: _audit_one(f, dict(options)), files) for row in group]
    checked = [r for r in rows if "problems" in r]
    checked.sort(key=lambda r: (-r["problems"], -r["worst_slide_cm"], -r["warnings"]))
    for row in rows:
        row["file"] = os.path.relpath(row["file"], folder)
    summary = {}
    for row in checked:
        for check in row["checks"]:
            summary[check] = summary.get(check, 0) + 1
    out_dir = config.work_dir() / "audits"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / (re.sub(r"[^A-Za-z0-9]+", "_", os.path.abspath(folder)).strip("_")[-80:] + ".json")
    result = {
        "folder": folder,
        "files_found": total,
        "files_checked": len(files),
        "clips_checked": len(checked),
        "clean": sum(1 for r in checked if r["problems"] == 0),
        "problem_clips_by_check": dict(sorted(summary.items(), key=lambda kv: -kv[1])),
        "skipped": sum(1 for r in rows if "skipped" in r),
        "errors": [r for r in rows if "error" in r][:10],
        "worst": [r for r in checked if r["problems"]][:25],
    }
    report_path.write_text(json.dumps({**result, "all": rows}, indent=1), encoding="utf-8")
    result["full_report"] = str(report_path)
    return result


def asset_replace(original: str, fixed: str, force: bool = False) -> dict:
    """Put a fixed FBX in place of the project's file (Unity reimports it by itself).

    The fixed file is compared with the original first; a `broken` verdict blocks the swap unless
    force=True. The original is kept in the work folder so the swap can be reverted.
    """
    import shutil
    import time

    from . import config

    if not os.path.isfile(original) or not os.path.isfile(fixed):
        raise ValueError("Both original and fixed must be existing files")
    check = fbx_compare(original, fixed, motion=False)
    if check["verdict"] == "broken" and not force:
        return {"replaced": False, "reason": "The fixed file would break the asset", "verification": check}
    backup_dir = config.work_dir() / "backups" / time.strftime("%Y%m%d-%H%M%S")
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / os.path.basename(original)
    shutil.copy2(original, backup)
    shutil.copy2(fixed, original)
    return {"replaced": True, "asset": original, "backup": str(backup), "verification": check}


# ---------------------------------------------------------------------------
# Locomotion
# ---------------------------------------------------------------------------


def _feet_summary(report: dict) -> dict:
    feet = report.get("feet", {})
    return {
        "mode": report["root"].get("mode"),
        "slide_cm": {k: v.get("worst_slide_cm") for k, v in feet.get("joints", {}).items()},
        "treadmill_speed_cm_s": feet.get("treadmill_speed_cm_s"),
        "loop_seam_cm": report.get("loop", {}).get("seam_cm"),
        "problems": [i["message"][:140] for i in report["issues"] if i["severity"] == "problem"],
    }


def _travel_vector(report: dict, speed_cm_s: float | None) -> list[float]:
    vector = report.get("feet", {}).get("travel_cm_per_frame")
    if not vector or (abs(vector[0]) + abs(vector[1])) < 1e-3:
        raise ValueError("No treadmill motion found: the clip is not an in-place walk/run, or feet were not detected")
    if speed_cm_s:
        fps = report["timing"].get("fps") or 30.0
        length = (vector[0] ** 2 + vector[1] ** 2) ** 0.5
        scale = (float(speed_cm_s) / fps) / length
        vector = [vector[0] * scale, vector[1] * scale]
    return vector


def feet_fix_in_place(client: CascadeurClient, speed_cm_s: float | None = None, keep_keys: bool = False) -> dict:
    """Clean foot sliding of an in-place cycle with Cascadeur's Fulcrum Motion Cleaning.

    The tool pins feet in the world, so the clip is first made to travel at its treadmill speed
    (or at speed_cm_s, the game's speed), cleaned, and then put back in place.
    """
    import time

    before = clip_check("cascadeur", client)
    if before["root"].get("mode") != "in_place":
        raise ValueError(f"The clip is {before['root'].get('mode')}, not in place: run View.FixFoot directly")
    vector = _travel_vector(before, speed_cm_s)
    steps = [client.call("travel", cm_per_frame=vector, direction="add")]
    try:
        tracks = list(client.call("controllers")["tracks"])
        client.call("select", objects=[], tracks=tracks)
        client.call("call_action", action="View.FixFoot_KeepKeyFrames" if keep_keys else "View.FixFoot")
        time.sleep(3.0)
        steps.append("fix_foot")
    finally:
        steps.append(client.call("travel", cm_per_frame=vector, direction="remove"))
    after = clip_check("cascadeur", client, target_speed_cm_s=speed_cm_s)
    return {
        "travel_cm_per_frame": vector,
        "before": _feet_summary(before),
        "after": _feet_summary(after),
        "undo_steps": 3,
        "note": "Feet were re-timed near the ends: check loop_seam_cm and run cascadeur_loop_close if it grew.",
    }


def travel(client: CascadeurClient, direction: str, cm_per_frame: list[float] | None, speed_cm_s: float | None) -> dict:
    if cm_per_frame is None:
        report = clip_check("cascadeur", client)
        if direction == "add":
            cm_per_frame = _travel_vector(report, speed_cm_s)
        else:
            root = report["root"]
            carrier = root.get("root") if root.get("mode") == "root_motion" else root.get("pelvis")
            net = (carrier or {}).get("net_vector_cm")
            frames = report["timing"]["frames"]
            if not net or frames < 2:
                raise ValueError("Cannot measure the travel of this clip; pass cm_per_frame")
            cm_per_frame = [net[0] / (frames - 1), net[1] / (frames - 1)]
    result = client.call("travel", cm_per_frame=cm_per_frame, direction=direction)
    result["cm_per_frame"] = [round(v, 4) for v in cm_per_frame]
    return result


LEFT_RX = r"(^|[\s_.\-])l(eft)?([\s_.\-]|$)|left"


def locomotion_set(sources: list[str], client: CascadeurClient | None = None) -> dict:
    """Compare locomotion cycles: speed, cycle length, which foot lands first and when, loop seam.

    sources: FBX files or folders (Unity multi-clip files are split by their .meta ranges).
    Clips of one blend space should land the same foot at the same phase, or the blend stumbles.
    """
    import re

    from .engines import unity

    files = []
    for source in sources:
        if os.path.isdir(source):
            for base, _dirs, names in os.walk(source):
                files += [os.path.join(base, n) for n in sorted(names) if n.lower().endswith(ANIM_EXTENSIONS)]
        else:
            files.append(source)
    rows = []
    for path in files:
        clip = file_clip(path)
        parts = unity.clips(path) or [{"name": None, "first": 0, "last": len(clip["frames"]) - 1, "loop": None}]
        for part in parts:
            piece = slice_clip(clip, round(part["first"]), round(part["last"]))
            if len(piece["frames"]) < 6:
                continue
            report = clip_mod.analyze(piece, loop=part.get("loop"))
            feet = report.get("feet", {})
            joints = feet.get("joints", {})
            starts = {n: v.get("contact_starts", []) for n, v in joints.items() if v.get("contact_starts")}
            if not starts or feet.get("airborne"):
                continue
            count, first_frame = len(piece["frames"]), piece["frames"][0]
            lead = min(starts, key=lambda n: starts[n][0])
            left = next((n for n in starts if re.search(LEFT_RX, n, re.IGNORECASE)), None)
            root = report["root"]
            carrier = root.get("root") if root.get("mode") == "root_motion" else root.get("pelvis")
            speed = feet.get("treadmill_speed_cm_s") or (carrier or {}).get("avg_speed_cm_s")
            rows.append(
                {
                    "clip": os.path.basename(path) + (f" | {part['name']}" if part.get("name") else ""),
                    "mode": root.get("mode"),
                    "frames": count,
                    "speed_cm_s": speed,
                    "lead_foot": lead,
                    "left_contact_phase": round((starts[left][0] - first_frame) / (count - 1), 2) if left else None,
                    "slide_cm": max((v.get("worst_slide_cm", 0.0) for v in joints.values()), default=0.0),
                    "loop_seam_cm": report.get("loop", {}).get("seam_cm"),
                }
            )
    notes = []
    leads = {r["lead_foot"] for r in rows}
    phases = [r["left_contact_phase"] for r in rows if r["left_contact_phase"] is not None]
    if len(leads) > 1 and not phases:  # the phase of the left foot is the better signal when known
        notes.append(f"Clips start on different feet ({', '.join(sorted(leads))}): blends between them will stumble")
    if phases and max(phases) - min(phases) > 0.15:
        notes.append(
            f"Left foot lands at phase {min(phases):.2f}..{max(phases):.2f} of the cycle: "
            "shift the cycles so it lands at the same phase (or set sync markers in the engine)"
        )
    return {"clips": rows, "notes": notes}


# ---------------------------------------------------------------------------
# Rig
# ---------------------------------------------------------------------------


def _wait_idle(client: CascadeurClient, seconds: float = 90.0) -> None:
    import time

    deadline = time.monotonic() + seconds
    time.sleep(2.0)
    while time.monotonic() < deadline:
        if client.health() is not None:
            return
        time.sleep(3.0)
    raise ValueError("Cascadeur stopped answering (busy, a dialog, or it crashed): check its window")


def auto_rig(client: CascadeurClient, template: str | None = None) -> dict:
    """Build Cascadeur's rig on an imported skeleton from a Quick Rigging template, so the
    controller-based tools work on it. The template is guessed from bone names when omitted."""
    home = config.cascadeur_home()
    folder = str(home / "resources" / "autorig_templates") if home else ""
    info = client.call("rig_info", folder=folder)
    if info["has_rig"]:
        return {"has_rig": True, "note": "The scene already has a rig"}
    name = template or info["suggested_template"]
    if not name:
        raise ValueError(
            f"Could not tell the skeleton type from bone names; pass template, one of: {info['templates']}"
        )
    if name not in info["templates"]:
        raise ValueError(f"No template {name!r}; available: {info['templates']}")
    path = os.path.join(folder, name + ".qrigcasc")
    warnings: list[str] = []
    for step in ("on", "create", "off"):
        response = client.call("rig_step", step=step, template_path=path)
        warnings += (
            [m for m in (response.get("messages") or []) if "Warning" in m] if isinstance(response, dict) else []
        )
        _wait_idle(client)
    after = client.call("rig_info", folder=folder)
    if not after["has_rig"]:
        raise ValueError(f"Template {name} did not produce a rig: bone names probably do not match it")
    tracks = list(client.call("controllers").get("tracks", {}))
    return {"has_rig": True, "template": name, "tracks": tracks, "frames": client.call("status")["frames"]}


# ---------------------------------------------------------------------------
# Previews: frame sequences, contact sheets and before/after videos
# ---------------------------------------------------------------------------


def _ffmpeg() -> str | None:
    import shutil

    return os.environ.get("ANIMFIX_FFMPEG") or shutil.which("ffmpeg")


def _run_ffmpeg(args: list[str]) -> None:
    import subprocess

    proc = subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", *args], capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise ValueError(f"ffmpeg failed: {proc.stderr.strip()[-400:]}")


def _label(text: str, frames: list[int]) -> str:
    """ffmpeg drawtext filter writing `text` and the clip frame number on every picture."""
    font = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "arial.ttf").replace("\\", "/")
    if not os.path.exists(font):
        return "null"
    first = frames[0]
    step = frames[1] - frames[0] if len(frames) > 1 else 1
    font = font.replace(":", "\\:")
    return (
        f"drawtext=fontfile='{font}':text='{text} %{{eif\\:n*{step}+{first}\\:d}}':x=8:y=8:fontsize=26:"
        "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=5"
    )


def preview_render(
    client: CascadeurClient,
    label: str,
    start: int | None = None,
    end: int | None = None,
    step: int = 2,
    view: str = "three_quarter",
    focus: list[str] | None = None,
    width: int = 640,
    height: int = 480,
    follow: bool = False,
    clean: bool = True,
    max_frames: int = 12,
) -> dict:
    """Render frames of the open clip to ~/animfix-work/previews/<label>/ and build a contact
    sheet (and an mp4 when ffmpeg is installed). The camera is framed once on the middle frame,
    or re-framed on every frame with follow=True (travelling clips)."""
    import re
    import shutil

    status = client.call("status")
    total = int(status["frames"])
    first = 0 if start is None else max(0, int(start))
    last = total - 1 if end is None else min(total - 1, int(end))
    step = max(1, int(step))
    while (last - first) // step + 1 > max(2, int(max_frames)):
        step += 1
    frames = list(range(first, last + 1, step))
    folder = config.work_dir() / "previews" / re.sub(r"[^A-Za-z0-9_.-]+", "_", label)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    begin = client.call(
        "render_begin",
        frame=(first + last) // 2,
        view=view,
        focus=focus,
        margin=1.12,
        aspect=width / height,
        clean=clean,
    )
    try:
        for index, frame in enumerate(frames):
            path = str(folder / f"f_{index:04d}.png")
            client.call(
                "render_step",
                path=path,
                frame=frame,
                width=width,
                height=height,
                follow={"view": view, "focus": focus} if follow else None,
            )
            if not client.wait_for_file(path, timeout=60):
                raise ValueError(f"Render of frame {frame} did not finish; is Cascadeur's window minimized?")
    finally:
        client.call("render_end", mode=begin.get("mode") if clean else None)
    out = {"label": label, "folder": str(folder), "frames": frames, "step": step}
    fps = float(status.get("fps") or 30.0) / step
    (folder / "info.json").write_text(json.dumps({"frames": frames, "fps": fps, "size": [width, height]}))
    if _ffmpeg():
        columns = min(8, len(frames))
        rows = -(-len(frames) // columns)
        pattern = str(folder / "f_%04d.png")
        sheet = str(folder / "sheet.jpg")
        _run_ffmpeg(
            [
                "-i",
                pattern,
                "-vf",
                f"{_label('f', frames)},scale=320:-1,tile={columns}x{rows}",
                "-frames:v",
                "1",
                "-q:v",
                "4",
                sheet,
            ]
        )
        video = str(folder / "clip.mp4")
        _run_ffmpeg(
            [
                "-framerate",
                f"{fps:.3f}",
                "-i",
                pattern,
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                video,
            ]
        )
        out.update({"sheet": sheet, "video": video})
    else:
        out["note"] = "ffmpeg not found: frames only (set ANIMFIX_FFMPEG or install ffmpeg for sheets and video)"
    return out


def preview_compare(before: str, after: str) -> dict:
    """Side-by-side video and a two-row contact sheet of two previews made with preview_render
    (same frame range and view). Left / top is `before`."""
    if not _ffmpeg():
        raise ValueError("ffmpeg not found (set ANIMFIX_FFMPEG or install ffmpeg)")
    base = config.work_dir() / "previews"
    a, b = base / before, base / after
    for folder in (a, b):
        if not (folder / "info.json").exists():
            raise ValueError(f"No preview named {folder.name}: run cascadeur_preview first")
    info_a, info_b = json.loads((a / "info.json").read_text()), json.loads((b / "info.json").read_text())
    count = min(len(info_a["frames"]), len(info_b["frames"]))
    fps = info_a["fps"]
    video = str(base / f"{before}_vs_{after}.mp4")
    inputs = [
        "-framerate",
        f"{fps:.3f}",
        "-i",
        str(a / "f_%04d.png"),
        "-framerate",
        f"{fps:.3f}",
        "-i",
        str(b / "f_%04d.png"),
    ]
    _run_ffmpeg(
        [
            *inputs,
            "-filter_complex",
            f"[0:v]{_label(before, info_a['frames'])}[l];[1:v]{_label(after, info_b['frames'])}[r];"
            "[l][r]hstack=inputs=2,pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-pix_fmt",
            "yuv420p",
            video,
        ]
    )
    columns = min(8, count)
    every = max(1, -(-count // columns))
    sheet = str(base / f"{before}_vs_{after}.jpg")
    columns = min(6, columns)
    every = max(1, -(-count // columns))

    def pick(name: str, frames: list[int]) -> str:
        return f"{_label(name, frames)},select='not(mod(n\\,{every}))',scale=360:-1,tile={columns}x1"

    _run_ffmpeg(
        [
            *inputs,
            "-filter_complex",
            f"[0:v]{pick(before, info_a['frames'])}[top];[1:v]{pick(after, info_b['frames'])}[bottom];"
            "[top][bottom]vstack=inputs=2",
            "-frames:v",
            "1",
            "-q:v",
            "4",
            sheet,
        ]
    )
    out = {
        "video": video,
        "sheet": sheet,
        "frames_compared": count,
        "sheet_frames": info_a["frames"][::every][:columns],
    }
    if info_a["frames"] != info_b["frames"]:
        out["warning"] = "The two previews cover different frames"
    return out
