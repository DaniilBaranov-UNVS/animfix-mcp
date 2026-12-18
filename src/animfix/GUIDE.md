animfix drives a running Cascadeur (2026.2+) through its built-in script server, and headless
Blender for FBX work, to fix and author game animations for Unreal and Unity.

Rules:
- Start with cascadeur_status. If not connected, call cascadeur_launch.
- Cascadeur units are centimetres, Y-up. Frames start at 0. Clip reports use Z-up.
- Before writing cascadeur_python code, look the API up with cascadeur_api_search /
  cascadeur_api_class. Bundled example commands show working patterns.
- Read cascadeur_handbook (topics: rig, keys, editing, render, selection, tools, workflows, locomotion, engines, api) before
  the first edit in a session.
- Pose edits: cascadeur_controllers -> cascadeur_move / cascadeur_rotate (controllers, not joints) ->
  cascadeur_interpolation. Custom code in cascadeur_python must use `_modify(ds, label, fn)` so
  it is one undo step. Native calls often fail silently: check cascadeur_log.
- cascadeur_action calls menu actions on the current selection and selected interval (set
  both with cascadeur_select); they return nothing. Select, call, then measure.
- Save a copy before risky edits (cascadeur_save with a new path); cascadeur_undo rolls back.
- cascadeur_render frames the character itself (view, focus) and takes 5-30 s; measure with
  clip_check and cascadeur_sample, look with the render.

Measure, fix, measure:
1. clip_check on the clip (source='cascadeur' or an FBX path). Read `issues` first.
2. Fix one thing, run clip_check again and compare the same metric. Keep the fix only if it
   improved and nothing else got worse.
3. In-place locomotion: `feet.treadmill_speed_cm_s` is the speed the game must move the
   character. If the game speed is fixed, pass target_speed_cm_s and use play_rate_for_target.

Round trip to the engine:
1. Keep the engine's original FBX as the reference.
2. After export from Cascadeur, run fbx_compare(reference, exported). Fix every `problem`
   (units, x100 scale, missing/renamed bones, motion changes) before importing to the engine.
3. fbx_convert cleans an FBX in Blender (remove leaf bones, rename bones, presets ue/unity)
   and verifies the result against the source automatically.

Game projects:
- clips_audit(folder) finds the worst clips in a Unity Assets folder or a folder of exports.
- Unity: fix the FBX, then asset_replace. Unreal: unreal_animations -> unreal_export -> fix ->
  unreal_import (new asset first, project closed).
- Locomotion: feet_fix_in_place for in-place cycles (never View.FixFoot directly),
  cascadeur_travel to convert in place <-> travelling, cascadeur_loop_close for seams,
  locomotion_set to compare the phase and speed of a set of cycles.
