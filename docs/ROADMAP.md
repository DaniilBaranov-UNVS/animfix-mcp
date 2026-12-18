# Roadmap

Priorities come from research on the animation problems UE5 and Unity developers hit most
often (Unreal and Unity forums, Cascadeur docs and tutorials), filtered to what can be fixed by
editing the clip itself in Cascadeur or Blender.

## Done (0.1)

- Connection to Cascadeur's built-in script server, autostart hook, launch.
- Generic access: run Python in Cascadeur, search the bundled API stubs and example commands.
- Scene inspection: objects, tracks, per-frame global positions and rotations, viewport render.
- Editing basics: keys insert/delete, menu actions (FixFoot, AutoPhysics, unbaking, cycles, ...).
- FBX import/export, scene open/save.

## Done (0.2)

- Clip health check from Cascadeur or FBX (headless Blender): root motion mode, foot sliding
  against the treadmill or the world, engine speed and play rate, floor penetration, loop seam,
  pops, hard foot impacts, jitter, rotation flips, stretching bones.
- Export guard: FBX header (units, axes, fps), skeleton and motion comparison, Blender cleanup
  with UE/Unity presets and automatic verification.

## Done (0.3)

- Pose editing: rig controllers by track, selection of objects and frame intervals, moving
  controllers with keys (eased or per frame), interpolation and IK/FK/GR per interval.
- Handbook for the agent: rig model, keys, safe editing rules, built-in tools, recipes, API.

## Done (0.4)

- Render with the camera aimed at the character (views relative to the hips, zoom on joints).
- Rotation of controllers around a joint, with a floor mode that picks the smallest rotation
  per frame and reports snaps and joint drift.

## Done (0.5)

- Project audit: clip check over a folder, per Unity clip range, ranked report.
- Engine bridge: Unity FBX replacement with a guard and backup; Unreal list, export and import
  through the headless editor.
- Checks tuned on a real creature pack: thresholds follow body size, flying clips are not
  checked for foot sliding, teleport pops are separated from snappy starts and stops.

## Done (0.6)

- Locomotion: in place <-> travelling conversion, foot cleaning for in-place cycles, loop seam
  closing, comparison of a locomotion set (speed, cycle length, foot phase).

## Done (0.7)

- Timeline edits with an exact restore, pose copy and mirror, cycle phase shift.
- Before/after previews (contact sheet, mp4).
- Rig from Quick Rigging templates for imported FBX.
- One-call Unreal round trip and Level Sequence creation.
- Polish tools (smooth, amplify, overlap) and an undo that repairs the last frame.
- Batching, smarter undo, launch on a free port when a dead Cascadeur holds the default one.

## Next, by priority

1. **Root bone on the ground.** The travel conversion carries the root joint (checked in an
   exported FBX), but on some rigs the root sits at hip height; project it to the floor.
2. **Wrappers for AutoPosing, AutoPhysics and AI inbetweening** with checks, and a Unity
   Timeline builder.
3. **Motion matching set builder.** Make missing starts, stops, turns and pivots from existing
   cycles with Cascadeur (pose blocking, AutoPosing, AutoPhysics); extend clip edges.
4. **Mocap cleanup pipeline.** Unbake, Mocap Cleaning (Cascadeur 2026.3), FixFoot, AutoPhysics,
   in batch over a folder.
5. **Transition clips.** Build a transition between the end pose of one clip and the start pose
   of another.

## Out of scope here (engine side)

Retarget chain setup, animation compression, IK order, sync markers and blend settings. These
belong to Unreal or Unity MCP servers.
