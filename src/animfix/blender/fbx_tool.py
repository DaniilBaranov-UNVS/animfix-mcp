"""Runs inside Blender (headless). Not imported by the MCP server.

    blender -b --factory-startup --python fbx_tool.py -- request.json

request.json: {"command": "inspect" | "sample" | "convert", "input": <file>, "result": <json path>, ...}

A "joint" is an armature bone, an armature object, or an empty in the node hierarchy
(skeletons exported from 3ds Max often arrive as empties). Positions are world space in
centimetres, Z-up (Blender's frame after FBX import).
"""

import json
import math
import os
import re
import sys
import traceback

import bpy

CM = 100.0
NODE_TYPES = {"EMPTY", "ARMATURE"}


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load(path, options=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".fbx":
        bpy.ops.import_scene.fbx(
            filepath=path,
            automatic_bone_orientation=bool((options or {}).get("automatic_bone_orientation", False)),
            ignore_leaf_bones=False,
        )
    elif ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=path)
    else:
        raise ValueError(f"Unsupported file type: {ext}")


def animated_range():
    first, last = None, None
    for obj in bpy.context.scene.objects:
        action = obj.animation_data.action if obj.animation_data else None
        if action is None:
            continue
        start, end = action.frame_range
        first = start if first is None else min(first, start)
        last = end if last is None else max(last, end)
    if first is None:
        frame = bpy.context.scene.frame_start
        return frame, frame
    return int(round(first)), int(round(last))


def fps():
    render = bpy.context.scene.render
    return render.fps / render.fps_base


# ---------------------------------------------------------------------------
# Joints
# ---------------------------------------------------------------------------


class Joint:
    def __init__(self, name, kind, parent, obj, bone=None):
        self.name, self.kind, self.parent, self.obj, self.bone = name, kind, parent, obj, bone

    def world(self):
        if self.bone is not None:
            return self.obj.matrix_world @ self.obj.pose.bones[self.bone.name].matrix
        return self.obj.matrix_world

    def rest_world(self):
        if self.bone is not None:
            return self.obj.matrix_world @ self.bone.matrix_local
        return self.obj.matrix_world


def collect_joints():
    joints, names = [], set()

    def unique(name):
        candidate, index = name, 1
        while candidate in names:
            index += 1
            candidate = f"{name}#{index}"
        names.add(candidate)
        return candidate

    object_names = {}
    for obj in bpy.context.scene.objects:
        if obj.type in NODE_TYPES:
            object_names[obj.name] = unique(obj.name)
    for obj in bpy.context.scene.objects:
        if obj.type not in NODE_TYPES:
            continue
        parent = obj.parent
        while parent is not None and parent.type not in NODE_TYPES:
            parent = parent.parent
        parent_name = None
        if parent is not None:
            if obj.parent_type == "BONE" and obj.parent_bone and parent.type == "ARMATURE":
                parent_name = obj.parent_bone
            else:
                parent_name = object_names[parent.name]
        kind = "armature" if obj.type == "ARMATURE" else "node"
        joints.append(Joint(object_names[obj.name], kind, parent_name, obj))
        if obj.type == "ARMATURE":
            bone_names = {}
            for bone in obj.data.bones:
                bone_names[bone.name] = unique(bone.name)
            for bone in obj.data.bones:
                bone_parent = bone_names[bone.parent.name] if bone.parent else object_names[obj.name]
                joints.append(Joint(bone_names[bone.name], "bone", bone_parent, obj, bone))
    return joints


def vec(v, scale=CM):
    return [round(v[0] * scale, 4), round(v[1] * scale, 4), round(v[2] * scale, 4)]


def quat(m):
    q = m.to_quaternion().normalized()
    return [round(q.w, 6), round(q.x, 6), round(q.y, 6), round(q.z, 6)]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_inspect(request):
    load(request["input"], request.get("import_options"))
    scene = bpy.context.scene
    first, last = animated_range()
    scene.frame_set(first)
    joints = collect_joints()
    objects = []
    for obj in scene.objects:
        objects.append(
            {
                "name": obj.name,
                "type": obj.type,
                "parent": obj.parent.name if obj.parent else None,
                "location_cm": vec(obj.location),
                "rotation_deg": [round(math.degrees(a), 3) for a in obj.rotation_euler],
                "scale": [round(s, 6) for s in obj.scale],
                "action": obj.animation_data.action.name if obj.animation_data and obj.animation_data.action else None,
            }
        )
    joint_rows = []
    by_name = {j.name: j for j in joints}
    for j in joints:
        head = j.rest_world().translation
        row = {"name": j.name, "kind": j.kind, "parent": j.parent, "rest_cm": vec(head)}
        if j.bone is not None:
            row["deform"] = bool(j.bone.use_deform)
            row["length_cm"] = round(j.bone.length * CM * max(j.obj.scale), 4)
        if j.parent in by_name:
            p = by_name[j.parent].rest_world().translation
            row["offset_cm"] = round((head - p).length * CM, 4)
        joint_rows.append(row)
    children = {j.parent for j in joints}
    result = {
        "file": request["input"],
        "fps": fps(),
        "frame_start": first,
        "frame_end": last,
        "frame_count": last - first + 1,
        "unit_scale_length": scene.unit_settings.scale_length,
        "actions": [{"name": a.name, "range": list(a.frame_range)} for a in bpy.data.actions],
        "objects": objects,
        "mesh_count": sum(1 for o in scene.objects if o.type == "MESH"),
        "joints": joint_rows,
        "roots": [j.name for j in joints if j.parent is None],
        "leaves": [j.name for j in joints if j.name not in children],
    }
    return result


def cmd_sample(request):
    load(request["input"], request.get("import_options"))
    scene = bpy.context.scene
    first, last = animated_range()
    step = max(1, int(request.get("step", 1)))
    wanted = set(request.get("joints") or [])
    joints = [j for j in collect_joints() if not wanted or j.name in wanted]
    frames = list(range(first, last + 1, step))
    data = {j.name: {"parent": j.parent, "kind": j.kind, "p": [], "q": []} for j in joints}
    for frame in frames:
        scene.frame_set(frame)
        for j in joints:
            m = j.world()
            data[j.name]["p"].append(vec(m.translation))
            data[j.name]["q"].append(quat(m))
    return {
        "file": request["input"],
        "fps": fps(),
        "frames": frames,
        "units": "cm",
        "up_axis": "z",
        "joints": data,
    }


PRESETS = {
    # Settings that keep a UE5/Unity skeleton intact on round trip. Verify with fbx_compare.
    "ue": {"apply_scale_options": "FBX_SCALE_NONE", "axis_forward": "-Z", "axis_up": "Y"},
    "unity": {"apply_scale_options": "FBX_SCALE_NONE", "axis_forward": "-Z", "axis_up": "Y"},
    "generic": {"apply_scale_options": "FBX_SCALE_NONE", "axis_forward": "-Z", "axis_up": "Y"},
}


def cmd_convert(request):
    load(request["input"], request.get("import_options"))
    scene = bpy.context.scene
    report = {"removed_bones": [], "renamed": {}, "applied": []}
    pattern = request.get("remove_bones")
    rename = request.get("rename") or {}
    for obj in [o for o in scene.objects if o.type == "ARMATURE"]:
        if rename:
            for bone in obj.data.bones:
                if bone.name in rename:
                    old = bone.name
                    bone.name = rename[old]  # Blender updates the action paths too
                    report["renamed"][old] = bone.name
        if pattern:
            rx = re.compile(pattern)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            for edit_bone in list(obj.data.edit_bones):
                if rx.search(edit_bone.name) and not edit_bone.children:
                    report["removed_bones"].append(edit_bone.name)
                    obj.data.edit_bones.remove(edit_bone)
            bpy.ops.object.mode_set(mode="OBJECT")
    first, last = animated_range()
    scene.frame_start, scene.frame_end = first, last
    preset = dict(PRESETS[request.get("preset", "generic")])
    preset.update(request.get("export_overrides") or {})
    output = request["output"]
    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    settings = dict(
        filepath=output,
        use_selection=False,
        object_types={"ARMATURE", "MESH", "EMPTY"},
        add_leaf_bones=False,
        primary_bone_axis="Y",
        secondary_bone_axis="X",
        use_armature_deform_only=bool(request.get("only_deform", False)),
        armature_nodetype="NULL",
        bake_anim=True,
        bake_anim_use_all_bones=True,
        bake_anim_use_nla_strips=False,
        bake_anim_use_all_actions=False,
        bake_anim_force_startend_keying=True,
        bake_anim_step=1.0,
        bake_anim_simplify_factor=0.0,
        apply_unit_scale=True,
        global_scale=1.0,
    )
    settings.update(preset)
    bpy.ops.export_scene.fbx(**settings)
    preset = {k: v for k, v in settings.items() if k not in ("filepath", "object_types")}
    report.update(output=output, exists=os.path.exists(output), frame_range=[first, last], settings=preset)
    return report


COMMANDS = {"inspect": cmd_inspect, "sample": cmd_sample, "convert": cmd_convert}


def main():
    request_path = sys.argv[sys.argv.index("--") + 1]
    with open(request_path, encoding="utf-8") as handle:
        request = json.load(handle)
    try:
        result = {"ok": True, "data": COMMANDS[request["command"]](request)}
    except Exception as error:
        result = {"ok": False, "error": f"{type(error).__name__}: {error}", "traceback": traceback.format_exc()}
    with open(request["result"], "w", encoding="utf-8") as handle:
        json.dump(result, handle)


main()
