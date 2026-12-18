## rig
How a Cascadeur character is built (verified on the bundled samples, 2026.2).
- Joints are the exported skeleton. You do not animate joints directly: they are solved from
  Point controllers every frame.
- Point controllers are what animators move. Names follow the joint: `foot_MainPoint_l`,
  `toe_DirectionPoint_l`, `hand_AdditionalPoint_r`, `foot_Self0Point_l`. Their animated channel
  is `Transform.global_position` (world cm, Y-up). They have no rotation: orientation comes from
  Main + Direction + Additional points of the same body part.
- Edges between points keep bone lengths. Box controllers (Box mode) carry rotation and are for
  fingers and fine edits. Rigid bodies and Center of Mass are physics objects.
- Timeline tracks group controllers by body part: Pelvis, Torso, Leg_L, Foot_L, Arm_R, Hand_R,
  Head, Fingers_R ... `cascadeur_controllers` lists them with their key frames.
- A creature or custom rig uses the same idea with other names; always list controllers first.

## keys
Keys, sections and interpolation.
- Every track has its own keys. A section starts at a key (or a fixed frame) and holds the
  interpolation to the next key plus IK/FK/GR mode.
- Interpolation: step, linear, bezier, low_amplitude_bezier, clamped (clamped bezier, best for
  contacts and fulcrums: no overshoot), fixed (every frame stores its own pose; edits do not
  spread to neighbours; mocap and baked animation are fixed).
- IK (default) keeps end points where they are and solves the chain. FK: children follow the
  parent's rotation. GR: global rotation, arcs without parent influence.
- `cascadeur_move` keys the affected tracks on every frame it touches. Inside a fixed interval
  this only changes that frame; inside a bezier interval the curve to the neighbours changes too.
- 1-frame sections may refuse an interpolation change; `cascadeur_interpolation` reports them in
  `unchanged`.

## editing
How to change a pose safely (verified).
1. Measure: `clip_check` and `cascadeur_sample` (joints or points). Note the frames.
2. Move controllers, not joints: `cascadeur_move` with a track name (moves all its points
   together), a point name, or a joint name (its MainPoint). Vectors are Cascadeur Y-up cm:
   `[0, 10, 0]` is 10 cm up.
3. Keep bone lengths in mind. A foot moved straight up gets closer to the knee, so the solver
   moves the knee instead (the knee can flip in one frame and `clip_check` reports a pop).
   Use `cascadeur_rotate` to swing a limb around its joint instead: targets = the end part plus
   the orientation point of the bone that turns (Foot_L + calf_AdditionalPoint_l), pivot = the
   joint (calf_l), hold = the joint's own point (calf_MainPoint_l). Verified on the Backflip
   landing: the foot came out of the floor and the knee moved 0.8 cm.
4. Read the rotate result: `pivot_moved_cm` above a few cm means the pose broke a joint limit
   (the solver moved the joint); `largest_turn_between_frames` above ~30 deg is a visible snap.
   If a limb has to pass under the floor between two poses (shin swings from behind the knee to
   in front of it while the knee is on the ground), no rotation fixes it: lift the knee or the
   pelvis on those frames, or re-key the pose.
5. Moving only the end part (Foot_L) keeps the pelvis in place. Moving the leg points too
   (Leg_L) pulls the pelvis.
6. Spread a change: `falloff` eases an offset over extra frames on both sides; `per_frame` gives
   each frame its own vector (e.g. a lift computed from penetration depth).
7. Measure again with the same window. Keep the edit only if the target issue is gone and no new
   pops appeared. `cascadeur_undo` reverts one edit (each tool call is one undo step).
8. Save a copy (`cascadeur_save` with a new path) before a long series of edits.

## polish
The usual job: a rigged character, a clip that works, make it look better.
1. `clip_check` and `cascadeur_preview('before')`. Find what reads badly: stiff arms, dead
   head or tail, a pop, shake, weak anticipation.
2. `cascadeur_polish` on the tracks that need it (verified on the Dracorex walk sample):
   - amplify 1.1-1.4: bigger arcs, more energy. 1.3 on Tail+Head grew the head arc from
     12x17 to 14x21 cm and the legs moved less than 1 cm.
   - overlap 1-3 frames: the part follows the body late (arms, head, tail, weapon, cloth).
   - smooth 1-3 passes: removes shake and softens pops. It also flattens accents, so keep it
     off hits and contacts.
   - loop=True on cycles keeps the seam closed (measured 0.06-0.08 cm after the edit).
   - Only existing keys are rewritten, so the clip keeps its key layout; every_frame=True
     keys each frame of the range (for baked or mocap clips).
   - The motion is measured from the pelvis: do not target planted feet or the pelvis itself.
3. Single accents by hand: `cascadeur_move` / `cascadeur_rotate` with falloff on a few frames
   (push a hit pose further, drop the hips before a jump, tilt the head into a turn).
4. Timing: `cascadeur_timeline` retime to make a hit faster and its recovery slower.
5. `clip_check` again (feet, seam, pops must not get worse), `cascadeur_preview('after',
   compare_with='before')` to show it. One `cascadeur_undo` removes one polish step exactly.
- Several polish steps fit in one `cascadeur_batch` call.
- Subtle changes (under about 10 cm) are hard to see on a contact sheet: judge them by the
  side-by-side mp4 and by numbers from `cascadeur_sample`.
- Mirroring one frame keys it, so the neighbouring in-betweens change too; mirror a whole
  interval for a mirrored clip.
- Cascadeur's undo does not restore the last frame of the clip; `cascadeur_undo` repairs it
  for animfix edits. After a manual Ctrl+Z of an animfix edit check the last frame.

## timeline
`cascadeur_timeline` and `cascadeur_pose` (verified on the Dracorex walk sample).
- insert / delete / retime move the keys of all tracks; key poses stay exact, in-betweens are
  re-interpolated by Cascadeur (expect 1-3 cm of change near the edit, more on fast parts such
  as a tail tip). The frames at the borders of the edit are keyed first so their poses survive.
- Deleting frames from the middle of a fast motion makes a jump: that is the edit, not a bug.
  Check with clip_check (pops) and soften with a retime or a few more deleted frames.
- shift_cycle rotates an in-place loop in time (frame N becomes frame 0). Use it after
  `locomotion_set` shows that clips land the left foot at different phases.
- Undo with op='restore', which rewrites the saved keys exactly. Cascadeur's own undo loses the
  last frame after a change of clip length, and it counts every frame change as an undo step.
- The data size reported by Cascadeur can be longer than the clip (it covers the visible
  timeline range); the tools use the keyed length.
- `cascadeur_pose(op='copy')` copies the whole pose of one frame to others and keys it;
  `op='mirror'` swaps left and right on a frame or an interval (mirror plane through the hips).
- Unity multi-clip FBX: never insert or delete frames, the clip ranges in the .meta would shift.

## render
Looking at the result.
- `cascadeur_render(frame, view, focus)` aims the camera at the skeleton first: view is front,
  back, left, right, three_quarter or top relative to the character's hips; focus zooms on
  joints (names or regexes, e.g. ['calf_l', 'foot_l', 'toe_l']). The selection is cleared so
  gizmos do not cover the body.
- 5-30 s per picture. Use it to confirm what the numbers say (a foot in the floor, a twisted
  knee), not to measure.

## selection
Menu actions work on the selected objects and the selected timeline interval.
- `cascadeur_select(objects, tracks, start, end)` sets both. Without tracks, the tracks of the
  objects are used; without objects, the object selection is kept.
- Then `cascadeur_action(id)`, then measure. Actions return nothing and may fail silently: check
  `cascadeur_log`.

## tools
Built-in tools reached through `cascadeur_action` (ids from `cascadeur_actions`).
- Fulcrum Motion Cleaning (View.FixFoot): removes foot sliding and pops while a foot is planted,
  on the whole clip or the selected interval.
- AutoPhysics (AutoPhysicsTool.*): physically plausible center of mass motion. Turn it on, check
  the ghost, then snap to it. Orange timeline = ballistic (no support), green = supported.
- Animation unbaking (View.Animation unbaking ...): turns baked mocap into keys + interpolation,
  in three steps: auto interpolation keys, adjust keys and interpolations, auto unlock.
- Cycles (Timeline.Create cycle ...): regular, with position + rotation offset (walk/run), with
  position offset only. Track stretching does not work inside cycles.
- Mirror and Copier actions copy poses between sides or frames.
- AutoPosing predicts the full body from a few controllers; it is a viewport mode and overwrites
  poses made outside it, so do not mix it with direct point edits on the same keys.
- Mocap Cleaning and the official MCP need Cascadeur 2026.3.

## workflows
Recipes; measure with `clip_check` after each step.
- Foot sliding in a cycle: in-place clips use `feet.treadmill_speed_cm_s` as the game speed, or
  play_rate_for_target. If the feet still slide against the treadmill, select the clip and run
  Fulcrum Motion Cleaning, then make the contact sections clamped.
- Foot through the floor: `cascadeur_rotate` with above_floor=0 (foot around the knee, see
  editing); for a standing foot that is just too low, `cascadeur_move` per_frame with an ease.
  Check knees for pops afterwards.
- Loop seam: compare the first and last frame (`clip_check` loop), copy the first pose to the
  last frame or create a cycle on the interval.
- Jitter on fixed (mocap) tracks: unbake, or set the noisy interval to bezier/clamped between a
  few keys.
- Transition between two clips: key the end pose of A and the start pose of B, bezier or
  clamped between them, AutoPhysics for the body, then check for pops.
- Export: `cascadeur_fbx_export`, then `fbx_compare` with the engine's original FBX, then
  `fbx_convert` if the engine needs the Blender cleanup.

## locomotion
Walk and run cycles for the main character (verified on the Dracorex walk sample).
- In place vs travelling: games mostly use in-place cycles and move the capsule in code; root
  motion clips carry the travel in the root bone. `clip_check` tells which one a clip is.
- `cascadeur_travel('add')` makes an in-place clip travel at its treadmill speed (or at
  speed_cm_s); `cascadeur_travel('remove')` takes the travel out again. All controllers slide
  linearly in time, poses do not change.
- Foot sliding in an in-place cycle: `feet_fix_in_place` (travel, Fulcrum Motion Cleaning,
  travel back). On the sample: 9.4 / 6.2 cm -> 3.7 / 2.3 cm. Never run View.FixFoot directly on
  an in-place clip: it pins feet in the world and the slide gets worse (6 -> 23 cm).
- If the game speed is fixed, pass speed_cm_s: the feet are cleaned for exactly that speed.
- The cleaning re-times feet near the clip ends, so a seam can appear: `cascadeur_loop_close`
  eases the last frames into the first pose (3.2 cm -> 0 on the sample).
- A set of cycles (walk, jog, run, strafes): `locomotion_set` lists speed, cycle length and the
  phase at which the left foot lands. Blended clips must land the same foot at the same phase;
  fix by shifting the cycle start in Cascadeur or with sync markers in the engine.

## import
- `cascadeur_fbx_import(new_scene=True)` or `unreal_fetch` opens an FBX in its own scene tab.
  It arrives as joints only. `cascadeur_rig` builds the rig from a Quick Rigging template
  (Mixamo, UE4, UE5 are recognised by bone names; others by name) and keeps the animation.
  Verified on a Mixamo clip exported from Unreal: tracks Pelvis, Torso, Head, Leg, Foot, Arm,
  Hand appear and the 28 frames stay. Cascadeur warns that some local rotations changed
  slightly after rigging; compare with the reference (`fbx_compare`) before sending back.
- Rigging is not the main path: characters normally arrive rigged. `cascadeur_rig` was run by
  hand once and is not verified as a tool. One export right after rigging hung Cascadeur:
  save the scene first (`cascadeur_save`), then export.

## engines
Getting clips out of the game project and back (verified on real Unity and Unreal projects).
- Start with an audit: `clips_audit(folder)` ranks the worst clips. Fast actions give warnings
  (abrupt start or stop), real defects are problems (teleport pops, loop seams, sliding, jitter).
- Unity: animation lives in FBX files under Assets. One FBX often holds many clips of one take;
  their frame ranges are in the .meta and the audit checks each clip separately. To fix a clip:
  import the FBX into Cascadeur, edit only that frame range, export, `fbx_compare` with the
  original, then `asset_replace` (keeps the .meta, saves a backup). Never change the frame
  count of a multi-clip take: the ranges of the other clips would shift.
- Unreal: `unreal_animations` lists AnimSequences, `unreal_export` writes FBX (no mesh; the
  skeleton comes with the animation), `unreal_import` puts the fixed FBX back on the same
  skeleton. Import to a new asset first (name_fixed), compare in the editor, then overwrite.
  The project must be closed for import. Each call starts the editor headless: 10-60 s.
- Engine units: Unreal exports cm, Z-up; Unity FBX may be in any unit. `clip_check` reports in
  cm, Z-up either way.

## cinematics
- Animate each character's clip in Cascadeur, send the clips to Unreal (`unreal_send`), then
  `unreal_sequence` builds the shot: spawnable characters playing clips back to back, an
  optional keyed actor transform, one CineCamera with keys and a camera cut over the shot.
- Verified: the Level Sequence asset is created headless in UE 5.8 with two clips and a keyed
  camera. Not verified: how the shot looks; open it in Sequencer. Focal length is not set by
  the tool (the spawnable template does not expose the camera component in headless mode).
- Camera keys are Unreal units: cm, rotation [roll, pitch, yaw] in degrees, X forward, Z up.
- Unity: animation clips go through `asset_replace`; Timeline assets are not built yet.

## speed
- Cascadeur runs scripts only on idle events: every call costs 3-5 s whatever it does. Batch
  with `cascadeur_batch`; prefer tools that do a whole job in one call.
- A viewport capture runs after the script ends, so one call renders one frame; previews cost
  about 5 s per frame. Keep max_frames small (8-12) and use `focus` instead of more frames.
- Numbers are cheaper than pictures: clip_check and cascadeur_sample first, a preview sheet
  when the user must see it or numbers disagree with expectations.
- Do not open the same scene many times in one session: each tab keeps its memory, and above
  about 6 GB Cascadeur clears the undo history.
- Never call RenderToFile.play_to_video_file (it crashed Cascadeur 2026.2.3) and never build a
  rig from a template outside rig mode (also a crash); `cascadeur_rig` does the three steps.
- If Cascadeur stops answering, cascadeur_status says busy; cascadeur_launch starts a new one
  on the next free port when a dead one still holds 8765.

## api
Script API patterns (for `cascadeur_python`).
- `app, view, ds = _ctx()`; viewers: `ds.model_viewer()`, `ds.behaviour_viewer()`,
  `ds.data_viewer()`, `ds.layers_viewer()`.
- Read: `_transform_ref(ds, obj, "global_position")` + `_read(dv, ref, frame)`.
- Write positions inside `_modify(ds, label, fn(model, updater))`: key the track with
  `model.layers_editor().set_fixed_interpolation_or_key_if_need(track_id, frame, True)`, write
  with `model.data_editor().set_data_value(ref, frame, numpy (3,1) float32)`, then
  `updater.run_update({refs}, frame)` per frame and `updater.generate_update()` at the end.
- Sections: `le.change_section(pos, track_id, fn(section))`, set
  `section.interval.interpolation` / `section.interval.common.ik_fk`.
- `ds.modify` (no solver update), `ds.modify_update` (solver update), `ds.modify_with_session`
  (selection), `ds.modify_update_with_session` (both). Each call is one undo step.
- Some members are properties, not methods (`layer.sections`, `layer.obj_ids`): use `_prop(x)`.
- Read more: `cascadeur_api_search`, `cascadeur_api_class`; bundled scripts in
  resources/scripts/python (reverse_animation, go_to_origin, export_inplace_animation,
  keyframe_reduction) are good examples.
