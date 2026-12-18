"""In-app runtime for Cascadeur.

This file is NOT imported by the MCP server. Its source is sent to Cascadeur's
built-in script server (``POST /run``) and executed on Cascadeur's main thread,
with ``csc`` in the globals. The client then calls one public function by name
with keyword parameters and reads back ``_result`` as JSON.

Keep it self-contained: only the standard library and ``csc``.
"""

import math
import os
import re

# ---------------------------------------------------------------------------
# Context and value helpers
# ---------------------------------------------------------------------------


def _ctx():
    app = csc.app.get_application()
    if app is None:
        raise RuntimeError("Cascadeur application is not initialized")
    view = app.get_scene_manager().current_scene()
    if view is None:
        raise RuntimeError("No scene is open in Cascadeur")
    return app, view, view.domain_scene()


def _flat(value):
    if hasattr(value, "tolist"):
        value = value.tolist()
    out = []
    for item in value:
        if isinstance(item, (list, tuple)):
            out.extend(item)
        else:
            out.append(item)
    return out


def _vec(value):
    if value is None:
        return None
    if hasattr(value, "x") and callable(value.x):
        return [float(value.x()), float(value.y()), float(value.z())]
    return [float(x) for x in _flat(value)]


def _quat(value):
    if value is None:
        return None
    q = value.to_quaternion() if hasattr(value, "to_quaternion") else value
    if all(callable(getattr(q, a, None)) for a in "wxyz"):
        return [float(getattr(q, a)()) for a in "wxyz"]
    return [float(x) for x in _flat(q)]


def _plain(value, depth=0):
    """Best-effort conversion of native values to JSON-able data."""
    if depth > 8:
        return repr(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v, depth + 1) for v in value]
    if hasattr(value, "to_quaternion") or all(callable(getattr(value, a, None)) for a in "wxyz"):
        return {"wxyz": _quat(value)}
    if hasattr(value, "tolist"):
        return _plain(value.tolist(), depth + 1)
    if hasattr(value, "name") and isinstance(value.name, str):
        return value.name
    return repr(value)


def _fps(view):
    # Cascadeur 2026.2 keeps the timeline FPS in scene settings (Scene/Fps).
    try:
        value = float(view.get_setting_handler().get_float_value("Scene", "Fps"))
        if 0.0 < value < 1000.0:
            return value
    except Exception:
        pass
    return None


def _frames(ds):
    """Clip length. The data size can be longer (it also covers the visible timeline range)."""
    keyed = int(ds.layers_viewer().frames_count())
    return keyed if keyed > 1 else int(ds.data_viewer().get_animation_size())


def _all_objects(ds):
    mv = ds.model_viewer()
    for obj in mv.get_objects():
        yield obj, mv.get_object_name(obj), mv.get_object_type_name(obj)


def _resolve(ds, ident, prefer_types=None):
    """Find one object by id string or exact name. Raises if ambiguous."""
    matches = [(o, n, t) for o, n, t in _all_objects(ds) if str(o) == ident or n == ident]
    if not matches:
        raise ValueError(f"No object named or with id {ident!r}")
    if len(matches) > 1 and prefer_types:
        for wanted in prefer_types:
            typed = [m for m in matches if m[2] == wanted]
            if len(typed) == 1:
                return typed[0]
    if len(matches) > 1:
        options = [{"id": str(o), "name": n, "type": t} for o, n, t in matches[:10]]
        raise ValueError(f"{ident!r} matches {len(matches)} objects; pass an id: {options}")
    return matches[0]


def _transform_ref(ds, obj, channel):
    bv = ds.behaviour_viewer()
    transform = bv.get_behaviour_by_name(obj, "Transform")
    if transform.is_null():
        return None
    ref = bv.get_behaviour_data(transform, channel)
    return None if ref.is_null() else ref


def _read(dv, ref, frame):
    try:
        return dv.get_data_value(ref, frame)
    except Exception:
        return dv.get_data_value(ref)


def _last_frame_points(ds):
    last = int(ds.layers_viewer().frames_count()) - 1
    dv = ds.data_viewer()
    out = {}
    for obj, name in _points(ds):
        ref = _transform_ref(ds, obj, "global_position")
        if ref is not None:
            out[name] = (ref, _vec(_read(dv, ref, last)))
    return last, out


def _stash_last_frame(ds, label):
    """Cascadeur's undo does not bring back data on the last frame of the clip. Remember the
    controllers there before each edit so undo_repair can put them back."""
    try:
        last, points = _last_frame_points(ds)
    except Exception:
        return
    stack = getattr(csc, "_animfix_last_frames", None) or []
    stack.append({"label": label, "last": last, "points": {n: v for n, (_ref, v) in points.items()}})
    csc._animfix_last_frames = stack[-30:]


def undo_repair(label):
    """After Scene.Undo of an animfix edit: restore the last frame if the undo left it changed."""
    import numpy as np

    _, _, ds = _ctx()
    stack = getattr(csc, "_animfix_last_frames", None) or []
    index = next((i for i in range(len(stack) - 1, -1, -1) if stack[i]["label"] == label), None)
    if index is None:
        return {"repaired": 0, "note": "No record for this edit"}
    entry = stack.pop(index)
    last, current = _last_frame_points(ds)
    if last != entry["last"]:
        return {"repaired": 0, "note": "The clip length changed"}
    todo = {
        name: (ref, entry["points"][name])
        for name, (ref, value) in current.items()
        if name in entry["points"] and math.dist(value, entry["points"][name]) > 1e-3
    }
    if not todo:
        return {"repaired": 0}

    def apply(model, _update_editor, updater):
        de = model.data_editor()
        for ref, value in todo.values():
            de.set_data_value(ref, last, np.array(value, dtype=np.float32).reshape(3, 1))
        updater.run_update({ref for ref, _value in todo.values()}, last)
        updater.generate_update()

    ds.modify_update("animfix: repair last frame", apply)
    return {"repaired": len(todo), "frame": last}


def _modify(ds, label, callback):
    """Run an undoable edit and fail loudly if Cascadeur rejected it."""
    errors = []

    def apply(model, _update_editor, updater):
        try:
            callback(model, updater)
        except Exception as error:  # Cascadeur swallows callback errors
            errors.append(f"{type(error).__name__}: {error}")
            raise

    _stash_last_frame(ds, label)
    accepted = ds.modify_update(label, apply)
    if errors:
        raise RuntimeError(f"{label} failed: {errors[0]}")
    if accepted is False:
        raise RuntimeError(f"{label} was rejected by Cascadeur (see the event log)")
    return True


# ---------------------------------------------------------------------------
# Public functions (called by name from the MCP server)
# ---------------------------------------------------------------------------


def status():
    app = csc.app.get_application()
    view = app.get_scene_manager().current_scene() if app else None
    result = {"application": app is not None, "scene_open": view is not None}
    if view is not None:
        ds = view.domain_scene()
        result.update(
            scene_name=view.name(),
            scene_path=view.get_path_name(),
            frames=_frames(ds),
            current_frame=ds.get_current_frame(),
            fps=_fps(view),
        )
        try:
            result["export_available"] = bool(app.is_export_available())
        except Exception:
            result["export_available"] = None
    return result


def scene_info(names_for_types=("Joint",), limit=400):
    _, view, ds = _ctx()
    counts = {}
    named = {}
    for _obj, name, typ in _all_objects(ds):
        counts[typ] = counts.get(typ, 0) + 1
        if typ in names_for_types and len(named.setdefault(typ, [])) < limit:
            named[typ].append(name)
    bounds = view.animation_boundary()
    layers = ds.layers_viewer()
    return {
        "scene_name": view.name(),
        "scene_path": view.get_path_name(),
        "frames": _frames(ds),
        "current_frame": ds.get_current_frame(),
        "fps": _fps(view),
        "playback_range": [bounds.first_frame, bounds.last_frame],
        "object_counts": counts,
        "names": named,
        "track_count": len(list(layers.all_layer_ids())),
    }


def find_objects(pattern=None, types=None, limit=200):
    _, _, ds = _ctx()
    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    out = []
    for obj, name, typ in _all_objects(ds):
        if rx and not rx.search(name):
            continue
        if types and typ not in types:
            continue
        out.append({"id": str(obj), "name": name, "type": typ})
        if len(out) >= limit:
            break
    return out


def sample(objects, start=None, end=None, step=1, rotations=False, prefer_types=("Joint",)):
    """Global positions (and optionally rotations) of objects over a frame range."""
    _, view, ds = _ctx()
    dv = ds.data_viewer()
    count = _frames(ds)
    first = 0 if start is None else max(0, int(start))
    last = count - 1 if end is None else min(count - 1, int(end))
    frames = list(range(first, last + 1, max(1, int(step))))
    out = {"fps": _fps(view), "frames": frames, "units": "cm", "up_axis": "y", "objects": {}}
    for ident in objects:
        obj, name, typ = _resolve(ds, ident, prefer_types)
        pos_ref = _transform_ref(ds, obj, "global_position")
        if pos_ref is None:
            raise ValueError(f"{name} has no global_position")
        entry = {"id": str(obj), "type": typ, "position": [_vec(_read(dv, pos_ref, f)) for f in frames]}
        if rotations:
            rot_ref = _transform_ref(ds, obj, "global_rotation")
            if rot_ref is not None:
                entry["rotation_wxyz"] = [_quat(_read(dv, rot_ref, f)) for f in frames]
        out["objects"][name] = entry
    return out


def _parent_name(ds, obj):
    bv = ds.behaviour_viewer()
    basic = bv.get_behaviour_by_name(obj, "Basic")
    if basic.is_null():
        return None
    parent = bv.get_behaviour_object(basic, "parent")
    return None if parent.is_null() else ds.model_viewer().get_object_name(parent)


def skeleton_sample(start=0, end=None, rotations=True, types=("Joint",)):
    """World motion of every joint (cm, Y-up) with parent names, for a frame range."""
    _, view, ds = _ctx()
    dv = ds.data_viewer()
    count = _frames(ds)
    last = count - 1 if end is None else min(count - 1, int(end))
    frames = list(range(max(0, int(start)), last + 1))
    joints = {}
    for obj, name, typ in _all_objects(ds):
        if typ not in types:
            continue
        pos_ref = _transform_ref(ds, obj, "global_position")
        if pos_ref is None:
            continue
        entry = {"parent": _parent_name(ds, obj), "p": [_vec(_read(dv, pos_ref, f)) for f in frames]}
        if rotations:
            rot_ref = _transform_ref(ds, obj, "global_rotation")
            if rot_ref is not None:
                entry["q"] = [_quat(_read(dv, rot_ref, f)) for f in frames]
        joints[name] = entry
    return {"fps": _fps(view), "frames": frames, "total_frames": count, "joints": joints}


def tracks(pattern=None, limit=200):
    _, _, ds = _ctx()
    viewer = ds.layers_viewer()
    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    out = []
    for ident in viewer.all_layer_ids():
        header = viewer.header(ident)
        if rx and not rx.search(header.name):
            continue
        layer = viewer.layer(ident)
        item = {"id": str(ident), "name": header.name}
        try:
            item["locked"] = bool(layer.is_locked)
            item["keys"] = list(layer.key_frame_indices())
            item["objects"] = len(list(layer.obj_ids))
        except Exception:
            item["folder"] = True
        out.append(item)
        if len(out) >= limit:
            break
    return out


def set_frame(frame):
    _, _, ds = _ctx()
    ds.set_current_frame(int(frame))
    return {"current_frame": ds.get_current_frame()}


def call_action(action):
    app = csc.app.get_application()
    app.get_action_manager().call_action(action)
    return {"called": action}


def _fbx_loader(app, view, up_axis="Y", binary=True, bake=True):
    from csc import fbx

    loader = app.get_tools_manager().get_tool("FbxSceneLoader").get_fbx_loader(view)
    settings = fbx.FbxSettings()
    settings.mode = fbx.FbxSettingsMode.Binary if binary else fbx.FbxSettingsMode.Ascii
    settings.up_axis = getattr(fbx.FbxSettingsAxis, up_axis)
    settings.bake_animation = bool(bake)
    settings.apply_euler_filter = True
    loader.set_settings(settings)
    return loader


FBX_IMPORT = {
    "scene": "import_scene",
    "model": "import_model",
    "animation": "import_animation",
    "animation_to_selected_objects": "import_animation_to_selected_objects",
    "animation_to_selected_frames": "import_animation_to_selected_frames",
}

FBX_EXPORT = {
    "all": "export_all_objects",
    "model": "export_model",
    "joints": "export_joints",
    "joints_selected": "export_joints_selected",
    "joints_selected_frames": "export_joints_selected_frames",
    "scene_selected": "export_scene_selected",
    "scene_selected_frames": "export_scene_selected_frames",
}


def fbx_import(path, mode="scene", new_scene=False):
    """Import an FBX into the current scene, or (new_scene) into a fresh scene tab."""
    if not os.path.isfile(path):
        raise ValueError(f"FBX file not found: {path}")
    app, view, _ = _ctx()
    if new_scene:
        manager = app.get_scene_manager()
        view = manager.create_application_scene()
        manager.set_current_scene(view)
    method = FBX_IMPORT[mode]
    getattr(_fbx_loader(app, view), method)(path.replace("\\", "/"))
    return {"path": path, "mode": mode, "method": method, "new_scene": bool(new_scene)}


def fbx_export(path, mode="all", up_axis="Y", binary=True, bake=True):
    app, view, _ = _ctx()
    try:
        if not app.is_export_available():
            raise RuntimeError("FBX export is not available for this Cascadeur license")
    except AttributeError:
        pass
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    method = FBX_EXPORT[mode]
    getattr(_fbx_loader(app, view, up_axis, binary, bake), method)(path.replace("\\", "/"))
    return {"path": path, "mode": mode, "method": method, "exists": os.path.exists(path)}


_VIEWS = {
    # (forward, side, up) weights of the camera direction from the character
    "front": (1.0, 0.0, 0.15),
    "back": (-1.0, 0.0, 0.15),
    "left": (0.0, 1.0, 0.15),
    "right": (0.0, -1.0, 0.15),
    "three_quarter": (0.75, 0.6, 0.3),
    "top": (0.05, 0.0, 1.0),
}


def _joint_positions(ds, frame, names=None):
    dv = ds.data_viewer()
    wanted = set(names) if names else None
    out = {}
    for obj, name, typ in _all_objects(ds):
        if typ != "Joint" or (wanted is not None and name not in wanted):
            continue
        ref = _transform_ref(ds, obj, "global_position")
        if ref is not None:
            out[name] = _vec(_read(dv, ref, frame))
    return out


def _facing(points):
    """Character forward and side axes (Y-up) from the hips; world +Z/+X when unknown."""
    left = next((p for n, p in points.items() if re.search(r"(thigh|upleg|hip).*_l$|^l_.*(thigh|hip)", n, re.I)), None)
    right = next((p for n, p in points.items() if re.search(r"(thigh|upleg|hip).*_r$|^r_.*(thigh|hip)", n, re.I)), None)
    if left and right:
        side = [left[0] - right[0], 0.0, left[2] - right[2]]
        length = math.hypot(side[0], side[2])
        if length > 1e-3:
            side = [side[0] / length, 0.0, side[2] / length]
            forward = [-side[2], 0.0, side[0]]  # side x up; checked on a render of the Backflip sample
            return forward, side
    return [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]


def frame_camera(frame=None, focus=None, view="three_quarter", margin=1.22, aspect=4 / 3, clear_selection=True):
    """Aim the active viewport camera at the character (or the focus joints) at a frame.

    The distance is fitted to the joints projected on the screen, so the body fills the frame.
    The selection is cleared so gizmos and trajectories do not cover the character.
    """
    import numpy as np

    app, view_scene, ds = _ctx()
    if view not in _VIEWS:
        raise ValueError(f"view must be one of {sorted(_VIEWS)}")
    if frame is not None:
        ds.set_current_frame(int(frame))
    frame = ds.get_current_frame()
    every = _joint_positions(ds, frame)
    if not every:
        raise RuntimeError("No joints to frame")
    points = every
    if focus:
        wanted = set()
        for ident in focus:
            rx = re.compile(ident, re.IGNORECASE)
            wanted.update(n for n in every if n == ident or rx.search(n))
        points = {n: every[n] for n in wanted}
        if not points:
            raise ValueError(f"No joints match {focus}")
    lo = [min(p[i] for p in points.values()) for i in range(3)]
    hi = [max(p[i] for p in points.values()) for i in range(3)]
    center = [(x + y) / 2 for x, y in zip(lo, hi, strict=False)]
    forward, side = _facing(every)
    wf, ws, wu = _VIEWS[view]
    d = [wf * forward[i] + ws * side[i] for i in range(3)]
    d[1] += wu
    n = math.sqrt(sum(v * v for v in d))
    d = [v / n for v in d]
    # Screen basis: right = up x d, up' = d x right.
    up = [0.0, 1.0, 0.0] if abs(d[1]) < 0.95 else [0.0, 0.0, 1.0]
    right = [up[1] * d[2] - up[2] * d[1], up[2] * d[0] - up[0] * d[2], up[0] * d[1] - up[1] * d[0]]
    rn = math.sqrt(sum(v * v for v in right))
    right = [v / rn for v in right]
    up2 = [d[1] * right[2] - d[2] * right[1], d[2] * right[0] - d[0] * right[2], d[0] * right[1] - d[1] * right[0]]
    rel = [[p[i] - center[i] for i in range(3)] for p in points.values()]
    half_w = 15.0 + max(abs(sum(r[i] * right[i] for i in range(3))) for r in rel)  # + mesh thickness around the bones
    half_h = 15.0 + max(abs(sum(r[i] * up2[i] for i in range(3))) for r in rel)
    depth = max(sum(r[i] * d[i] for i in range(3)) for r in rel)  # nearest point to the camera
    try:
        fov = float(app.get_setting_manager().get_float_value("VIEWPORT/FOV")) or 30.0
    except Exception:
        fov = 30.0
    tan_v = math.tan(math.radians(fov) / 2)
    distance = margin * max(half_h / tan_v, half_w / (tan_v * aspect)) + max(depth, 0.0)
    position = [center[i] + d[i] * distance for i in range(3)]
    viewport = view_scene.active_viewport().domain_viewport()
    cam = viewport.camera_struct()
    cam.target = np.array(center, dtype=np.float32).reshape(3, 1)
    cam.position = np.array(position, dtype=np.float32).reshape(3, 1)
    cam.type = csc.view.CameraType.PERSPECTIVE
    viewport.set_camera_struct(cam)
    if clear_selection:

        def unselect(_model, _update, _scene, session):
            session.take_selector().select(set(), csc.model.ObjectId.null())

        ds.modify_with_session("animfix: clear selection for render", unselect)
    return {
        "frame": frame,
        "view": view,
        "target": [round(v, 1) for v in center],
        "distance_cm": round(distance, 1),
        "joints_framed": len(points),
    }


def render_image(path, width=960, height=540):
    """Queue a render of the active viewport. The file appears asynchronously."""
    app, view, _ds = _ctx()
    if os.path.exists(path):
        os.remove(path)
    params = csc.tools.RenderParameters()
    params.width, params.height = int(width), int(height)
    app.get_tools_manager().get_tool("RenderToFile").take_image(view, params, path)
    return {"path": path, "queued": True}


def render_begin(frame, view="three_quarter", focus=None, margin=1.22, aspect=4 / 3, clean=True):
    """Aim the camera and (clean=True) switch the viewport to View mode, which hides the rig
    controllers. Returns the previous mode for render_end."""
    _, scene_view, _ds = _ctx()
    out = frame_camera(frame=frame, focus=focus, view=view, margin=margin, aspect=aspect)
    viewport = scene_view.active_viewport().domain_viewport()
    out["mode"] = viewport.mode_visualizers().name
    if clean:
        viewport.set_mode_visualizers(csc.view.ViewportMode.View)
    return out


def render_step(path, frame=None, width=640, height=480, follow=None):
    """Go to `frame` and queue a capture to `path`. The capture runs after this call returns, so
    it shows the frame set here; two captures in one call would show the same frame."""
    app, scene_view, ds = _ctx()
    if frame is not None:
        if follow:
            frame_camera(frame=int(frame), aspect=width / float(height), **follow)
        else:
            ds.set_current_frame(int(frame))
    if os.path.exists(path):
        os.remove(path)
    params = csc.tools.RenderParameters()
    params.width, params.height = int(width), int(height)
    app.get_tools_manager().get_tool("RenderToFile").take_image(scene_view, params, path)
    return {"path": path, "frame": ds.get_current_frame()}


def render_end(mode=None):
    _, scene_view, _ds = _ctx()
    if mode:
        scene_view.active_viewport().domain_viewport().set_mode_visualizers(getattr(csc.view.ViewportMode, mode))
    return {"mode": mode}


# ---------------------------------------------------------------------------
# Rig: an imported FBX is a bare skeleton; editing tools need Cascadeur's rig on it
# ---------------------------------------------------------------------------

_RIG_HINTS = [
    (r"^mixamorig:", "Mixamo_Namespace_Template_New"),
    (r"^(LeftUpLeg|RightUpLeg|LeftToeBase)$", "Mixamo_No_Namespace_Template_New"),
    (r"^spine_0[45]$", "UE5"),
    (r"^(thigh_l|calf_l|upperarm_l)$", "UE4_New"),
    (r"^CC_Base_", "CC3_char"),
]


def rig_info(folder):
    """Is there a rig, which templates exist, and which one fits the skeleton by bone names."""
    _, _, ds = _ctx()
    templates = sorted(f[: -len(".qrigcasc")] for f in os.listdir(folder) if f.endswith(".qrigcasc"))
    joints = [name for _obj, name, typ in _all_objects(ds) if typ == "Joint"]
    guess = None
    for pattern, template in _RIG_HINTS:
        if template in templates and any(re.search(pattern, j) for j in joints):
            guess = template
            break
    return {
        "has_rig": bool(_points(ds)),
        "joints": len(joints),
        "suggested_template": guess,
        "templates": templates,
        "folder": folder.replace("\\", "/"),
    }


def rig_step(step, template_path=None):
    """One step of building a rig from a Quick Rigging template: on | create | off. Each step
    must be its own call: Cascadeur finishes the previous one between idle events."""
    app, view, ds = _ctx()
    if step == "on":
        import rig_mode.on as rm_on

        rm_on.run_raw(ds, [0.0, 0.5, 0.0])
    elif step == "create":
        if not template_path or not os.path.isfile(template_path):
            raise ValueError(f"Template not found: {template_path}")
        tool = app.get_tools_manager().get_tool("RiggingToolWindowTool").editor(view)
        tool.create_from_qrt_by_fileName(template_path.replace("\\", "/"))
    elif step == "off":
        import rig_mode.off as rm_off

        rm_off.run(ds, True)
    else:
        raise ValueError("step must be on, create or off")
    return {"step": step}


def open_scene(path):
    """Open a .casc scene in a new tab; it becomes the current scene."""
    if not os.path.isfile(path):
        raise ValueError(f"Scene not found: {path}")
    app = csc.app.get_application()
    ok = app.get_data_source_manager().load_scene(path.replace("\\", "/"))
    return {"loaded": bool(ok), "path": path}


def save_scene(path=None):
    _, view, _ = _ctx()
    target = path or view.get_path_name()
    if not target:
        raise ValueError("Scene has no path yet; pass path")
    view.save(target)
    return {"path": target}


def keys_set(tracks_or_objects, frames, mode="insert"):
    """Insert or delete keys on tracks (by track name/id or object name)."""
    _, _, ds = _ctx()
    viewer = ds.layers_viewer()
    ids = []
    for ident in tracks_or_objects:
        found = None
        for lid in viewer.all_layer_ids():
            if str(lid) == ident or viewer.header(lid).name == ident:
                found = lid
                break
        if found is None:
            obj, _, _ = _resolve(ds, ident)
            found = viewer.layer_id_by_obj_id_or_null(obj)
            if found is None or (hasattr(found, "is_null") and found.is_null()):
                raise ValueError(f"No track for {ident!r}")
        ids.append(found)
    positions = sorted({int(f) for f in frames})

    def apply(model, updater):
        editor = model.layers_editor()
        for lid in ids:
            for frame in positions:
                if mode == "insert":
                    editor.set_fixed_interpolation_or_key_if_need(lid, frame, True)
                else:
                    editor.unset_section(frame, lid)
        editor.normalize_sections(ds)
        model.fit_animation_size_by_layers()
        updater.generate_update()

    _modify(ds, "animfix: insert keys" if mode == "insert" else "animfix: delete keys", apply)
    return {
        "mode": mode,
        "frames": positions,
        "keys_after": {str(lid): list(viewer.layer(lid).key_frame_indices()) for lid in ids},
    }


# ---------------------------------------------------------------------------
# Rig controllers, selection and pose edits
# ---------------------------------------------------------------------------

_POINT_RX = re.compile(r"_(Main|Direction|Additional|Self\d*)Point")


def _prop(value):
    """Some csc members are properties in one build and methods in another."""
    return value() if callable(value) else value


def _layer_by_name(lv, ident):
    for lid in lv.all_layer_ids():
        if str(lid) == ident or lv.header(lid).name == ident:
            return lid
    return None


def _track_of(lv, obj):
    lid = lv.layer_id_by_obj_id_or_null(obj)
    if lid is None or (hasattr(lid, "is_null") and lid.is_null()):
        return None
    return lid


def _points(ds):
    return [(o, n) for o, n, t in _all_objects(ds) if t == "Point"]


def _targets(ds, idents):
    """Resolve names to Point controllers: a Point name, a track name (all its points) or a joint
    name (its MainPoint, e.g. foot_l -> foot_MainPoint_l)."""
    lv = ds.layers_viewer()
    points = _points(ds)
    by_name = {n: o for o, n in points}
    out = {}
    for ident in idents:
        if ident in by_name:
            out[ident] = by_name[ident]
            continue
        lid = _layer_by_name(lv, ident)
        if lid is not None:
            owned = set(_prop(lv.layer(lid).obj_ids))
            found = {n: o for o, n in points if o in owned}
            if found:
                out.update(found)
                continue
        base, _, side = ident.rpartition("_") if re.search(r"_[lr]$", ident) else (ident, "", "")
        guess = f"{base}_MainPoint_{side}" if side else f"{ident}_MainPoint"
        if guess in by_name:
            out[guess] = by_name[guess]
            continue
        raise ValueError(f"{ident!r} is not a Point controller, a track with points or a joint with a MainPoint")
    return out


def controllers(pattern=None):
    """Rig control points grouped by timeline track; these are what animators move."""
    _, _, ds = _ctx()
    lv = ds.layers_viewer()
    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    tracks_out = {}
    for obj, name in _points(ds):
        if rx and not rx.search(name):
            continue
        lid = _track_of(lv, obj)
        track = lv.header(lid).name if lid is not None else "(no track)"
        tracks_out.setdefault(track, []).append(name)
    keys = {}
    for lid in lv.all_layer_ids():
        name = lv.header(lid).name
        if name in tracks_out:
            frames = list(lv.layer(lid).key_frame_indices())
            keys[name] = frames if len(frames) <= 40 else {"count": len(frames), "first": frames[:20]}
    return {"tracks": tracks_out, "keys": keys}


def select(objects=None, tracks=None, start=None, end=None):
    """Select objects in the viewport and a frame interval on the timeline (for menu actions)."""
    _, _, ds = _ctx()
    lv = ds.layers_viewer()
    obj_ids = [_resolve(ds, ident)[0] for ident in objects or []]
    layer_ids = [lid for lid in (_layer_by_name(lv, t) for t in tracks or []) if lid is not None]
    if tracks and len(layer_ids) != len(tracks):
        raise ValueError(f"Unknown track in {tracks}")
    if not layer_ids:
        for lid in (_track_of(lv, o) for o in obj_ids):
            if lid is not None and all(str(lid) != str(x) for x in layer_ids):
                layer_ids.append(lid)
    if not layer_ids:
        layer_ids = list(lv.all_layer_ids())
    first = 0 if start is None else int(start)
    last = _frames(ds) - 1 if end is None else int(end)

    def apply(_model, _update, _scene, session):
        if objects is not None:
            ids = set(obj_ids)
            session.take_selector().select(ids, obj_ids[0] if obj_ids else csc.model.ObjectId.null())
        session.take_layers_selector().set_full_selection_by_parts(layer_ids, first, last)

    ds.modify_with_session("animfix: select", apply)
    return {"objects": len(obj_ids), "tracks": [lv.header(lid).name for lid in layer_ids], "frames": [first, last]}


def _ramp(frames, falloff):
    """Weight per frame: 1 on the given frames, cosine ease to 0 over `falloff` frames outside."""
    core = sorted({int(f) for f in frames})
    weights = {f: 1.0 for f in core}
    if falloff > 0:
        for f in core:
            for d in range(1, falloff + 1):
                w = 0.5 - 0.5 * math.cos(math.pi * (falloff + 1 - d) / (falloff + 1))
                for g in (f - d, f + d):
                    if g not in core:
                        weights[g] = max(weights.get(g, 0.0), w)
    return weights


def move_points(targets, frames=None, offset=None, position=None, falloff=0, per_frame=None):
    """Move Point controllers at frames and key them. Vectors are Cascadeur world cm (Y-up).

    offset: one vector for all frames, eased to 0 over `falloff` extra frames on each side.
    per_frame: {frame: vector} offsets, e.g. a different lift on every frame.
    position: absolute point for a single controller.
    """
    import numpy as np

    _, _, ds = _ctx()
    if sum(x is not None for x in (offset, position, per_frame)) != 1:
        raise ValueError("Pass exactly one of offset, position or per_frame")
    if per_frame is not None:
        per_frame = {int(f): [float(v) for v in vec] for f, vec in per_frame.items()}
        frames, falloff = list(per_frame), 0
    if not frames:
        raise ValueError("No frames given")
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    points = _targets(ds, targets)
    if position is not None and len(points) != 1:
        raise ValueError("position needs exactly one controller; use offset for several")
    total = _frames(ds)
    weights = {f: w for f, w in _ramp(frames, int(falloff)).items() if 0 <= f < total}
    refs, layers = {}, set()
    for name, obj in points.items():
        ref = _transform_ref(ds, obj, "global_position")
        if ref is None:
            raise ValueError(f"{name} has no global_position")
        refs[name] = ref
        lid = _track_of(lv, obj)
        if lid is not None:
            layers.add(lid)
    before = {n: {f: _vec(_read(dv, r, f)) for f in weights} for n, r in refs.items()}

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        for frame in sorted(weights):
            for lid in layers:
                le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
        for frame, w in sorted(weights.items()):
            for name, ref in refs.items():
                old = before[name][frame]
                if position is not None:
                    new = [float(v) for v in position]
                else:
                    vec = per_frame[frame] if per_frame is not None else offset
                    new = [old[i] + w * float(vec[i]) for i in range(3)]
                de.set_data_value(ref, frame, np.array(new, dtype=np.float32).reshape(3, 1))
            updater.run_update(set(refs.values()), frame)
        updater.generate_update()

    _modify(ds, "animfix: move controllers", apply)
    dv = ds.data_viewer()
    moved = {}
    for name, ref in refs.items():
        deltas = [
            max(abs(a - b) for a, b in zip(_vec(_read(dv, ref, f)), before[name][f], strict=False)) for f in weights
        ]
        moved[name] = round(max(deltas), 2)
    return {"frames": sorted(weights), "controllers": moved}


# ---------------------------------------------------------------------------
# Polish: smooth, amplify, overlap (work on Point controllers, relative to the body)
# ---------------------------------------------------------------------------


def _polish_series(op, points, reference=None, amount=1.0, delay=0.0, loop=False, ease=2):
    """New positions for one controller over a frame range.

    points / reference: [[x, y, z], ...] per frame; the edit is done on points - reference, so
    the body's own travel and bounce are left alone.
    smooth: binomial blur, `amount` passes (each pass looks one frame to each side).
    amplify: scale the motion around its average by `amount` (1.2 = 20% bigger arcs).
    overlap: play the motion `delay` frames later (follow-through); fractions are allowed.
    Without loop the first and last `ease` frames blend back to the original, so the ends of
    the range do not pop.
    """
    count = len(points)
    if count < 3:
        return [list(p) for p in points]
    ref = reference or [[0.0, 0.0, 0.0]] * count
    rel = [[points[f][i] - ref[f][i] for i in range(3)] for f in range(count)]
    period = count - 1 if loop else count  # a loop repeats its first frame at the end

    def at(series, index):
        if loop:
            return series[int(index) % period]
        return series[min(max(int(index), 0), count - 1)]

    if op == "smooth":
        out = rel
        for _ in range(max(1, int(round(amount)))):
            out = [
                [0.25 * at(out, f - 1)[i] + 0.5 * at(out, f)[i] + 0.25 * at(out, f + 1)[i] for i in range(3)]
                for f in range(count)
            ]
    elif op == "amplify":
        span = rel[:period]
        mean = [sum(p[i] for p in span) / len(span) for i in range(3)]
        out = [[mean[i] + (p[i] - mean[i]) * float(amount) for i in range(3)] for p in rel]
    elif op == "overlap":
        out = []
        for f in range(count):
            t = f - float(delay)
            lo = math.floor(t)
            frac = t - lo
            a, b = at(rel, lo), at(rel, lo + 1)
            out.append([a[i] + (b[i] - a[i]) * frac for i in range(3)])
    else:
        raise ValueError("op must be smooth, amplify or overlap")
    if loop:
        out[-1] = list(out[0])
    result = []
    for f in range(count):
        weight = 1.0
        if not loop and ease > 0:
            edge = min(f, count - 1 - f)
            if edge < ease:
                weight = 0.5 - 0.5 * math.cos(math.pi * edge / float(ease))
        result.append([ref[f][i] + rel[f][i] + (out[f][i] - rel[f][i]) * weight for i in range(3)])
    return result


def polish(op, targets, start=None, end=None, amount=1.0, delay=1.0, relative_to="auto", loop=False, every_frame=False):
    """Smooth, amplify or delay the motion of controllers over start..end.

    targets: Point names, track names or joint names (see controllers). relative_to: a Point
    the motion is measured from ('auto' = the pelvis/hips/root MainPoint, None = world).
    Only the existing keys of the tracks are rewritten (every_frame=True keys each frame).
    """
    import numpy as np

    _, _, ds = _ctx()
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    total = _frames(ds)
    first = 0 if start is None else max(0, int(start))
    last = total - 1 if end is None else min(total - 1, int(end))
    if last - first < 2:
        raise ValueError("The range needs at least 3 frames")
    points = _targets(ds, targets)
    by_name = {n: o for o, n in _points(ds)}
    ref_name = relative_to
    if relative_to == "auto":
        ref_name = next((n for n in by_name if re.search(r"(pelvis|hips|root).*MainPoint", n, re.I)), None)
    frames = list(range(first, last + 1))
    reference = None
    if ref_name:
        if ref_name not in by_name:
            raise ValueError(f"No Point named {ref_name!r}")
        ref_ref = _transform_ref(ds, by_name[ref_name], "global_position")
        reference = [_vec(_read(dv, ref_ref, f)) for f in frames]
        points.pop(ref_name, None)
    if not points:
        raise ValueError("Nothing to polish: the only target is the reference point")
    refs, layers, keyed = {}, {}, set()
    for name, obj in points.items():
        ref = _transform_ref(ds, obj, "global_position")
        if ref is None:
            continue
        refs[name] = ref
        lid = _track_of(lv, obj)
        if lid is not None:
            layers[str(lid)] = lid
            keyed.update(k for k in lv.layer(lid).key_frame_indices() if first <= k <= last)
    edit = frames if every_frame else sorted(keyed)
    if len(edit) < 3:
        raise ValueError("Fewer than 3 keys in the range: pass every_frame=True or key the range first")
    plan, changed = {}, {}
    for name, ref in refs.items():
        series = [_vec(_read(dv, ref, f)) for f in frames]
        new = _polish_series(op, series, reference, amount=amount, delay=delay, loop=loop)
        plan[name] = {f: new[f - first] for f in edit}
        changed[name] = round(max(math.dist(new[f - first], series[f - first]) for f in edit), 2)

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        if every_frame:
            for frame in edit:
                for lid in layers.values():
                    le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
        for frame in edit:
            for name, ref in refs.items():
                de.set_data_value(ref, frame, np.array(plan[name][frame], dtype=np.float32).reshape(3, 1))
            updater.run_update(set(refs.values()), frame)
        updater.generate_update()

    _modify(ds, f"animfix: {op}", apply)
    top = dict(sorted(changed.items(), key=lambda kv: -kv[1])[:8])
    return {
        "op": op,
        "frames": [first, last],
        "keys_edited": len(edit),
        "controllers": len(refs),
        "relative_to": ref_name,
        "largest_change_cm": top,
    }


def travel(cm_per_frame, direction="add", start=None, end=None):
    """Slide the whole character along the ground linearly in time (all Point controllers).

    cm_per_frame: [x, y] on the ground in clip_check axes (Z-up), as `feet.travel_cm_per_frame`.
    add turns an in-place clip into a travelling one; remove does the opposite.
    """
    import numpy as np

    _, _, ds = _ctx()
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    sign = {"add": 1.0, "remove": -1.0}.get(direction)
    if sign is None:
        raise ValueError("direction must be add or remove")
    # clip_check (x, y, z-up) -> Cascadeur (x, y-up, z): X = x, Z = -y
    step = (sign * float(cm_per_frame[0]), 0.0, -sign * float(cm_per_frame[1]))
    first = 0 if start is None else int(start)
    last = _frames(ds) - 1 if end is None else int(end)
    refs, layers = {}, {}
    for obj, name in _points(ds):
        ref = _transform_ref(ds, obj, "global_position")
        if ref is None:
            continue
        refs[name] = ref
        lid = _track_of(lv, obj)
        if lid is not None:
            layers[str(lid)] = lid
    if not refs:
        raise RuntimeError("No Point controllers in the scene")
    frames = list(range(first, last + 1))
    before = {n: [_vec(_read(dv, r, f)) for f in frames] for n, r in refs.items()}

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        for frame in frames:
            for lid in layers.values():
                le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
        for i, frame in enumerate(frames):
            k = frame - first
            for name, ref in refs.items():
                old = before[name][i]
                new = [old[0] + step[0] * k, old[1], old[2] + step[2] * k]
                de.set_data_value(ref, frame, np.array(new, dtype=np.float32).reshape(3, 1))
            updater.run_update(set(refs.values()), frame)
        updater.generate_update()

    _modify(ds, f"animfix: {direction} travel", apply)
    total = math.hypot(step[0], step[2]) * (last - first)
    return {"direction": direction, "frames": [first, last], "controllers": len(refs), "distance_cm": round(total, 1)}


def loop_close(blend=4, travel_cm_per_frame=None, start=None, end=None):
    """Make the last frame of [start, end] repeat the first one (plus travel for a travelling
    clip), spreading the difference over the last `blend` frames. For cycles whose last frame
    duplicates the first."""
    import numpy as np

    _, _, ds = _ctx()
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    first = 0 if start is None else int(start)
    last = _frames(ds) - 1 if end is None else int(end)
    blend = max(1, min(int(blend), last - first))
    tv = travel_cm_per_frame or [0.0, 0.0]
    shift = (float(tv[0]) * (last - first), 0.0, -float(tv[1]) * (last - first))
    refs, layers = {}, {}
    for obj, name in _points(ds):
        ref = _transform_ref(ds, obj, "global_position")
        if ref is None:
            continue
        refs[name] = ref
        lid = _track_of(lv, obj)
        if lid is not None:
            layers[str(lid)] = lid
    frames = list(range(last - blend + 1, last + 1))
    plan, worst = {}, (0.0, None)
    for name, ref in refs.items():
        a, b = _vec(_read(dv, ref, first)), _vec(_read(dv, ref, last))
        delta = [a[i] + shift[i] - b[i] for i in range(3)]
        gap = math.sqrt(sum(v * v for v in delta))
        worst = max(worst, (gap, name))
        rows = {}
        for k, frame in enumerate(frames, start=1):
            w = 0.5 - 0.5 * math.cos(math.pi * k / blend)
            old = _vec(_read(dv, ref, frame))
            rows[frame] = [old[i] + w * delta[i] for i in range(3)]
        plan[name] = rows
    if worst[0] < 0.05:
        return {"seam_before_cm": round(worst[0], 3), "note": "The loop is already closed"}

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        for frame in frames:
            for lid in layers.values():
                le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
        for frame in frames:
            for name, ref in refs.items():
                de.set_data_value(ref, frame, np.array(plan[name][frame], dtype=np.float32).reshape(3, 1))
            updater.run_update(set(refs.values()), frame)
        updater.generate_update()

    _modify(ds, "animfix: close loop", apply)
    dv = ds.data_viewer()
    after = 0.0
    for ref in refs.values():
        a, b = _vec(_read(dv, ref, first)), _vec(_read(dv, ref, last))
        after = max(after, math.sqrt(sum((a[i] + shift[i] - b[i]) ** 2 for i in range(3))))
    return {
        "seam_before_cm": round(worst[0], 2),
        "worst_controller": worst[1],
        "seam_after_cm": round(after, 2),
        "frames_changed": [frames[0], frames[-1]],
    }


# ---------------------------------------------------------------------------
# Timeline: insert / delete frames, retime, copy and mirror poses
# ---------------------------------------------------------------------------


def _blend_value(a, b, t):
    """Value between two frames: floats and float arrays are blended, the rest is stepped."""
    try:
        import numpy as np

        if isinstance(a, float) and isinstance(b, float):
            return a + (b - a) * t
        if isinstance(a, np.ndarray) and a.dtype.kind == "f" and a.shape == b.shape:
            return (a + (b - a) * t).astype(a.dtype)
    except Exception:
        pass
    return a if t < 0.5 else b


def _key_frames(ds, frames):
    """Key every animated track at the given frames so the pose there survives a timeline edit."""
    lv = ds.layers_viewer()
    total = lv.frames_count()
    frames = sorted({int(f) for f in frames if 0 <= int(f) < total})
    layers = [lid for lid in lv.all_layer_ids() if _prop(lv.layer(lid).obj_ids)]
    todo = [(lid, f) for lid in layers for f in frames if not lv.layer(lid).is_key(f)]
    if not todo:
        return 0

    def apply(model, updater):
        le = model.layers_editor()
        for lid, f in todo:
            le.set_fixed_interpolation_or_key_if_need(lid, f, True)
        updater.generate_update()

    _modify(ds, "animfix: key boundaries", apply)
    return len(todo)


def _timeline_capture(ds):
    """Everything a timeline edit can change: keys with their settings and all animated data."""
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    count = lv.frames_count()
    layers = []
    for lid in lv.all_layer_ids():
        layer = lv.layer(lid)
        sections = {int(k): layer.find_section(k) for k in layer.key_frame_indices()}
        data = []
        for obj in _prop(layer.obj_ids):
            for did in dv.get_all_data_id(obj):
                if dv.get_data(did).mode == csc.model.DataMode.Static:
                    continue
                try:
                    data.append((did, [dv.get_data_value(did, f) for f in range(count)]))
                except Exception:
                    continue
        layers.append((lid, sections, data))
    return {"count": count, "layers": layers}


def _timeline_apply(ds, label, layout, first_changed=0, reinterpolate=True):
    """Make the timeline match a captured or computed layout."""
    lv = ds.layers_viewer()
    new_count = layout["count"]
    point_refs = {_transform_ref(ds, obj, "global_position") for obj, _name in _points(ds)} - {None}
    current = {str(lid): sorted(lv.layer(lid).key_frame_indices()) for lid in lv.all_layer_ids()}

    def structure(model, updater):
        le = model.layers_editor()
        for lid, sections, _data in layout["layers"]:
            for k in current.get(str(lid), []):
                if k != 0 and k not in sections:
                    le.unset_section(k, lid)
            for n in sorted(sections):
                le.set_section(sections[n], n, lid)
        le.normalize_sections(ds)
        model.fit_animation_size_by_layers()
        # A key that used to sit right before the next one has a one-frame STEP interval; once
        # they move apart it must interpolate, or the gap holds the pose.
        for lid, n, kind in layout.get("interpolation", []):

            def keep(section, kind=kind):
                section.interval.interpolation = kind

            le.change_section(n, lid, keep)
        updater.generate_update()

    def values(model, updater):
        de = model.data_editor()
        limit = min(new_count, ds.data_viewer().get_animation_size())
        for _lid, _sections, data in layout["layers"]:
            for did, frames in data:
                for n in range(first_changed, limit):
                    de.set_data_value(did, n, frames[n])
        # Sections can be placed before their data arrives; run the update on every key again
        # so the in-betweens are computed from the final key poses.
        if reinterpolate:
            for n in sorted({n for _lid, sections, _data in layout["layers"] for n in sections}):
                if n < limit:
                    updater.run_update(point_refs, n)
        updater.generate_update()

    _modify(ds, label, structure)
    _modify(ds, label + " (values)", values)


def _timeline_remap(label, forward, source, new_count, unstep=None):
    """Move keys and data along the timeline.

    forward(old_key) -> new frame or None (dropped); source[n] -> old (float) frame shown at new
    frame n. Every layer keeps its keys, interpolation and key settings. The state before the
    edit is kept for timeline_restore (Cascadeur's own undo loses the last frame when the clip
    length changes).
    """
    _, view, ds = _ctx()
    before = _timeline_capture(ds)
    old_count = before["count"]
    first_changed = next((n for n in range(new_count) if n >= old_count or source[n] != n), new_count)
    layers = []
    for lid, sections, data in before["layers"]:
        keys = sorted(sections)
        moved = {}
        for k in keys:
            n = forward(k)
            if n is not None and (n not in moved or k == keys[-1]):
                moved[int(n)] = k
        local = list(source)
        for n, k in moved.items():
            if n < new_count:
                local[n] = k
        new_data = []
        for did, frames in data:
            out = []
            for n in range(new_count):
                t = min(max(local[n], 0.0), old_count - 1.0)
                lo = int(math.floor(t))
                hi = min(lo + 1, old_count - 1)
                out.append(frames[lo] if t == lo else _blend_value(frames[lo], frames[hi], t - lo))
            new_data.append((did, out))
        layers.append((lid, {n: sections[k] for n, k in moved.items()}, new_data))
    fixes = []
    if unstep is not None:
        step = csc.layers.layer.Interpolation.STEP
        for lid, sections, _data in before["layers"]:
            keys = sorted(sections)
            if unstep in sections and sections[unstep].interval.interpolation == step:
                earlier = [k for k in keys if k < unstep and sections[k].interval.interpolation != step]
                later = [k for k in keys if k > unstep and sections[k].interval.interpolation != step]
                source_key = earlier[-1] if earlier else (later[0] if later else None)
                if source_key is not None:
                    fixes.append((lid, unstep, sections[source_key].interval.interpolation))
    _timeline_apply(ds, label, {"count": new_count, "layers": layers, "interpolation": fixes}, first_changed)
    csc._animfix_timeline_backup = {"scene": view.name(), "label": label, "layout": before}
    return {
        "frames_before": old_count,
        "frames_after": ds.layers_viewer().frames_count(),
        "undo": "timeline_restore (Cascadeur's own undo is not reliable after a length change)",
    }


def timeline_restore():
    """Put the timeline back as it was before the last insert / delete / retime in this scene."""
    _, view, ds = _ctx()
    backup = getattr(csc, "_animfix_timeline_backup", None)
    if not backup or backup["scene"] != view.name():
        raise RuntimeError("No timeline backup for this scene")
    _timeline_apply(ds, "animfix: restore timeline", backup["layout"], reinterpolate=False)
    csc._animfix_timeline_backup = None
    return {"restored": backup["label"], "frames": ds.layers_viewer().frames_count()}


def timeline_insert(frame, count=1):
    """Insert `count` frames before `frame`: everything from `frame` on moves later, the gap is
    filled by the interpolation between the neighbouring keys."""
    _, _, ds = _ctx()
    total, frame, count = _frames(ds), int(frame), int(count)
    if count < 1 or not 1 <= frame <= total - 1:
        raise ValueError(f"frame must be 1..{total - 1} and count >= 1")
    _key_frames(ds, [frame - 1, frame])
    source = []
    for n in range(total + count):
        if n < frame:
            source.append(float(n))
        elif n < frame + count:
            source.append(frame - 1 + (n - frame + 1) / (count + 1.0))
        else:
            source.append(float(n - count))
    out = _timeline_remap(
        "animfix: insert frames", lambda k: k if k < frame else k + count, source, total + count, unstep=frame - 1
    )
    out.update({"inserted": [frame, frame + count - 1]})
    return out


def timeline_delete(start, end):
    """Delete frames start..end; later frames move earlier."""
    _, _, ds = _ctx()
    total, start, end = _frames(ds), int(start), int(end)
    if not 0 <= start <= end < total or end - start + 1 >= total - 1:
        raise ValueError(f"Range must be inside 0..{total - 1} and leave at least 2 frames")
    cut = end - start + 1
    _key_frames(ds, [start - 1, end + 1])

    def forward(k):
        if k < start:
            return k
        return None if k <= end else k - cut

    source = [float(n if n < start else n + cut) for n in range(total - cut)]
    out = _timeline_remap("animfix: delete frames", forward, source, total - cut)
    out.update({"deleted": [start, end]})
    return out


def timeline_retime(start, end, new_length):
    """Stretch or squeeze start..end to `new_length` frames (keys keep their order and settings);
    later frames shift. Faster = fewer frames, slower = more."""
    _, _, ds = _ctx()
    total, start, end, new_length = _frames(ds), int(start), int(end), int(new_length)
    old_length = end - start
    if not 0 <= start < end < total or new_length < 1:
        raise ValueError(f"Range must be inside 0..{total - 1}, new_length >= 1")
    shift = new_length - old_length
    _key_frames(ds, [start, end])

    def forward(k):
        if k <= start:
            return k
        if k >= end:
            return k + shift
        return start + max(1, min(new_length - 1, int(round((k - start) * new_length / float(old_length)))))

    source = []
    for n in range(total + shift):
        if n <= start:
            source.append(float(n))
        elif n >= start + new_length:
            source.append(float(n - shift))
        else:
            source.append(start + (n - start) * old_length / float(new_length))
    out = _timeline_remap("animfix: retime", forward, source, total + shift)
    out.update({"range_before": [start, end], "range_after": [start, start + new_length]})
    return out


def cycle_shift(shift):
    """Rotate an in-place loop in time: frame `shift` becomes frame 0 (the last frame keeps
    repeating the first). Use it to make every cycle of a set start on the same foot."""
    _, view, ds = _ctx()
    total = _frames(ds)
    period = total - 1
    shift = int(shift) % period
    if shift == 0:
        return {"shift": 0, "note": "Nothing to do"}
    _key_frames(ds, [shift])
    before = _timeline_capture(ds)
    layers = []
    for lid, sections, data in before["layers"]:
        moved = {}
        for k in sorted(sections):
            if k == period:
                continue  # the closing key is rebuilt from the new first frame
            moved[(k - shift) % period] = sections[k]
        if shift in sections:
            moved[period] = sections[period] if period in sections else sections[shift]
        new_data = [(did, [frames[(n + shift) % period] for n in range(total)]) for did, frames in data]
        layers.append((lid, moved, new_data))
    _timeline_apply(ds, "animfix: shift cycle", {"count": total, "layers": layers})
    csc._animfix_timeline_backup = {"scene": view.name(), "label": "animfix: shift cycle", "layout": before}
    return {"shift": shift, "frames": total, "undo": "timeline_restore"}


def batch(steps):
    """Run several runtime functions in one round trip: [{"call": name, "args": {...}}, ...].
    Stops at the first error and reports which step failed."""
    results = []
    for index, step in enumerate(steps):
        fn = globals().get(step.get("call", ""))
        if fn is None or step["call"].startswith("_") or not callable(fn):
            raise ValueError(f"Step {index}: unknown function {step.get('call')!r}")
        try:
            results.append(fn(**(step.get("args") or {})))
        except Exception as error:
            raise RuntimeError(f"Step {index} ({step['call']}) failed after {index} step(s): {error}") from error
    return results


def _layers_for(ds, tracks):
    lv = ds.layers_viewer()
    if not tracks:
        return [lid for lid in lv.all_layer_ids() if _prop(lv.layer(lid).obj_ids)]
    out = []
    for name in tracks:
        lid = _layer_by_name(lv, name)
        if lid is None:
            raise ValueError(f"No track named {name!r}")
        out.append(lid)
    return out


def copy_pose(source_frame, target_frames, tracks=None):
    """Copy the pose of `source_frame` to each target frame and key it there (whole character,
    or only the named tracks)."""
    _, _, ds = _ctx()
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    total, source_frame = _frames(ds), int(source_frame)
    targets = [int(f) for f in ([target_frames] if isinstance(target_frames, (int, float)) else target_frames)]
    if any(not 0 <= f < total for f in [*targets, source_frame]):
        raise ValueError(f"Frames must be inside 0..{total - 1}")
    layers = _layers_for(ds, tracks)
    data = []
    for lid in layers:
        for obj in _prop(lv.layer(lid).obj_ids):
            for did in dv.get_all_data_id(obj):
                if dv.get_data(did).mode != csc.model.DataMode.Static:
                    try:
                        data.append((did, dv.get_data_value(did, source_frame)))
                    except Exception:
                        pass

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        for frame in targets:
            for lid in layers:
                le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
            for did, value in data:
                de.set_data_value(did, frame, value)
        updater.generate_update()

    _modify(ds, "animfix: copy pose", apply)
    return {"from": source_frame, "to": targets, "tracks": len(layers), "values": len(data)}


def mirror(start=None, end=None, tracks=None):
    """Mirror the pose left <-> right on one frame, or the whole interval start..end, with
    Cascadeur's Mirror tool (uses the mirror plane of the rig)."""
    app, view, ds = _ctx()
    lv = ds.layers_viewer()
    first = ds.get_current_frame() if start is None else int(start)
    last = first if end is None else int(end)
    layers = _layers_for(ds, tracks)
    ids = set()
    for lid in layers:
        ids.update(_prop(lv.layer(lid).obj_ids))
    if last > first:  # the interval mirror works on the selected interval
        select(objects=[], tracks=[lv.layer(lid).header.name for lid in layers], start=first, end=last)
    ds.set_current_frame(first)
    core = app.get_tools_manager().get_tool("MirrorTool").editor(view).core()
    # The tool's default plane is not always the character's: build it from the hips.
    joints = _joint_positions(ds, first)
    _forward, side = _facing(joints)
    hips = [p for n, p in joints.items() if re.search(r"thigh|upleg|hip", n, re.I)]
    centre = [sum(p[i] for p in hips) / len(hips) for i in range(3)] if hips else [0.0, 0.0, 0.0]
    # The tool ignores a tilted plane: snap the normal to the nearest world axis.
    side = [1.0, 0.0, 0.0] if abs(side[0]) >= abs(side[2]) else [0.0, 0.0, 1.0]
    core.set_plane(csc.math.Plane([float(v) for v in side], [float(v) for v in centre]))
    if first == last:
        core.mirror_frame(ids)
    else:
        core.mirror_interval(ids)
    return {
        "frames": [first, last],
        "tracks": len(layers),
        "objects": len(ids),
        "plane_normal": [round(v, 2) for v in side],
    }


def _rotate(vec, axis, angle):
    """Rodrigues rotation of vec around a unit axis by angle (radians)."""
    c, s = math.cos(angle), math.sin(angle)
    kx, ky, kz = axis
    dot = kx * vec[0] + ky * vec[1] + kz * vec[2]
    cross = [ky * vec[2] - kz * vec[1], kz * vec[0] - kx * vec[2], kx * vec[1] - ky * vec[0]]
    return [vec[i] * c + cross[i] * s + axis[i] * dot * (1 - c) for i in range(3)]


def _axis(ds, frame, axis, every=None):
    if isinstance(axis, str):
        if axis in ("side", "forward"):
            forward, side = _facing(every if every is not None else _joint_positions(ds, frame))
            vec = side if axis == "side" else forward
        else:
            vec = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "up": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}.get(axis)
            if vec is None:
                raise ValueError("axis must be x|y|z|up|side|forward or a vector")
    else:
        vec = [float(v) for v in axis]
    n = math.sqrt(sum(v * v for v in vec))
    if n < 1e-6:
        raise ValueError("axis has zero length")
    return [v / n for v in vec]


def _pivot_ref(ds, pivot):
    obj, _, _ = _resolve(ds, pivot, ("Joint", "Point"))
    ref = _transform_ref(ds, obj, "global_position")
    if ref is None:
        raise ValueError(f"{pivot} has no global_position")
    return obj, ref


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def rotate_points(
    targets,
    pivot,
    axis="bend",
    frames=None,
    angle_deg=None,
    per_frame=None,
    falloff=0,
    above_floor=None,
    clearance=1.0,
    hold=None,
):
    """Rotate controllers around a pivot (joint or point) and key them. Distances to the pivot
    stay the same, so bone lengths survive (unlike moving a foot straight up).

    axis: bend (default: the joint's bending plane, through the pivot's parent joint, the pivot and
    the targets; the way a knee or elbow folds), x|y|z|up, side|forward (from the hips), or a vector.
    angle_deg + frames (eased over `falloff` frames), or per_frame {frame: degrees}.
    above_floor: floor height (Y, cm); then angle_deg is the largest allowed angle and each frame
    gets the smallest angle in that direction that lifts all targets `clearance` cm above it.
    Without angle_deg both directions up to 150 degrees are tried and the smaller fix wins.
    hold: tracks/points keyed unchanged on the same frames (e.g. the knee stays where it is).
    """
    import numpy as np

    _, _, ds = _ctx()
    lv, dv = ds.layers_viewer(), ds.data_viewer()
    points = _targets(ds, targets)
    held = _targets(ds, hold) if hold else {}
    total = _frames(ds)
    if per_frame is not None:
        angles = {int(f): float(a) for f, a in per_frame.items()}
    elif above_floor is not None and frames:
        angles = {int(f): 0.0 for f in frames}  # solved per frame below
    else:
        if angle_deg is None or not frames:
            raise ValueError("Pass per_frame, or angle_deg with frames, or above_floor with frames")
        angles = {f: w * float(angle_deg) for f, w in _ramp(frames, int(falloff)).items()}
    angles = {f: a for f, a in angles.items() if 0 <= f < total}
    pivot_obj, pivot_ref = _pivot_ref(ds, pivot)
    refs = {}
    for name, obj in {**points, **held}.items():
        ref = _transform_ref(ds, obj, "global_position")
        if ref is None:
            raise ValueError(f"{name} has no global_position")
        refs[name] = ref
    layers = {}
    for obj in list(points.values()) + list(held.values()):
        lid = _track_of(lv, obj)
        if lid is not None:
            layers[str(lid)] = lid
    before = {n: {f: _vec(_read(dv, r, f)) for f in angles} for n, r in refs.items()}
    pivots = {f: _vec(_read(dv, pivot_ref, f)) for f in angles}
    if axis == "bend":
        parent = _parent_name(ds, pivot_obj)
        if parent is None:
            raise ValueError(f"{pivot} has no parent joint; pass an explicit axis")
        _, parent_ref = _pivot_ref(ds, parent)
        axes = {}
        for f in angles:
            p0 = pivots[f]
            up_dir = [a - b for a, b in zip(_vec(_read(dv, parent_ref, f)), p0, strict=False)]
            centroid = [sum(before[n][f][i] for n in points) / len(points) for i in range(3)]
            down_dir = [centroid[i] - p0[i] for i in range(3)]
            normal = _cross(up_dir, down_dir)
            if math.sqrt(sum(v * v for v in normal)) < 1e-3:  # straight limb: fall back to the hips
                normal = _axis(ds, f, "side")
            axes[f] = _axis(ds, f, normal)
        previous = None
        for f in sorted(axes):  # keep the axis pointing the same way from frame to frame
            if previous is not None and sum(a * b for a, b in zip(axes[f], previous, strict=False)) < 0:
                axes[f] = [-v for v in axes[f]]
            previous = axes[f]
    else:
        axes = {f: _axis(ds, f, axis) for f in angles}

    def place(frame, angle):
        p0, k = pivots[frame], axes[frame]
        out = {}
        for name in points:
            rel = [before[name][frame][i] - p0[i] for i in range(3)]
            rot = _rotate(rel, k, math.radians(angle))
            out[name] = [p0[i] + rot[i] for i in range(3)]
        return out

    failed, worst_jump = [], (0.0, None)
    if above_floor is not None:
        wanted = float(above_floor) + float(clearance)

        def need(frame):
            # A pivot lying on the floor (a knee on the ground) cannot lift its limb above itself.
            return min(wanted, max(float(above_floor), pivots[frame][1] - 0.5))

        def lowest(frame, angle):
            return min(p[1] for p in place(frame, angle).values()) - need(frame)

        def smallest(frame, limit):
            """Smallest |angle| towards `limit` that clears the floor, or None."""
            steps = 60
            for k in range(1, steps + 1):  # coarse scan: the height is not monotonic in the angle
                if lowest(frame, limit * k / steps) >= 0:
                    lo, hi = limit * (k - 1) / steps, limit * k / steps
                    for _ in range(25):
                        mid = (lo + hi) / 2
                        lo, hi = (lo, mid) if lowest(frame, mid) >= 0 else (mid, hi)
                    return hi
            return None

        limits = [float(angle_deg)] if angle_deg is not None else [150.0, -150.0]
        options = {}
        for frame in sorted(angles):
            if lowest(frame, 0.0) >= 0:
                options[frame] = [0.0]
                continue
            found = [x for x in (smallest(frame, lim) for lim in limits) if x is not None]
            if not found:
                failed.append(frame)
                found = [0.0]
            options[frame] = found

        def direction(frame, angle):
            new = place(frame, angle)
            c = [sum(p[i] for p in new.values()) / len(new) - pivots[frame][i] for i in range(3)]
            n = math.sqrt(sum(v * v for v in c)) or 1.0
            return [v / n for v in c]

        def turn(u, v):
            return math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(u, v, strict=False))))))

        # Pick one solution per frame so the limb moves as little as possible between frames
        # (frames outside the range keep their pose, so the ends count too).
        order = sorted(options)
        start_dir = direction(order[0], 0.0)
        end_dir = direction(order[-1], 0.0)
        paths = {a: (turn(start_dir, direction(order[0], a)), [a]) for a in options[order[0]]}
        for prev, frame in zip(order, order[1:], strict=False):
            nxt = {}
            for a in options[frame]:
                d = direction(frame, a)
                nxt[a] = min(
                    ((cost + turn(direction(prev, pa), d), path + [a]) for pa, (cost, path) in paths.items()),
                    key=lambda item: item[0],
                )
            paths = nxt
        _, chosen = min(
            ((cost + turn(direction(order[-1], a), end_dir), path) for a, (cost, path) in paths.items()),
            key=lambda item: item[0],
        )
        angles = dict(zip(order, chosen, strict=False))
        jumps = []
        seq = [(order[0] - 1, None)] + [(f, angles[f]) for f in order] + [(order[-1] + 1, None)]
        for (f0, a0), (f1, a1) in zip(seq, seq[1:], strict=False):
            u = start_dir if a0 is None else direction(f0, a0)
            v = end_dir if a1 is None else direction(f1, a1)
            jumps.append((turn(u, v), f1))
        worst_jump = max(jumps)
        angles = {f: a for f, a in angles.items() if abs(a) > 1e-3}
        if not angles:
            return {"frames": [], "note": "Targets are already above the floor"}

    def apply(model, updater):
        le, de = model.layers_editor(), model.data_editor()
        for frame in sorted(angles):
            for lid in layers.values():
                le.set_fixed_interpolation_or_key_if_need(lid, frame, True)
        for frame, angle in sorted(angles.items()):
            new = place(frame, angle)
            for name in held:
                new[name] = before[name][frame]
            for name, pos in new.items():
                de.set_data_value(refs[name], frame, np.array(pos, dtype=np.float32).reshape(3, 1))
            updater.run_update(set(refs.values()), frame)
        updater.generate_update()

    _modify(ds, "animfix: rotate controllers", apply)
    dv = ds.data_viewer()
    lowest_after = {f: round(min(_vec(_read(dv, refs[n], f))[1] for n in points), 2) for f in angles}
    pivot_drift = max(math.dist(_vec(_read(dv, pivot_ref, f)), pivots[f]) for f in angles)
    return {
        "angles_deg": {f: round(a, 2) for f, a in sorted(angles.items())},
        "not_fixed": failed,
        "largest_turn_between_frames": {"deg": round(worst_jump[0], 1), "at_frame": worst_jump[1]}
        if above_floor is not None
        else None,
        "lowest_target_y": lowest_after,
        "pivot_moved_cm": round(pivot_drift, 2),
    }


_INTERP = {
    "bezier": "BEZIER",
    "low_amplitude_bezier": "LOW_AMPLITUDE_BEZIER",
    "clamped": "CLAMPED_BEZIER",
    "clamped_bezier": "CLAMPED_BEZIER",
    "linear": "LINEAR",
    "step": "STEP",
    "fixed": "FIXED",
}


def set_interpolation(tracks=None, start=None, end=None, interpolation=None, ik_fk=None):
    """Change interpolation and/or IK/FK/GR on every key section in [start, end] of the tracks."""
    _, _, ds = _ctx()
    lv = ds.layers_viewer()
    if tracks:
        ids = [_layer_by_name(lv, t) for t in tracks]
        if any(i is None for i in ids):
            raise ValueError(f"Unknown track in {tracks}")
    else:
        ids = list(lv.all_layer_ids())
    first = 0 if start is None else int(start)
    last = _frames(ds) - 1 if end is None else int(end)
    interp = None
    if interpolation:
        key = _INTERP.get(interpolation.lower())
        if key is None:
            raise ValueError(f"interpolation must be one of {sorted(_INTERP)}")
        interp = getattr(csc.layers.layer.Interpolation, key)
    mode = getattr(csc.layers.layer.IkFk, ik_fk.upper()) if ik_fk else None
    changed = {}

    def apply(model, _update, _scene):
        le = model.layers_editor()
        for lid in ids:
            layer = lv.layer(lid)
            positions = sorted(p for p in _prop(layer.sections) if first <= p <= last)
            if not positions or positions[0] > first:
                positions.insert(0, layer.actual_section_pos(first))

            def edit(section):
                if interp is not None:
                    section.interval.interpolation = interp
                if mode is not None:
                    section.interval.common.ik_fk = mode

            for pos in positions:
                le.change_section(pos, lid, edit)
            changed[lv.header(lid).name] = positions

    ds.modify("animfix: interpolation", apply)
    lv = ds.layers_viewer()
    result = {"interpolation": interpolation, "ik_fk": ik_fk, "tracks": {}}
    for lid in ids:
        name = lv.header(lid).name
        sections = _prop(lv.layer(lid).sections)
        kept = []
        for pos in changed.get(name, []):
            sec = sections.get(pos)
            if sec is None:
                continue
            if (interp is not None and sec.interval.interpolation != interp) or (
                mode is not None and sec.interval.common.ik_fk != mode
            ):
                kept.append(pos)
        result["tracks"][name] = {"changed": len(changed.get(name, [])) - len(kept), "unchanged": kept}
    return result


def api_dir(path):
    """List attribute names of a dotted csc path, e.g. 'csc.layers.Editor'."""
    target = csc
    for part in path.split(".")[1:]:
        target = getattr(target, part)
    return sorted(name for name in dir(target) if not name.startswith("__"))
