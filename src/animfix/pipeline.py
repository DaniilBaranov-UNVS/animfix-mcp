"""High-level operations behind the MCP tools: load a clip, check it, guard exports."""

from __future__ import annotations

import os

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
