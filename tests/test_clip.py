"""Clip checks on synthetic walks with known defects."""

import math
import random

from animfix.analysis import clip as clip_mod

FPS = 30.0
CYCLE = 30  # frames per cycle
STANCE = 18  # frames the foot is planted
BELT = 5.0  # cm per frame = 150 cm/s


def _foot_x(t):
    """In-place foot: moves back at BELT during stance, swings forward otherwise."""
    phase = t % CYCLE
    stride = BELT * STANCE
    if phase < STANCE:
        return stride / 2 - BELT * phase, 2.0
    # Smooth swing: velocity goes -BELT -> forward -> -BELT with no jumps.
    duration = CYCLE - STANCE
    k = (phase - STANCE) / duration
    amp = stride / duration + BELT
    x = -stride / 2 + duration * (-BELT * k + amp * (k - math.sin(2 * math.pi * k) / (2 * math.pi)))
    return x, 2.0 + 10.0 * math.sin(math.pi * k)


def walk(frames=CYCLE + 1, travel=False, root_moves=True):
    joints = {
        "root": {"parent": None, "p": []},
        "pelvis": {"parent": "root", "p": []},
        "thigh_l": {"parent": "pelvis", "p": []},
        "foot_l": {"parent": "thigh_l", "p": []},
        "ball_l": {"parent": "foot_l", "p": []},
        "thigh_r": {"parent": "pelvis", "p": []},
        "foot_r": {"parent": "thigh_r", "p": []},
        "ball_r": {"parent": "foot_r", "p": []},
    }
    for t in range(frames):
        shift = BELT * t if travel else 0.0
        root_x = shift if root_moves else 0.0
        joints["root"]["p"].append([0.0, root_x, 0.0])
        joints["pelvis"]["p"].append([0.0, shift, 95.0])
        for side, offset, sx in (("l", 0, 10.0), ("r", CYCLE // 2, -10.0)):
            fx, fz = _foot_x(t + offset)
            # Rigid chain: thigh -> foot -> ball keep constant lengths.
            joints[f"ball_{side}"]["p"].append([sx, shift + fx, fz])
            joints[f"foot_{side}"]["p"].append([sx, shift + fx - 12.0, fz + 8.0])
            joints[f"thigh_{side}"]["p"].append([sx, shift + fx - 12.0, fz + 88.0])
    return {"fps": FPS, "frames": list(range(frames)), "joints": joints}


def issues(report, check):
    return [i for i in report["issues"] if i["check"] == check]


def test_clean_in_place_walk():
    report = clip_mod.analyze(walk())
    assert report["root"]["mode"] == "in_place"
    assert report["roles"]["feet"] == ["ball_l", "ball_r"]
    assert abs(report["feet"]["treadmill_speed_cm_s"] - 150.0) < 1.0
    assert report["loop"]["looks_like_loop"]
    assert report["verdict"] == "ok", report["issues"]


def test_target_speed_mismatch():
    report = clip_mod.analyze(walk(), target_speed_cm_s=200.0)
    found = issues(report, "feet")
    assert found and abs(report["feet"]["play_rate_for_target"] - 200 / 150) < 0.02


def test_in_place_slip_detected():
    clip = walk()
    for t in range(5, 12):
        clip["joints"]["ball_l"]["p"][t][1] += 4.0 * math.sin(math.pi * (t - 5) / 7)
    report = clip_mod.analyze(clip)
    assert any(i["joint"] == "ball_l" for i in issues(report, "feet"))


def test_root_motion_planted_feet_ok():
    report = clip_mod.analyze(walk(travel=True))
    assert report["root"]["mode"] == "root_motion"
    assert report["feet"]["joints"]["ball_l"]["worst_slide_cm"] < 1.0
    assert not issues(report, "feet")


def test_root_motion_slide_detected():
    clip = walk(travel=True)
    for t in range(0, STANCE):
        clip["joints"]["ball_r"]["p"][t + CYCLE // 2 - 15 if t + CYCLE // 2 - 15 >= 0 else t][1] += 0.4 * t
    report = clip_mod.analyze(clip)
    assert issues(report, "feet")


def test_pelvis_travel_without_root():
    report = clip_mod.analyze(walk(travel=True, root_moves=False))
    assert report["root"]["mode"] == "pelvis_travel"
    assert issues(report, "root")


def test_pop_detected():
    clip = walk()
    clip["joints"]["pelvis"]["p"][12][2] += 15.0
    report = clip_mod.analyze(clip)
    assert any(12 in i["frames"] for i in issues(report, "pops"))


def test_jitter_detected():
    clip = walk()
    rng = random.Random(1)
    for v in clip["joints"]["pelvis"]["p"]:
        v[0] += rng.uniform(-0.8, 0.8)
    report = clip_mod.analyze(clip)
    assert issues(report, "jitter")
    assert report["jitter"]["worst"][0]["joint"] == "pelvis"


def test_loop_seam_detected():
    clip = walk()
    clip["joints"]["pelvis"]["p"][-1][2] += 6.0
    report = clip_mod.analyze(clip, loop=True)
    assert issues(report, "loop")


def test_bone_stretch_detected():
    clip = walk()
    for t, v in enumerate(clip["joints"]["foot_l"]["p"]):
        v[2] += 3.0 * math.sin(t / 3)
    report = clip_mod.analyze(clip)
    assert any("foot_l" in i.get("joints", []) for i in issues(report, "bones"))


def test_rotation_flip_detected():
    clip = walk()
    q = []
    for t in range(len(clip["frames"])):
        angle = math.radians(2 * t) + (math.pi if t >= 20 else 0.0)
        q.append([math.cos(angle / 2), 0.0, 0.0, math.sin(angle / 2)])
    clip["joints"]["pelvis"]["q"] = q
    report = clip_mod.analyze(clip)
    assert any(20 in i["frames"] for i in issues(report, "rotation"))


def test_y_up_conversion():
    clip = {"fps": 30, "frames": [0], "joints": {"a": {"parent": None, "p": [[1.0, 2.0, 3.0]]}}}
    assert clip_mod.from_y_up(clip)["joints"]["a"]["p"] == [[1.0, -3.0, 2.0]]
