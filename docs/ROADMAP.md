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

## Next, by priority

1. **Render that frames the character** (camera on the rig, wait for the frame to update).
2. **Root motion.** Extract the root from the pelvis, convert in-place to root motion and back,
   remove drift.
3. **Loops and phase.** Fix loop seams, start every locomotion cycle on the same foot, match
   length and speed across a locomotion set.
4. **Motion matching set builder.** Make missing starts, stops, turns and pivots from existing
   cycles with Cascadeur (pose blocking, AutoPosing, AutoPhysics); extend clip edges.
5. **Mocap cleanup pipeline.** Unbake, Mocap Cleaning (Cascadeur 2026.3), FixFoot, AutoPhysics,
   in batch over a folder.
6. **Transition clips.** Build a transition between the end pose of one clip and the start pose
   of another.

## Out of scope here (engine side)

Retarget chain setup, animation compression, IK order, sync markers and blend settings. These
belong to Unreal or Unity MCP servers.
