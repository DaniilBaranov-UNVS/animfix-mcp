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
    return int(ds.data_viewer().get_animation_size())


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


def _modify(ds, label, callback):
    """Run an undoable edit and fail loudly if Cascadeur rejected it."""
    errors = []

    def apply(model, _update_editor, updater):
        try:
            callback(model, updater)
        except Exception as error:  # Cascadeur swallows callback errors
            errors.append(f"{type(error).__name__}: {error}")
            raise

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


def fbx_import(path, mode="scene"):
    if not os.path.isfile(path):
        raise ValueError(f"FBX file not found: {path}")
    app, view, _ = _ctx()
    method = FBX_IMPORT[mode]
    getattr(_fbx_loader(app, view), method)(path.replace("\\", "/"))
    return {"path": path, "mode": mode, "method": method}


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


def render_image(path, width=960, height=540, frame=None):
    """Queue a render of the viewport. The file appears asynchronously."""
    app, view, ds = _ctx()
    if frame is not None:
        ds.set_current_frame(int(frame))
    if os.path.exists(path):
        os.remove(path)
    params = csc.tools.RenderParameters()
    params.width, params.height = int(width), int(height)
    app.get_tools_manager().get_tool("RenderToFile").take_image(view, params, path)
    return {"path": path, "queued": True}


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
