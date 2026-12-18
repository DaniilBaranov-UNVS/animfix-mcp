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


try:
    result.update({"list": do_list, "export": do_export, "import": do_import}[request["command"]]())
    result["ok"] = True
except Exception as error:  # the commandlet swallows tracebacks; put them in the result
    import traceback

    result["error"] = f"{type(error).__name__}: {error}"
    result["traceback"] = traceback.format_exc()[-1500:]

with open(request["result_path"], "w", encoding="utf-8") as handle:
    json.dump(result, handle)
