"""Pure parts of the timeline, rig and bridge code (no Cascadeur or Unreal needed)."""

import ast
import re
from pathlib import Path

import pytest

from animfix import pipeline, server
from animfix.cascadeur import runtime

SRC = Path(runtime.__file__).parent.parent


def test_blend_value_blends_floats_and_steps_the_rest():
    np = pytest.importorskip("numpy")
    a, b = np.array([0.0, 2.0], dtype=np.float32), np.array([2.0, 4.0], dtype=np.float32)
    assert list(runtime._blend_value(a, b, 0.5)) == [1.0, 3.0]
    assert runtime._blend_value(1.0, 3.0, 0.25) == 1.5
    assert runtime._blend_value(True, False, 0.4) is True
    assert runtime._blend_value("a", "b", 0.6) == "b"


def test_batch_rejects_unknown_and_private_functions():
    with pytest.raises(ValueError):
        runtime.batch([{"call": "no_such_function"}])
    with pytest.raises(ValueError):
        runtime.batch([{"call": "_modify"}])


def test_batch_reports_the_failing_step():
    with pytest.raises(RuntimeError, match=r"Step 1 \(timeline_insert\)"):
        runtime.batch([{"call": "batch", "args": {"steps": []}}, {"call": "timeline_insert"}])


def test_rig_hints_pick_templates():
    def guess(names):
        for pattern, template in runtime._RIG_HINTS:
            if any(re.search(pattern, n) for n in names):
                return template
        return None

    assert guess(["mixamorig:Hips", "mixamorig:LeftUpLeg"]) == "Mixamo_Namespace_Template_New"
    assert guess(["Hips", "LeftUpLeg"]) == "Mixamo_No_Namespace_Template_New"
    assert guess(["pelvis", "spine_05", "thigh_l"]) == "UE5"
    assert guess(["pelvis", "spine_03", "thigh_l"]) == "UE4_New"
    assert guess(["Bone001"]) is None


def test_unreal_script_parses_and_knows_every_command():
    source = (SRC / "engines" / "ue_script.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"do_list", "do_export", "do_import", "do_sequence", "do_meshes"} <= functions


def test_timeline_tool_checks_arguments():
    with pytest.raises(RuntimeError, match="op must be"):
        server.cascadeur_timeline("explode")
    with pytest.raises(RuntimeError, match="insert needs: frame"):
        server.cascadeur_timeline("insert")
    with pytest.raises(RuntimeError, match="copy needs to_frames"):
        server.cascadeur_pose("copy", frame=3)


def test_preview_compare_needs_existing_previews(tmp_path, monkeypatch):
    monkeypatch.setenv("ANIMFIX_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("ANIMFIX_FFMPEG", "ffmpeg")
    with pytest.raises(ValueError, match="No preview named"):
        pipeline.preview_compare("before", "after")


def _wave(count=21, amplitude=10.0):
    import math

    return [[amplitude * math.sin(2 * math.pi * f / (count - 1)), 100.0, 0.0] for f in range(count)]


def test_polish_smooth_removes_a_spike_and_keeps_the_ends():
    points = [[0.0, 100.0, 0.0] for _ in range(11)]
    points[5] = [8.0, 100.0, 0.0]
    out = runtime._polish_series("smooth", points, amount=1)
    assert out[5][0] == pytest.approx(4.0) and out[4][0] == pytest.approx(2.0)
    assert out[0] == points[0] and out[-1] == points[-1]


def test_polish_amplify_scales_arcs_around_their_average():
    points = _wave()
    out = runtime._polish_series("amplify", points, amount=1.5, loop=True)
    assert out[5][0] == pytest.approx(points[5][0] * 1.5)
    assert out[5][1] == pytest.approx(100.0)
    assert out[-1] == pytest.approx(out[0])


def test_polish_overlap_delays_the_motion_in_a_loop():
    points = _wave()
    out = runtime._polish_series("overlap", points, delay=2, loop=True)
    assert out[7][0] == pytest.approx(points[5][0])
    assert out[1][0] == pytest.approx(points[19][0])  # wraps around the seam


def test_polish_works_relative_to_the_body():
    body = [[3.0 * f, 0.0, 0.0] for f in range(21)]  # the body travels
    points = [[b[0] + w[0], w[1], 0.0] for b, w in zip(body, _wave(), strict=True)]
    out = runtime._polish_series("amplify", points, reference=body, amount=2.0, loop=True)
    assert out[5][0] - body[5][0] == pytest.approx(2.0 * (points[5][0] - body[5][0]))


def test_polish_rejects_unknown_op():
    with pytest.raises(ValueError):
        runtime._polish_series("wiggle", _wave())
