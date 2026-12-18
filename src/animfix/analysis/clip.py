"""Clip health check on sampled joint motion.

Input is a *clip*: ``{"fps": float, "frames": [int], "joints": {name: {"parent": str|None,
"p": [[x, y, z], ...], "q": [[w, x, y, z], ...] (optional)}}}`` with positions in centimetres
and Z up. Use :func:`from_y_up` for Cascadeur data.

Every check returns metrics plus issues ``{"check", "severity", "message", ...}`` where severity
is ``problem`` (visible in game), ``warning`` (likely visible or fragile) or ``info``.
"""

from __future__ import annotations

import math
import re
from statistics import median

STANDARD_FPS = (24.0, 25.0, 30.0, 48.0, 50.0, 60.0, 120.0)

FOOT_RX = re.compile(r"ball|toe|foot|ankle|paw|hoof", re.I)
PELVIS_RX = re.compile(r"pelvis|hips?$|^hips?[_ .]|^bip\d*$|^cg$|^cog$|center_?of_?gravity", re.I)
IGNORE_RX = re.compile(r"^ik_|_end$|nub$|_leaf$|^vb[ _]", re.I)


# ---------------------------------------------------------------------------
# Small vector helpers (no numpy on purpose: clips are small)
# ---------------------------------------------------------------------------


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _norm(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _hdist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _percentile(values, q):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = (len(ordered) - 1) * q
    low, high = math.floor(index), math.ceil(index)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def _r(value, digits=2):
    return round(float(value), digits)


def _quat_angle_deg(a, b):
    dot = abs(sum(x * y for x, y in zip(a, b, strict=False)))
    return math.degrees(2.0 * math.acos(min(1.0, dot)))


def _quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _yaw_change_deg(q_first, q_last):
    """Rotation about world Z between two orientations (degrees, signed)."""
    w, x, y, z = q_first
    rel = _quat_mul(q_last, (w, -x, -y, -z))
    # Twist about Z of the relative rotation.
    angle = 2.0 * math.atan2(rel[3], rel[0])
    angle = (angle + math.pi) % (2 * math.pi) - math.pi
    return math.degrees(angle)


def from_y_up(clip: dict) -> dict:
    """Convert a Y-up clip (Cascadeur, Unity) to Z-up in place and return it."""
    for joint in clip["joints"].values():
        joint["p"] = [[x, -z, y] for x, y, z in joint["p"]]
        if joint.get("q"):
            # Rotate frames by +90 deg about X: q' = r * q
            r = (math.sqrt(0.5), math.sqrt(0.5), 0.0, 0.0)
            joint["q"] = [list(_quat_mul(r, q)) for q in joint["q"]]
    clip["up_axis"] = "z"
    return clip


# ---------------------------------------------------------------------------
# Skeleton roles
# ---------------------------------------------------------------------------


def _children(joints):
    out = {name: [] for name in joints}
    for name, joint in joints.items():
        parent = joint.get("parent")
        if parent in out:
            out[parent].append(name)
    return out


def _descendants(name, children):
    stack, seen = list(children.get(name, [])), set()
    while stack:
        item = stack.pop()
        if item not in seen:
            seen.add(item)
            stack.extend(children.get(item, []))
    return seen


def find_roles(clip: dict, feet: list[str] | None = None) -> dict:
    joints = clip["joints"]
    children = _children(joints)
    roots = [n for n, j in joints.items() if j.get("parent") not in joints]
    root = max(roots, key=lambda n: len(_descendants(n, children))) if roots else None
    # Skip an armature object / empty that only carries one root bone.
    while root and len(children.get(root, [])) == 1 and re.match(r"armature|scene|rootnode", root, re.I):
        root = children[root][0]
    pelvis = next((n for n in joints if PELVIS_RX.search(n) and not IGNORE_RX.search(n)), None)
    if pelvis is None and root:
        kids = children.get(root, [])
        pelvis = max(kids, key=lambda n: len(_descendants(n, children))) if kids else root
    if feet:
        missing = [f for f in feet if f not in joints]
        if missing:
            raise ValueError(f"Unknown foot joints: {missing}")
        contact = list(feet)
    else:
        candidates = [n for n in joints if FOOT_RX.search(n) and not IGNORE_RX.search(n)]
        # Keep the most distal joint of each chain (ball/toe rather than ankle).
        contact = [n for n in candidates if not (_descendants(n, children) & set(candidates))]
        if not contact:
            leaves = [n for n in joints if not children[n] and not IGNORE_RX.search(n)]
            lowest = min((min(p[2] for p in joints[n]["p"]) for n in leaves), default=0.0)
            contact = [n for n in leaves if min(p[2] for p in joints[n]["p"]) < lowest + 5.0]
    body = ({root} | _descendants(root, children)) if root else set(joints)
    return {"root": root, "pelvis": pelvis, "feet": sorted(contact), "_body": body}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check_timing(clip):
    fps, count = clip.get("fps") or 0.0, len(clip["frames"])
    metrics = {"fps": fps, "frames": count, "seconds": _r(count / fps, 3) if fps else None}
    issues = []
    if fps and not any(abs(fps - s) < 0.01 for s in STANDARD_FPS):
        issues.append({"check": "timing", "severity": "warning", "message": f"Unusual frame rate {fps}"})
    if count < 2:
        issues.append({"check": "timing", "severity": "problem", "message": "Clip has fewer than 2 frames"})
    return metrics, issues


def check_root(clip, roles):
    joints, fps = clip["joints"], clip.get("fps") or 30.0
    count = len(clip["frames"])
    out, issues = {}, []
    duration = max(1, count - 1) / fps
    for role in ("root", "pelvis"):
        name = roles.get(role)
        if not name:
            continue
        p = joints[name]["p"]
        path = sum(_hdist(p[i], p[i - 1]) for i in range(1, len(p)))
        out[role] = {
            "joint": name,
            "net_horizontal_cm": _r(_hdist(p[0], p[-1])),
            "net_vector_cm": [_r(p[-1][0] - p[0][0]), _r(p[-1][1] - p[0][1])],
            "path_cm": _r(path),
            "avg_speed_cm_s": _r(_hdist(p[0], p[-1]) / duration),
            "height_range_cm": _r(max(v[2] for v in p) - min(v[2] for v in p)),
        }
        q = joints[name].get("q")
        if q:
            out[role]["turn_deg"] = _r(_yaw_change_deg(q[0], q[-1]), 1)
    root_net = out.get("root", {}).get("net_horizontal_cm", 0.0)
    pelvis_net = out.get("pelvis", {}).get("net_horizontal_cm", 0.0)
    if root_net < 15 and pelvis_net < 15:
        mode = "in_place"
    elif root_net >= 15:
        mode = "root_motion"
        if roles.get("root") and roles.get("pelvis") and roles["root"] != roles["pelvis"]:
            rp, pp = joints[roles["root"]]["p"], joints[roles["pelvis"]]["p"]
            offsets = [_hdist(a, b) for a, b in zip(rp, pp, strict=False)]
            drift = max(offsets) - min(offsets)
            out["pelvis_vs_root_offset_range_cm"] = _r(drift)
            if drift > 40:
                issues.append(
                    {
                        "check": "root",
                        "severity": "warning",
                        "message": f"Pelvis drifts {drift:.0f} cm relative to root: the root track does not "
                        "follow the body, so capsule and mesh will separate",
                    }
                )
    else:
        mode = "pelvis_travel"
        issues.append(
            {
                "check": "root",
                "severity": "warning",
                "message": f"Body travels {pelvis_net:.0f} cm but the root stays put: no root motion. "
                "Engine root motion will not move the capsule; extract root motion from the pelvis "
                "or make the clip in place",
            }
        )
    out["mode"] = mode
    return out, issues


def _spans(mask, min_len=3, gap=1):
    spans, start = [], None
    for i, flag in enumerate(mask + [False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            spans.append([start, i - 1])
            start = None
    merged = []
    for span in spans:
        if merged and span[0] - merged[-1][1] - 1 <= gap:
            merged[-1][1] = span[1]
        else:
            merged.append(span)
    return [s for s in merged if s[1] - s[0] + 1 >= min_len]


def _trim_span(p, s, e, tolerance=2.0):
    """Drop lift-off/touch-down frames whose speed differs from the span's median velocity.

    A height threshold alone keeps the first swing frames, where the foot is still low but
    already moving fast.
    """
    while e - s + 1 >= 4:
        steps = [(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]) for i in range(s, e)]
        mx, my = median(v[0] for v in steps), median(v[1] for v in steps)
        limit = max(tolerance, 0.5 * math.hypot(mx, my))
        first = math.hypot(steps[0][0] - mx, steps[0][1] - my)
        last = math.hypot(steps[-1][0] - mx, steps[-1][1] - my)
        if max(first, last) <= limit:
            break
        if first >= last:
            s += 1
        else:
            e -= 1
    return s, e


def _fit_velocity(points):
    """Least-squares horizontal velocity (cm/frame) and max residual (cm)."""
    n = len(points)
    t_mean = (n - 1) / 2
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x_mean, y_mean = sum(xs) / n, sum(ys) / n
    denom = sum((i - t_mean) ** 2 for i in range(n)) or 1.0
    vx = sum((i - t_mean) * (x - x_mean) for i, x in enumerate(xs)) / denom
    vy = sum((i - t_mean) * (y - y_mean) for i, y in enumerate(ys)) / denom
    residual = max(
        math.hypot(x - (x_mean + vx * (i - t_mean)), y - (y_mean + vy * (i - t_mean)))
        for i, (x, y) in enumerate(zip(xs, ys, strict=False))
    )
    return (vx, vy), residual


def _contact_mask(p, low, in_place):
    """Low AND nearly still relative to the ground (the treadmill for in-place clips)."""
    n = len(p)
    vel = []
    for i in range(n):
        a, b = max(0, i - 1), min(n - 1, i + 1)
        k = (b - a) or 1
        vel.append(((p[b][0] - p[a][0]) / k, (p[b][1] - p[a][1]) / k))
    ground = (0.0, 0.0)
    if in_place:
        planted = [v for v, m in zip(vel, low, strict=False) if m]
        if planted:
            ground = (median(v[0] for v in planted), median(v[1] for v in planted))
    rel = [math.hypot(v[0] - ground[0], v[1] - ground[1]) for v in vel]
    limit = max(0.5, 0.35 * _percentile(rel, 0.95))
    return [m and r <= limit for m, r in zip(low, rel, strict=False)]


def check_feet(
    clip, roles, mode, contact_height_cm=3.0, slide_tolerance_cm=2.0, floor_z=0.0, target_speed=None, scale=1.0
):
    """Contact spans per foot and how far each planted foot slides.

    Root motion / travelling clips: a planted foot must stay still in the world.
    In-place clips: every planted foot must move with one treadmill velocity, the speed the engine
    moves the character. Slip is measured against that single velocity, so the numbers match the
    root-motion version of the same clip.
    """
    joints, fps = clip["joints"], clip.get("fps") or 30.0
    frames = clip["frames"]
    feet = roles["feet"]
    out, issues = {"joints": {}}, []
    if not feet:
        issues.append({"check": "feet", "severity": "info", "message": "No foot joints found; pass feet=[...]"})
        return out, issues
    in_place = mode == "in_place"

    # Pass 1: contact spans and their own velocity.
    found = {}
    for name in feet:
        p = joints[name]["p"]
        z = [v[2] for v in p]
        planted = _percentile(z, 0.05)
        low = [h <= planted + contact_height_cm for h in z]
        if planted > floor_z + 30.0 * max(0.5, scale):  # never near the floor: flying, swimming, hanging
            low = [False] * len(z)
            out.setdefault("airborne", []).append(name)
        spans = []
        for s, e in _spans(_contact_mask(p, low, in_place)):
            s, e = _trim_span(p, s, e)
            velocity, _ = _fit_velocity(p[s : e + 1])
            spans.append((s, e, velocity))
        roles.setdefault("_contact_starts", {})[name] = [s for s, _, _ in spans]
        found[name] = (p, z, planted, low, spans)

    # One treadmill velocity for the whole clip.
    belt = (0.0, 0.0)
    span_velocities = [v for *_, spans in found.values() for _, _, v in spans]
    if in_place and span_velocities:
        belt = (median(v[0] for v in span_velocities), median(v[1] for v in span_velocities))

    # Pass 2: slide of each planted foot against the ground.
    for name, (p, z, planted, low, spans) in found.items():
        rows = []
        for s, e, velocity in spans:
            seg = [(p[i][0] - belt[0] * (i - s), p[i][1] - belt[1] * (i - s)) for i in range(s, e + 1)]
            slide = max(math.hypot(x - seg[0][0], y - seg[0][1]) for x, y in seg)
            row = {"frames": [frames[s], frames[e]], "slide_cm": _r(slide)}
            if in_place:
                row["step_speed_cm_s"] = _r(math.hypot(*velocity) * fps)
            rows.append(row)
        dips = sum(1 for h, m in zip(z, low, strict=False) if m and h < planted - 1.5)
        worst = max(rows, key=lambda r: r["slide_cm"], default=None)
        entry = {
            "contacts": len(rows),
            "worst_slide_cm": worst["slide_cm"] if worst else 0.0,
            "planted_height_cm": _r(planted),
            "lowest_cm": _r(min(z)),
            "spans": rows[:8],
            "contact_starts": [frames[st] for st, _, _ in spans][:8],
        }
        if dips:
            entry["dip_frames"] = dips
        out["joints"][name] = entry
        if worst and worst["slide_cm"] > slide_tolerance_cm:
            ground = "against the treadmill" if in_place else "while planted"
            issues.append(
                {
                    "check": "feet",
                    "severity": "problem" if worst["slide_cm"] > 2 * slide_tolerance_cm else "warning",
                    "message": f"{name} slides {ground}: up to {worst['slide_cm']:.1f} cm "
                    f"(frames {worst['frames'][0]}-{worst['frames'][1]})",
                    "joint": name,
                    "frames": worst["frames"],
                }
            )
        if dips:
            issues.append(
                {
                    "check": "feet",
                    "severity": "warning",
                    "message": f"{name} sinks below its contact height on {dips} frames",
                    "joint": name,
                }
            )

    floor_ok = all(-3.0 <= out["joints"][n]["planted_height_cm"] - floor_z <= 15.0 for n in feet)
    out["floor_z_cm"] = floor_z
    if floor_ok:
        below = {n: out["joints"][n]["lowest_cm"] for n in feet if out["joints"][n]["lowest_cm"] < floor_z - 1.0}
        if below:
            issues.append(
                {"check": "feet", "severity": "problem", "message": f"Feet go below the floor (z={floor_z}): {below}"}
            )
    else:
        out["floor_note"] = "Feet do not rest near the floor height; penetration check skipped"

    if in_place and span_velocities:
        speed = math.hypot(*belt) * fps
        steps = [math.hypot(*v) * fps for v in span_velocities]
        spread = (max(steps) - min(steps)) / speed if speed > 1 else 0.0
        out["treadmill_speed_cm_s"] = _r(speed)
        # The character travels opposite to the belt; per frame, Z-up (x, y).
        out["travel_cm_per_frame"] = [_r(-belt[0], 4), _r(-belt[1], 4)]
        out["step_speed_spread"] = _r(spread)
        out["engine_speed_hint"] = (
            f"Move the character at about {speed:.0f} cm/s (UE MaxWalkSpeed) / {speed / 100:.2f} m/s (Unity) "
            "for feet to stay planted"
        )
        if spread > 0.2 and len(steps) > 1:
            issues.append(
                {
                    "check": "feet",
                    "severity": "warning",
                    "message": f"Steps move at different speeds ({spread:.0%} spread): feet will slide at any "
                    "single movement speed",
                }
            )
        if target_speed:
            rate = target_speed / speed if speed > 1 else None
            out["target_speed_cm_s"] = target_speed
            if rate:
                out["play_rate_for_target"] = _r(rate, 3)
                if abs(rate - 1) > 0.05:
                    issues.append(
                        {
                            "check": "feet",
                            "severity": "problem",
                            "message": f"At {target_speed:.0f} cm/s feet slide ({speed:.0f} cm/s in the clip). "
                            f"Play at rate {rate:.2f} or retime the clip by {1 / rate:.2f}",
                        }
                    )
    return out, issues


def _local(clip, roles, mode):
    """Positions with horizontal travel of the carrier joint removed."""
    joints = clip["joints"]
    carrier = roles.get("root") if mode == "root_motion" else roles.get("pelvis")
    if mode == "in_place" or not carrier:
        return {n: j["p"] for n, j in joints.items()}
    base = joints[carrier]["p"]
    turns = [0.0] * len(base)
    quats = joints[carrier].get("q")
    if quats and len(quats) == len(base):  # a turning run: also undo the carrier's yaw
        yaw = [math.atan2(2 * (q[0] * q[3] + q[1] * q[2]), 1 - 2 * (q[2] ** 2 + q[3] ** 2)) for q in quats]
        turns = [y - yaw[0] for y in yaw]
    out = {}
    for n, j in joints.items():
        rows = []
        for v, b, t in zip(j["p"], base, turns, strict=False):
            x, y = v[0] - b[0], v[1] - b[1]
            c, sn = math.cos(-t), math.sin(-t)
            rows.append((x * c - y * sn, x * sn + y * c, v[2]))
        out[n] = rows
    return out


def check_loop(clip, roles, mode, loop=None, scale=1.0):
    count = len(clip["frames"])
    if count < 4:
        return {}, []
    local = _local(clip, roles, mode)
    # Vertical travel (flying up, falling) must not count as a seam either: follow the joint that
    # carries the body in all three axes.
    for carrier in (roles.get("root"), roles.get("pelvis")):
        track = local.get(carrier) if carrier else None
        if track and _norm(_sub(track[-1], track[0])) > 5.0 * scale:
            local = {n: [_sub(v, b) for v, b in zip(p, track, strict=False)] for n, p in local.items()}
            break
    worst_joint, worst, worst_ratio = None, 0.0, 0.0
    excursion = 0.0
    for name, p in local.items():
        if IGNORE_RX.search(name) or name not in roles["_body"]:
            continue
        steps = [_norm(_sub(p[i], p[i - 1])) for i in range(1, count)]
        typical = _percentile(steps, 0.95)
        same = _norm(_sub(p[-1], p[0]))  # last frame duplicates first
        nxt = _norm(_sub(p[0], tuple(2 * a - b for a, b in zip(p[-1], p[-2], strict=False))))  # first follows last
        seam = min(same, nxt)
        xs = [v[0] for v in p]
        ys = [v[1] for v in p]
        zs = [v[2] for v in p]
        excursion = max(excursion, max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        ratio = seam / max(typical, 0.2)
        if seam > worst:
            worst, worst_joint, worst_ratio = seam, name, ratio
    looks_like_loop = worst < 0.25 * max(excursion, 1.0)
    metrics = {
        "looks_like_loop": looks_like_loop,
        "seam_cm": _r(worst),
        "seam_vs_typical_step": _r(worst_ratio),
        "worst_joint": worst_joint,
    }
    issues = []
    treat_as_loop = looks_like_loop if loop is None else loop
    if treat_as_loop and worst > 1.0 * scale and worst_ratio > 2.0:
        issues.append(
            {
                "check": "loop",
                "severity": "problem",
                "message": f"Loop seam pops: {worst_joint} jumps {worst:.1f} cm between the last and first frame "
                f"({worst_ratio:.1f}x a normal frame step)",
                "joint": worst_joint,
            }
        )
    return metrics, issues


def _leg_chain(clip, foot, up=3):
    joints = clip["joints"]
    chain, name = {foot}, foot
    for _ in range(up):
        name = joints[name].get("parent")
        if name not in joints:
            break
        chain.add(name)
    chain |= _descendants(foot, _children(joints))
    return chain


def body_scale(clip, roles):
    """Character size relative to a 170 cm human, so thresholds in cm fit a small creature too."""
    first = [j["p"][0] for n, j in clip["joints"].items() if n in roles["_body"] and j.get("p")]
    if len(first) < 2:
        return 1.0
    size = max(max(p[i] for p in first) - min(p[i] for p in first) for i in range(3))
    return min(3.0, max(0.3, size / 170.0))


def check_pops(clip, roles, abs_threshold=4.0, ratio=6.0, window=6, scale=1.0):
    joints, frames = clip["joints"], clip["frames"]
    abs_threshold *= scale
    hits = []
    abrupt = {}
    for name, joint in joints.items():
        if name not in roles["_body"]:
            continue
        p = joint["p"]
        n = len(p)
        if n < 5:
            continue
        zero = (0.0, 0.0, 0.0)
        vec = [zero] + [_sub(_sub(p[i + 1], p[i]), _sub(p[i], p[i - 1])) for i in range(1, n - 1)] + [zero]
        acc = [_norm(v) for v in vec]
        for i in range(1, n - 1):
            lo, hi = max(1, i - window), min(n - 1, i + window + 1)
            around = [acc[k] for k in range(lo, hi) if abs(k - i) > 1]
            base = median(around) if around else 0.0
            if acc[i] > abs_threshold and acc[i] > ratio * max(base, 0.3 * scale):
                # A teleport is a velocity spike that lasts one frame: two opposite accelerations
                # in a row. A single spike is just a snappy start or stop (attacks, hits).
                spike = any(
                    acc[k] > 0.4 * acc[i]
                    and sum(a * b for a, b in zip(vec[i], vec[k], strict=False)) < -0.5 * acc[i] * acc[k]
                    for k in (i - 1, i + 1)
                )
                if not spike:
                    if acc[i] > 2 * abs_threshold:
                        abrupt.setdefault(i, []).append(name)
                    continue
                hits.append(
                    {
                        "joint": name,
                        "index": i,
                        "frame": frames[i],
                        "accel_cm_f2": _r(acc[i]),
                        "x_normal": _r(acc[i] / max(base, 0.3 * scale), 1),
                    }
                )
    hits.sort(key=lambda h: -h["x_normal"])
    by_index = {}
    for hit in hits:
        by_index.setdefault(hit.pop("index"), []).append(hit["joint"])
    starts = roles.get("_contact_starts", {})
    issues = []
    for index, names in sorted(by_index.items(), key=lambda item: -len(item[1]))[:5]:
        impact = next(
            (
                foot
                for foot, foot_starts in starts.items()
                if any(abs(index - s) <= 1 for s in foot_starts) and set(names) <= _leg_chain(clip, foot)
            ),
            None,
        )
        frame = frames[index]
        if impact:
            issues.append(
                {
                    "check": "pops",
                    "severity": "warning",
                    "message": f"Hard foot impact at frame {frame}: {impact} stops within one frame. "
                    "Add a frame of deceleration if it looks like a clunk",
                    "frames": [frame],
                }
            )
        else:
            issues.append(
                {
                    "check": "pops",
                    "severity": "problem",
                    "message": f"Sudden jump at frame {frame} on {len(names)} joint(s): {', '.join(names[:5])}",
                    "frames": [frame],
                }
            )
    sharp = sorted(abrupt.items(), key=lambda item: -len(item[1]))[:3]
    if sharp:
        where = ", ".join(f"{frames[i]} ({len(names)} joints)" for i, names in sharp)
        issues.append(
            {
                "check": "pops",
                "severity": "warning",
                "message": f"Abrupt start or stop at frame(s) {where}: fine for hits and snaps, "
                "ease it if it reads as a glitch",
                "frames": [frames[i] for i, _ in sharp],
            }
        )
    return {"pop_count": len(hits), "abrupt_count": len(abrupt), "top": hits[:10]}, issues


SG5 = (-3 / 35, 12 / 35, 17 / 35, 12 / 35, -3 / 35)


def check_jitter(clip, roles, tolerance_cm=0.15, scale=1.0):
    tolerance_cm *= max(1.0, scale)  # below ~1.5 mm nothing is visible, however small the creature
    rows = []
    for name, joint in clip["joints"].items():
        if IGNORE_RX.search(name) or name not in roles["_body"]:
            continue
        p = joint["p"]
        if len(p) < 7:
            continue
        vectors = []
        for i in range(2, len(p) - 2):
            smooth = [sum(c * p[i + k - 2][axis] for k, c in enumerate(SG5)) for axis in range(3)]
            vectors.append(_sub(p[i], smooth))
        residuals = [_norm(v) for v in vectors]
        # Noise zigzags: the residual points the other way on the next frame. A fast but smooth
        # move (a wing beat, a whip) keeps its direction for several frames and is not jitter.
        flips = sum(
            1 for a, b in zip(vectors, vectors[1:], strict=False) if sum(x * y for x, y in zip(a, b, strict=False)) < 0
        )
        zigzag = flips / max(1, len(vectors) - 1)
        # Median, not RMS: noise is on every frame, while a few kinks (contacts, key poses) are not jitter.
        # On a fast-moving part (a wing tip) small noise is invisible: compare with its speed.
        speed = median(_norm(_sub(p[i], p[i - 1])) for i in range(1, len(p)))
        level = median(residuals)
        rows.append((name, level if zigzag > 0.6 and level > 0.05 * speed else 0.0, max(residuals)))
    rows.sort(key=lambda r: -r[1])
    noisy = [r for r in rows if r[1] > tolerance_cm]
    issues = []
    if noisy:
        issues.append(
            {
                "check": "jitter",
                "severity": "warning" if len(noisy) < 5 else "problem",
                "message": f"Jitter on {len(noisy)} joint(s), worst {noisy[0][0]} {noisy[0][1]:.2f} cm: "
                "smooth or unbake these tracks",
                "joints": [r[0] for r in noisy[:10]],
            }
        )
    return {"worst": [{"joint": n, "median_cm": _r(a, 3), "max_cm": _r(b, 3)} for n, a, b in rows[:8]]}, issues


def check_rotation_flips(clip, roles, abs_deg=45.0, ratio=3.0):
    hits = []
    for name, joint in clip["joints"].items():
        if name not in roles["_body"]:
            continue
        q = joint.get("q")
        if not q or len(q) < 4:
            continue
        steps = [_quat_angle_deg(q[i], q[i - 1]) for i in range(1, len(q))]
        for i, step in enumerate(steps):
            # A flip is an isolated jump; fast but smooth rotation (spins, flips, swings) has big
            # neighbouring steps too.
            neighbours = [steps[k] for k in (i - 1, i + 1) if 0 <= k < len(steps)]
            if step > abs_deg and step > ratio * max(max(neighbours, default=0.0), 2.0):
                hits.append({"joint": name, "frame": clip["frames"][i + 1], "deg": _r(step, 1)})
    issues = []
    if hits:
        names = sorted({h["joint"] for h in hits})
        issues.append(
            {
                "check": "rotation",
                "severity": "problem",
                "message": f"Rotation flips (spins in one frame) on {', '.join(names[:6])}: usually Euler "
                "flips or gimbal issues from export/retarget",
                "frames": sorted({h["frame"] for h in hits})[:10],
            }
        )
    return {"flip_count": len(hits), "top": hits[:10]}, issues


def check_bone_stretch(clip, roles, tolerance=0.03):
    joints = clip["joints"]
    skip = {roles.get("root"), roles.get("pelvis")}
    rows = []
    for name, joint in joints.items():
        parent = joint.get("parent")
        if parent not in joints or name in skip or parent in skip or IGNORE_RX.search(name):
            continue
        if name not in roles["_body"]:
            continue
        if joints[parent].get("parent") not in joints:  # direct child of a top node
            continue
        lengths = [_norm(_sub(a, b)) for a, b in zip(joint["p"], joints[parent]["p"], strict=False)]
        base = median(lengths)
        if base < 1.0:
            continue
        change = (max(lengths) - min(lengths)) / base
        if change > tolerance and max(lengths) - min(lengths) > 0.5:
            rows.append({"joint": name, "parent": parent, "length_cm": _r(base), "change": _r(change, 3)})
    rows.sort(key=lambda r: -r["change"])
    issues = []
    if rows:
        issues.append(
            {
                "check": "bones",
                "severity": "warning",
                "message": f"{len(rows)} bone(s) change length during the clip (worst {rows[0]['joint']} "
                f"{rows[0]['change']:.0%}): translation or scale keys on bones, often from retargeting",
                "joints": [r["joint"] for r in rows[:10]],
            }
        )
    return {"stretching": rows[:10]}, issues


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def analyze(
    clip: dict,
    feet: list[str] | None = None,
    loop: bool | None = None,
    target_speed_cm_s: float | None = None,
    contact_height_cm: float = 3.0,
    slide_tolerance_cm: float = 2.0,
    floor_z_cm: float = 0.0,
    jitter_tolerance_cm: float = 0.15,
) -> dict:
    roles = find_roles(clip, feet)
    report: dict = {"roles": roles}
    issues: list = []

    def add(key, result):
        metrics, found = result
        report[key] = metrics
        issues.extend(found)

    add("timing", check_timing(clip))
    add("root", check_root(clip, roles))
    mode = report["root"]["mode"]
    add(
        "feet",
        check_feet(
            clip,
            roles,
            mode,
            contact_height_cm,
            slide_tolerance_cm,
            floor_z_cm,
            target_speed_cm_s,
            scale=body_scale(clip, roles),
        ),
    )
    add("loop", check_loop(clip, roles, mode, loop, scale=body_scale(clip, roles)))
    scale = body_scale(clip, roles)
    add("pops", check_pops(clip, roles, scale=scale))
    add("jitter", check_jitter(clip, roles, jitter_tolerance_cm, scale=scale))
    add("rotation", check_rotation_flips(clip, roles))
    add("bones", check_bone_stretch(clip, roles))
    order = {"problem": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    worst = issues[0]["severity"] if issues else "ok"
    report["verdict"] = {"problem": "problems", "warning": "warnings", "info": "ok"}.get(worst, "ok")
    report["issues"] = issues
    roles.pop("_body", None)
    roles.pop("_contact_starts", None)
    return report
