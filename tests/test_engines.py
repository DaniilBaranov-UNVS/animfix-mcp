"""Engine bridge helpers that need no engine: Unity .meta clips, clip slicing, creature scale."""

from animfix import pipeline
from animfix.analysis import clip as clip_mod
from animfix.engines import unity

META = """fileFormatVersion: 2
ModelImporter:
  animations:
    clipAnimations:
    - serializedVersion: 16
      name: Fly Idle
      takeName: Take 001
      firstFrame: 0
      lastFrame: 16
      loopTime: 1
      events:
      - time: 0.5
        functionName: Flap
      curves:
      - name: gravityWeight
    - serializedVersion: 16
      name: Fly Back
      takeName: Take 001
      firstFrame: 20
      lastFrame: 36
      loopTime: 0
    isReadable: 0
  meshes:
    globalScale: 1
"""


def test_unity_clips_from_meta(tmp_path):
    asset = tmp_path / "TD_Air.FBX"
    asset.write_bytes(b"")
    (tmp_path / "TD_Air.FBX.meta").write_text(META, encoding="utf-8")
    clips = unity.clips(str(asset))
    assert [c["name"] for c in clips] == ["Fly Idle", "Fly Back"]
    assert clips[0] == {"name": "Fly Idle", "take": "Take 001", "first": 0.0, "last": 16.0, "loop": True}
    assert clips[1]["loop"] is False and clips[1]["first"] == 20.0


def test_unity_clips_without_meta(tmp_path):
    assert unity.clips(str(tmp_path / "missing.fbx")) == []


def _clip(frames=40, height=0.0, size=170.0):
    def track(x, z):
        return [[x, 0.0, z] for _ in range(frames)]

    joints = {
        "root": {"parent": None, "p": track(0.0, height)},
        "pelvis": {"parent": "root", "p": track(0.0, height + size * 0.55)},
        "head": {"parent": "pelvis", "p": track(0.0, height + size)},
        "foot_l": {"parent": "pelvis", "p": track(10.0, height + 2.0)},
        "foot_r": {"parent": "pelvis", "p": track(-10.0, height + 2.0)},
    }
    return {"fps": 30.0, "frames": list(range(frames)), "joints": joints}


def test_slice_clip_keeps_range():
    part = pipeline.slice_clip(_clip(), 10, 19)
    assert part["frames"] == list(range(10, 20))
    assert all(len(j["p"]) == 10 for j in part["joints"].values())


def test_body_scale_follows_size():
    small, human = _clip(size=85.0), _clip(size=170.0)
    assert clip_mod.body_scale(small, clip_mod.find_roles(small)) < 0.6
    assert abs(clip_mod.body_scale(human, clip_mod.find_roles(human)) - 1.0) < 0.05


def test_airborne_feet_are_not_checked_for_sliding():
    clip = _clip(height=300.0)
    for i, v in enumerate(clip["joints"]["foot_l"]["p"]):
        v[0] += 3.0 * i  # drifting sideways while flying is not foot sliding
    report = clip_mod.analyze(clip)
    assert "foot_l" in report["feet"].get("airborne", [])
    assert not [i for i in report["issues"] if i["check"] == "feet" and i["severity"] == "problem"]


def test_travel_vector_scales_to_game_speed():
    report = {"feet": {"travel_cm_per_frame": [0.0, 5.0]}, "timing": {"fps": 30.0}}
    assert pipeline._travel_vector(report, None) == [0.0, 5.0]
    scaled = pipeline._travel_vector(report, 300.0)  # 300 cm/s at 30 fps = 10 cm per frame
    assert abs(scaled[1] - 10.0) < 1e-9 and scaled[0] == 0.0


def test_travel_vector_needs_a_treadmill():
    import pytest

    with pytest.raises(ValueError):
        pipeline._travel_vector({"feet": {}, "timing": {"fps": 30.0}}, None)
