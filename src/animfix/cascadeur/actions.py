"""Known Cascadeur action ids for ``ActionManager.call_action``.

Collected from Cascadeur 2026.2.3 and community MCP projects. Actions act on the
current selection / selected interval exactly like the menu item, and return
nothing: always measure or render before and after.
"""

KNOWN_ACTIONS: dict[str, str] = {
    # History
    "Scene.Undo": "Undo",
    "Scene.Redo": "Redo",
    # Cleanup
    "View.FixFoot": "Fulcrum motion cleaning: pin feet during fulcrum (contact) spans",
    "View.FixFoot_KeepKeyFrames": "Fulcrum motion cleaning, keeping key frames",
    "View.AutoInterpolation_Keys": "Auto interpolation: create keys",
    "View.AutoInterpolation_Interpolations": "Auto interpolation: set interpolations",
    "View.Animation unbaking": "Turn dense baked keys into editable keys",
    # Physics / posing
    "AutoPhysicsTool.Switch Auto Physics": "Toggle AutoPhysics",
    "AutoPhysicsTool.Snap to Auto Physics": "Apply AutoPhysics result to the animation",
    "AutoPhysicsTool.Switch Frozen Auto Physics": "Toggle frozen AutoPhysics",
    "AutoPhysicsTool.Set priority frame": "Set AutoPhysics priority frame",
    "AutoPhysicsTool.Show all fucrum points": "Show all fulcrum points",
    "AutoPosingTool.AutoPosing": "Toggle AutoPosing",
    "AutoPosingTool.Update": "Recompute AutoPosing",
    "AutoPosingTool.SwitchLock": "Lock/unlock selected AutoPosing points",
    "AutoPosingTool.AutoUnlock": "Auto unlock",
    "BallisticTrajectoryTool.Add ballistic trajectory": "Add ballistic trajectory for jumps",
    "BallisticTrajectoryTool.Snap centers of mass to selected trajectory": "Snap COM to ballistic trajectory",
    # Timeline
    "Timeline.Create cycle": "Make the selected interval a cycle",
    "Timeline.Create cycle with position and rotation offsets": "Cycle with root offsets (locomotion)",
    "Timeline.Remove cycles": "Remove cycles",
    "Timeline.Change to IK key": "Selected keys to IK",
    "Timeline.Change to FK key": "Selected keys to FK",
    "Timeline.Change to fulcrum key": "Selected keys to fulcrum keys",
    "Timeline.Next key frame": "Go to next key",
    "Timeline.Previous key frame": "Go to previous key",
    # Copy / retarget
    "Copier.Copy": "Copy pose",
    "Copier.Paste": "Paste pose",
    "Copier.Copy interval": "Copy interval",
    "Copier.Paste interval": "Paste interval",
    "View.Retargeting_Copy": "Retargeting: copy (Pro)",
    "View.Retargeting_Paste": "Retargeting: paste (Pro)",
    # View
    "View.Center camera": "Center camera on selection",
    "GhostTool.Keyframe ghosts": "Show keyframe ghosts",
    "GhostTool.Disable ghost": "Hide ghosts",
}
