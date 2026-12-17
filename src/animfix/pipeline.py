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
