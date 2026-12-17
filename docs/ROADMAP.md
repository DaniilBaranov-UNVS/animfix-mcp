# Roadmap

Priorities come from research on the animation problems UE5 and Unity developers hit most
often (Unreal and Unity forums, Cascadeur docs and tutorials), filtered to what can be fixed by
editing the clip itself in Cascadeur or Blender.

## Done (0.1)

- Connection to Cascadeur's built-in script server, autostart hook, launch.
- Generic access: run Python in Cascadeur, search the bundled API stubs and example commands.
- Scene inspection: objects, tracks, per-frame global positions and rotations, viewport render.
- Editing basics: keys insert/delete, menu actions (FixFoot, AutoPhysics, unbaking, cycles, ...).
- FBX import/export, scene save.

## Next, by priority

1. **Clip health check.** One report per clip, from Cascadeur or from any FBX via headless
   Blender: root drift and root motion, loop seam pop, foot sliding and floor penetration,
   jitter and noise, velocity pops, euler flips, frame rate. The same check runs before and
   after every fix, so each fix is measured.
2. **Export round-trip guard.** Skeleton audit and diff between the engine's FBX and ours
   (x100 scale, leaf bones, extra or renamed bones, axes, root bone). Blender cleanup presets
   for UE5 and Unity.
3. **Root motion.** Extract the root from the pelvis, convert in-place to root motion and back,
   remove drift.
4. **Loops and phase.** Fix loop seams, start every locomotion cycle on the same foot, match
   length and speed across a locomotion set.
5. **Motion matching set builder.** Make missing starts, stops, turns and pivots from existing
   cycles with Cascadeur (pose blocking, AutoPosing, AutoPhysics); extend clip edges.
6. **Mocap cleanup pipeline.** Unbake, Mocap Cleaning (Cascadeur 2026.3), FixFoot, AutoPhysics,
   in batch over a folder.
7. **Transition clips.** Build a transition between the end pose of one clip and the start pose
   of another.

## Out of scope here (engine side)

Retarget chain setup, animation compression, IK order, sync markers and blend settings. These
belong to Unreal or Unity MCP servers.
