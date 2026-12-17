"""Compare two exports of the same character: skeleton, file settings and motion.

Use it as the export guard: reference = the FBX the engine gave you (or the last good export),
candidate = what Cascadeur/Blender produced. Anything that differs is what will break on import.
"""

from __future__ import annotations

import math
import re
from statistics import median

LEAF_RX = re.compile(r"(_end|end|nub|_leaf)$", re.I)


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=False)))


def _r(value, digits=2):
    return round(float(value), digits)


def compare_headers(ref: dict, cand: dict) -> list[dict]:
    issues = []
    for key, label in (("unit", "Units"), ("up", "Up axis"), ("front", "Front axis"), ("fps", "Frame rate")):
        if ref.get(key) is not None and cand.get(key) is not None and ref[key] != cand[key]:
            issues.append(
                {
                    "check": "file",
                    "severity": "problem" if key in ("unit", "fps") else "warning",
                    "message": f"{label} differs: reference {ref[key]}, candidate {cand[key]}",
                }
            )
    return issues


def compare_skeletons(ref: dict, cand: dict) -> dict:
    """ref/cand are fbx_tool `inspect` results."""
    rj = {j["name"]: j for j in ref["joints"] if j["kind"] != "armature"}
    cj = {j["name"]: j for j in cand["joints"] if j["kind"] != "armature"}
    common = sorted(set(rj) & set(cj))
    missing = sorted(set(rj) - set(cj))
    extra = sorted(set(cj) - set(rj))
    lower_c = {n.lower(): n for n in extra}
    renamed = {n: lower_c[n.lower()] for n in missing if n.lower() in lower_c}
    missing = [n for n in missing if n not in renamed]
    extra = [n for n in extra if n not in renamed.values()]
    extra_leaf = [n for n in extra if LEAF_RX.search(n)]
    issues = []
    if missing:
        issues.append(
            {
                "check": "skeleton",
                "severity": "problem",
                "message": f"{len(missing)} bone(s) missing in candidate: {', '.join(missing[:12])}",
            }
        )
    if renamed:
        pairs = ", ".join(f"{a}->{b}" for a, b in list(renamed.items())[:8])
        issues.append({"check": "skeleton", "severity": "problem", "message": f"Bones renamed (case): {pairs}"})
    if extra_leaf:
        issues.append(
            {
                "check": "skeleton",
                "severity": "warning",
                "message": f"{len(extra_leaf)} leaf/end bone(s) added (e.g. {extra_leaf[0]}): "
                "turn off 'Add Leaf Bones' or remove them with fbx_convert",
            }
        )
    other_extra = [n for n in extra if n not in extra_leaf]
    if other_extra:
        issues.append(
            {
                "check": "skeleton",
                "severity": "warning",
                "message": f"{len(other_extra)} extra bone(s) in candidate: {', '.join(other_extra[:12])}",
            }
        )
    reparented = [
        {"bone": n, "reference_parent": rj[n]["parent"], "candidate_parent": cj[n]["parent"]}
        for n in common
        if rj[n]["parent"] != cj[n]["parent"] and (rj[n]["parent"] in cj or cj[n]["parent"] in rj)
    ]
    if reparented:
        issues.append(
            {
                "check": "skeleton",
                "severity": "problem",
                "message": f"{len(reparented)} bone(s) have a different parent, e.g. {reparented[0]}",
            }
        )

    # Scale: ratio of parent-child offsets in the rest pose.
    ratios = [
        cj[n]["offset_cm"] / rj[n]["offset_cm"]
        for n in common
        if rj[n].get("offset_cm", 0) > 1.0 and cj[n].get("offset_cm", 0) > 0.0
    ]
    scale = median(ratios) if ratios else 1.0
    if abs(scale - 1.0) > 0.02:
        hint = ""
        if abs(scale - 100) < 5:
            hint = " (x100: cm vs m mix-up, typical Blender export to UE)"
        elif abs(scale - 0.01) < 0.0005:
            hint = " (x0.01: m vs cm mix-up)"
        issues.append(
            {
                "check": "skeleton",
                "severity": "problem",
                "message": f"Skeleton is scaled by {scale:.4g} relative to the reference{hint}",
            }
        )

    # Rest pose: positions relative to the first common root, after scale.
    rest_delta = []
    anchor = next((n for n in common if rj[n]["parent"] not in rj), common[0] if common else None)
    if anchor:
        ra, ca = rj[anchor]["rest_cm"], cj[anchor]["rest_cm"]
        for n in common:
            rv = [a - b for a, b in zip(rj[n]["rest_cm"], ra, strict=False)]
            cv = [(a - b) / scale for a, b in zip(cj[n]["rest_cm"], ca, strict=False)]
            rest_delta.append((n, _dist(rv, cv)))
        rest_delta.sort(key=lambda item: -item[1])
        if rest_delta and rest_delta[0][1] > 1.0:
            worst = rest_delta[0]
            issues.append(
                {
                    "check": "skeleton",
                    "severity": "warning",
                    "message": f"Rest pose differs, worst {worst[0]} by {worst[1]:.1f} cm (A/T-pose or bone "
                    "orientation change): retargeting and additive poses will be off",
                }
            )

    # Armature/root object transforms (what the engine sees as the root node).
    def node_transforms(info):
        return {o["name"]: o for o in info["objects"] if o["type"] in ("ARMATURE", "EMPTY") and not o["parent"]}

    ref_nodes, cand_nodes = node_transforms(ref), node_transforms(cand)
    for name, node in cand_nodes.items():
        other = ref_nodes.get(name)
        if other and (
            any(abs(a - b) > 1e-3 for a, b in zip(node["scale"], other["scale"], strict=False))
            or any(abs(a - b) > 0.5 for a, b in zip(node["rotation_deg"], other["rotation_deg"], strict=False))
        ):
            issues.append(
                {
                    "check": "skeleton",
                    "severity": "warning",
                    "message": f"Top node '{name}' transform differs: scale {other['scale']} -> {node['scale']}, "
                    f"rotation {other['rotation_deg']} -> {node['rotation_deg']}",
                }
            )
    timing = {"reference_frames": ref["frame_count"], "candidate_frames": cand["frame_count"]}
    if ref["frame_count"] != cand["frame_count"]:
        issues.append(
            {
                "check": "timing",
                "severity": "warning",
                "message": f"Frame count differs: {ref['frame_count']} -> {cand['frame_count']}",
            }
        )
    return {
        "bones": {"reference": len(rj), "candidate": len(cj), "common": len(common)},
        "missing": missing[:40],
        "extra": extra[:40],
        "renamed": renamed,
        "scale": _r(scale, 5),
        "worst_rest_delta": [{"bone": n, "cm": _r(d)} for n, d in rest_delta[:5]],
        "timing": timing,
        "issues": issues,
    }


def compare_motion(ref: dict, cand: dict, scale: float = 1.0, tolerance_cm: float = 0.5) -> dict:
    """ref/cand are fbx_tool `sample` results. Frames are matched by index."""
    rj, cj = ref["joints"], cand["joints"]
    common = sorted((set(rj) & set(cj)) - {n for n in rj if rj[n]["kind"] == "armature"})
    count = min(len(ref["frames"]), len(cand["frames"]))
    rows = []
    for n in common:
        errors = [_dist(rj[n]["p"][i], [v / scale for v in cj[n]["p"][i]]) for i in range(count)]
        worst = max(range(count), key=lambda i: errors[i]) if errors else 0
        rows.append((n, max(errors, default=0.0), sum(errors) / max(1, len(errors)), worst))
    rows.sort(key=lambda r: -r[1])
    issues = []
    bad = [r for r in rows if r[1] > tolerance_cm]
    if bad:
        n, worst, _, index = bad[0]
        issues.append(
            {
                "check": "motion",
                "severity": "problem" if worst > 5 * tolerance_cm else "warning",
                "message": f"Motion changed on {len(bad)} bone(s); worst {n} off by {worst:.1f} cm at frame "
                f"{cand['frames'][index] if index < len(cand['frames']) else index}",
            }
        )
    return {
        "frames_compared": count,
        "worst": [{"bone": n, "max_cm": _r(m, 3), "mean_cm": _r(a, 3)} for n, m, a, _ in rows[:8]],
        "issues": issues,
    }
