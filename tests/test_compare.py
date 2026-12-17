"""Export guard checks on synthetic inspect/sample results."""

import struct

from animfix.analysis import compare, fbx_header


def _inspect(scale=1.0, extra=(), drop=(), rename=None, frames=30):
    rename = rename or {}
    bones = [("root", None, (0, 0, 0)), ("pelvis", "root", (0, 0, 95)), ("thigh_l", "pelvis", (10, 0, 90))]
    bones += [("foot_l", "thigh_l", (10, 0, 10))] + list(extra)
    rows = []
    for name, parent, rest in bones:
        if name in drop:
            continue
        row = {
            "name": rename.get(name, name),
            "kind": "bone",
            "parent": rename.get(parent, parent),
            "rest_cm": [v * scale for v in rest],
        }
        if parent:
            prest = next(b[2] for b in bones if b[0] == parent)
            row["offset_cm"] = scale * sum((a - b) ** 2 for a, b in zip(rest, prest, strict=False)) ** 0.5
        rows.append(row)
    return {"joints": rows, "objects": [], "frame_count": frames}


def test_identical_skeletons_match():
    result = compare.compare_skeletons(_inspect(), _inspect())
    assert result["issues"] == [] and result["scale"] == 1.0


def test_x100_scale_detected():
    result = compare.compare_skeletons(_inspect(), _inspect(scale=100.0))
    assert any("x100" in i["message"] for i in result["issues"])


def test_missing_extra_leaf_and_case_rename():
    cand = _inspect(extra=[("foot_l_end", "foot_l", (10, 5, 10))], drop=("thigh_l",), rename={"pelvis": "Pelvis"})
    result = compare.compare_skeletons(_inspect(), cand)
    messages = " ".join(i["message"] for i in result["issues"])
    assert "missing" in messages and "leaf" in messages and "renamed" in messages
    assert result["renamed"] == {"pelvis": "Pelvis"}


def test_motion_difference_detected():
    def sample(offset):
        return {
            "frames": [0, 1, 2],
            "joints": {"foot_l": {"kind": "bone", "p": [[0, 0, 0], [0, offset, 0], [0, 0, 0]]}},
        }

    assert compare.compare_motion(sample(0), sample(0))["issues"] == []
    assert compare.compare_motion(sample(0), sample(5))["issues"][0]["severity"] == "problem"


def test_header_binary(tmp_path):
    def prop(name, kind, value):
        strings = [name, kind, "", ""]
        out = b"".join(b"S" + struct.pack("<I", len(s)) + s.encode() for s in strings)
        return out + (b"D" + struct.pack("<d", value) if isinstance(value, float) else b"I" + struct.pack("<i", value))

    blob = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400)
    blob += prop("UpAxis", "int", 1) + prop("UnitScaleFactor", "double", 100.0) + prop("TimeMode", "enum", 11)
    path = tmp_path / "a.fbx"
    path.write_bytes(blob)
    info = fbx_header.read(str(path))
    assert info["version"] == 7400 and info["unit"] == "m" and info["up"] == "+Y" and info["fps"] == 24.0


def test_header_differences():
    issues = compare.compare_headers({"unit": "cm", "fps": 30.0}, {"unit": "m", "fps": 30.0})
    assert len(issues) == 1 and issues[0]["severity"] == "problem"
