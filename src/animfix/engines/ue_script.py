"""Runs INSIDE Unreal Editor's Python (commandlet). Request and result are JSON files.

Commands: list (anim sequences), export (AnimSequence -> FBX), import (FBX -> AnimSequence on an
existing skeleton). Not imported by the MCP server.
"""

import json
import os

import unreal

request = json.load(open(os.environ["ANIMFIX_UE_REQUEST"], encoding="utf-8"))
result = {"ok": False}


def tag(asset_data, name):
    try:
        value = asset_data.get_tag_value(name)
    except Exception:
        value = None
    return None if value in (None, "") else str(value)


def do_list():
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    flt = unreal.ARFilter(
        class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "AnimSequence")],
        package_paths=[request.get("path") or "/Game"],
        recursive_paths=True,
    )
    needle = (request.get("pattern") or "").lower()
    rows = []
    for data in registry.get_assets(flt):
        path = str(data.package_name)
        if needle and needle not in path.lower():
            continue
        rows.append(
            {
                "asset": path,
                "skeleton": tag(data, "Skeleton"),
                "seconds": tag(data, "SequenceLength"),
                "frames": tag(data, "Number Of Frames") or tag(data, "NumberOfSampledFrames"),
                "root_motion": tag(data, "bEnableRootMotion"),
            }
        )
    rows.sort(key=lambda r: r["asset"])
    limit = int(request.get("limit") or 200)
    return {"count": len(rows), "assets": rows[:limit]}


def do_export():
    done = []
    for item in request["items"]:
        asset = unreal.load_asset(item["asset"])
        if asset is None:
            done.append({"asset": item["asset"], "error": "asset not found"})
            continue
        options = unreal.FbxExportOption()
        options.set_editor_property("ascii", False)
        options.set_editor_property("export_preview_mesh", False)  # crashes without a renderer
        options.set_editor_property("level_of_detail", False)
        options.set_editor_property("collision", False)
        task = unreal.AssetExportTask()
        task.set_editor_property("object", asset)
        task.set_editor_property("filename", item["file"])
        task.set_editor_property("automated", True)
        task.set_editor_property("prompt", False)
        task.set_editor_property("replace_identical", True)
        task.set_editor_property("options", options)
        task.set_editor_property("exporter", unreal.AnimSequenceExporterFBX())
        ok = unreal.Exporter.run_asset_export_task(task)
        skeleton = asset.get_editor_property("skeleton") if hasattr(asset, "get_editor_property") else None
        done.append(
            {
                "asset": item["asset"],
                "file": item["file"],
                "exported": bool(ok) and os.path.exists(item["file"]),
                "skeleton": skeleton.get_path_name() if skeleton else None,
            }
        )
    return {"items": done}


def do_import():
    skeleton = unreal.load_asset(request["skeleton"])
    if skeleton is None:
        raise RuntimeError(f"Skeleton not found: {request['skeleton']}")
    ui = unreal.FbxImportUI()
    ui.set_editor_property("automated_import_should_detect_type", False)
    ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_ANIMATION)
    ui.set_editor_property("original_import_type", unreal.FBXImportType.FBXIT_ANIMATION)
    ui.set_editor_property("import_mesh", False)
    ui.set_editor_property("import_as_skeletal", False)
    ui.set_editor_property("import_animations", True)
    ui.set_editor_property("import_materials", False)
    ui.set_editor_property("import_textures", False)
    ui.set_editor_property("skeleton", skeleton)
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", request["file"])
    task.set_editor_property("destination_path", request["destination_path"])
    task.set_editor_property("destination_name", request["destination_name"])
    task.set_editor_property("automated", True)
    task.set_editor_property("replace_existing", bool(request.get("overwrite", False)))
    task.set_editor_property("save", True)
    task.set_editor_property("options", ui)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    paths = [str(p) for p in task.get_editor_property("imported_object_paths")]
    return {"imported": paths, "count": len(paths)}


TIME_UNIT = getattr(unreal, "MovieSceneTimeUnit", None) or getattr(unreal, "SequenceTimeUnit", None)


def _frame(value):
    return unreal.FrameNumber(int(value))


def _key_transform(binding, keys, fps):
    """keys: [{frame, location [x, y, z] cm, rotation [roll, pitch, yaw] deg}]"""
    track = binding.add_track(unreal.MovieScene3DTransformTrack)
    section = track.add_section()
    section.set_range(0, 1)
    section.set_end_frame_bounded(False)
    section.set_start_frame_bounded(False)
    channels = section.get_all_channels()
    for key in keys:
        values = list(key["location"]) + list(key["rotation"])
        for index, value in enumerate(values):
            channels[index].add_key(
                _frame(key["frame"]), float(value), 0.0, TIME_UNIT.DISPLAY_RATE, unreal.MovieSceneKeyInterpolation.AUTO
            )


def do_sequence():
    """Build a Level Sequence: one character playing clips back to back, one keyed camera."""
    fps = int(request.get("fps") or 30)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    path, name = request["destination_path"], request["destination_name"]
    full = f"{path}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(full):
        if not request.get("overwrite"):
            raise RuntimeError(f"{full} already exists (pass overwrite=True)")
        unreal.EditorAssetLibrary.delete_asset(full)
    sequence = tools.create_asset(name, path, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    sequence.set_display_rate(unreal.FrameRate(fps, 1))
    cursor, clips = 0, []
    for actor in request.get("actors", []):
        mesh = unreal.load_asset(actor["mesh"])
        if mesh is None:
            raise RuntimeError(f"Skeletal mesh not found: {actor['mesh']}")
        binding = sequence.add_spawnable_from_class(unreal.SkeletalMeshActor)
        binding.set_display_name(actor.get("name") or "Character")
        template = binding.get_object_template()
        template.skeletal_mesh_component.set_skeletal_mesh_asset(mesh)
        track = binding.add_track(unreal.MovieSceneSkeletalAnimationTrack)
        start = int(actor.get("start", 0))
        for clip in actor["animations"]:
            anim = unreal.load_asset(clip if isinstance(clip, str) else clip["asset"])
            if anim is None:
                raise RuntimeError(f"Animation not found: {clip}")
            length = int(round(anim.get_play_length() * fps))
            section = track.add_section()
            params = section.get_editor_property("params")
            params.set_editor_property("animation", anim)
            section.set_editor_property("params", params)
            section.set_range(start, start + length)
            clips.append({"animation": anim.get_path_name(), "frames": [start, start + length]})
            start += length
        cursor = max(cursor, start)
        if actor.get("transform"):
            _key_transform(binding, actor["transform"], fps)
    end = int(request.get("length") or cursor or fps * 3)
    camera_keys = request.get("camera")
    focal_set = False
    if camera_keys:
        camera = sequence.add_spawnable_from_class(unreal.CineCameraActor)
        camera.set_display_name("ShotCamera")
        _key_transform(camera, camera_keys, fps)
        focal = request.get("focal_length")
        if focal:
            template = camera.get_object_template()
            component = template.get_cine_camera_component() or template.get_component_by_class(
                unreal.CineCameraComponent
            )
            if component is not None:
                component.set_editor_property("current_focal_length", float(focal))
                focal_set = True
        cut_track = sequence.add_track(unreal.MovieSceneCameraCutTrack)
        cut = cut_track.add_section()
        cut.set_range(0, end)
        cut.set_camera_binding_id(sequence.get_binding_id(camera))
    sequence.set_playback_start(0)
    sequence.set_playback_end(end)
    unreal.EditorAssetLibrary.save_asset(full, only_if_is_dirty=False)
    return {
        "sequence": full,
        "frames": end,
        "fps": fps,
        "clips": clips,
        "camera_keys": len(camera_keys or []),
        "focal_length_set": focal_set,
    }


def do_meshes():
    """Skeletal meshes that use a skeleton (to pick the character for a sequence)."""
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    flt = unreal.ARFilter(
        class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "SkeletalMesh")],
        package_paths=[request.get("path") or "/Game"],
        recursive_paths=True,
    )
    needle = (request.get("skeleton") or "").lower()
    rows = []
    for data in registry.get_assets(flt):
        skeleton = tag(data, "Skeleton") or ""
        if needle and needle not in skeleton.lower():
            continue
        rows.append({"asset": str(data.package_name), "skeleton": skeleton})
    return {"count": len(rows), "meshes": rows[:100]}


try:
    result.update(
        {"list": do_list, "export": do_export, "import": do_import, "sequence": do_sequence, "meshes": do_meshes}[
            request["command"]
        ]()
    )
    result["ok"] = True
except Exception as error:  # the commandlet swallows tracebacks; put them in the result
    import traceback

    result["error"] = f"{type(error).__name__}: {error}"
    result["traceback"] = traceback.format_exc()[-1500:]

with open(request["result_path"], "w", encoding="utf-8") as handle:
    json.dump(result, handle)
