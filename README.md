# animfix-mcp

MCP server that lets an AI agent (Claude Code, Codex, Cursor) fix and author game animations in
Cascadeur, with Blender for cleanup, for Unreal Engine and Unity.

It talks to the script server built into Cascadeur 2026.2+ (`127.0.0.1:8765`), so nothing is
patched inside Cascadeur except an optional autostart hook.

## Install with an AI agent

Paste this to Claude Code, Codex or another agent that can run commands:

> Install the MCP server from https://github.com/DaniilBaranov-UNVS/animfix-mcp. Follow the
> Install section of its README, run `animfix-mcp doctor` and fix the problems it reports.

## Requirements

- Windows, Cascadeur 2026.2.3 or newer (FBX export needs Indie or Pro)
- [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/) (uv downloads Python itself)
- Blender 4.2+ (optional, for FBX checks and cleanup)
- ffmpeg (optional, for preview videos)

## Install

Run in PowerShell.

1. Install the server:

   ```powershell
   uv tool install --python 3.12 git+https://github.com/DaniilBaranov-UNVS/animfix-mcp
   $animfix = "$(uv tool dir --bin)\animfix-mcp.exe"
   ```

2. If Cascadeur is not in `C:\Program Files\Cascadeur` or `D:\Cascadeur`, set its folder and open
   a new terminal (run the `$animfix` line again there):

   ```powershell
   setx ANIMFIX_CASCADEUR_HOME "E:\Apps\Cascadeur"
   ```

3. Add the autostart hook and restart Cascadeur. If Cascadeur is in `Program Files`, this needs a
   terminal opened as administrator:

   ```powershell
   & $animfix install-autostart
   ```

   Without the hook, start the server by hand: Commands > MCP > Start script server.

4. Register the server in your agent:

   ```powershell
   claude mcp add --scope user animfix -- $animfix    # Claude Code
   codex mcp add animfix -- $animfix                  # Codex
   ```

   Other clients (Cursor, Claude Desktop): add a stdio server whose `command` is the full path in
   `$animfix`, with no arguments.

5. Check the setup. `problems` should be empty:

   ```powershell
   & $animfix doctor
   ```

Restart the agent and ask it to call `cascadeur_status`.

To update, close the agent and run `uv tool upgrade animfix-mcp`. To remove, run
`& $animfix uninstall-autostart`, then `uv tool uninstall animfix-mcp`.

## Configuration

| Variable | Default |
|---|---|
| `ANIMFIX_CASCADEUR_HOME` | first of `D:\Cascadeur`, `C:\Program Files\Cascadeur` |
| `ANIMFIX_CASCADEUR_URL` | `http://127.0.0.1:8765` |
| `ANIMFIX_BLENDER` | common Blender install paths, then `blender` on PATH |
| `ANIMFIX_UNREAL` | engine version of the project, found through the registry |
| `ANIMFIX_FFMPEG` | `ffmpeg` on PATH |
| `ANIMFIX_WORK_DIR` | `~/animfix-work` (exports, renders) |

## Tools

- Connection: `cascadeur_status`, `cascadeur_launch`, `cascadeur_log`
- Generic: `cascadeur_python`, `cascadeur_api_search`, `cascadeur_api_class`
- Inspect: `cascadeur_scene_info`, `cascadeur_find_objects`, `cascadeur_sample`,
  `cascadeur_tracks`, `cascadeur_render` (camera aimed at the character, front/side/3-4 views,
  zoom on joints)
- Edit: `cascadeur_controllers`, `cascadeur_select`, `cascadeur_move` (move rig controllers
  with keys, eased or per frame), `cascadeur_rotate` (swing a limb around a joint, e.g. lift a
  foot out of the floor without stretching the shin), `cascadeur_interpolation` (interpolation and IK/FK/GR),
  `cascadeur_set_frame`, `cascadeur_keys`, `cascadeur_actions`, `cascadeur_action`,
  `cascadeur_undo`
- Knowledge: `cascadeur_handbook` (rig model, keys, safe editing, built-in tools, recipes, API)
- Files: `cascadeur_open`, `cascadeur_fbx_import`, `cascadeur_fbx_export`, `cascadeur_save`
- Clip check: `clip_check` reads a clip from Cascadeur or any FBX/GLB and reports root motion
  mode, foot sliding (with the movement speed that keeps feet planted), floor penetration, loop
  seams, pops, hard foot impacts, jitter, rotation flips and stretching bones.
- Export guard: `fbx_inspect`, `fbx_compare` (units, axes, fps, x100 scale, missing/renamed/leaf
  bones, rest pose, motion), `fbx_convert` (Blender cleanup with UE/Unity presets, verified
  against the source).

- Polish: `cascadeur_polish` smooths, amplifies or delays (follow-through) the motion of
  chosen body parts on a rigged character.
- Timeline and poses: `cascadeur_timeline` (insert, delete, retime, shift a cycle, restore),
  `cascadeur_pose` (copy, mirror), `cascadeur_batch` (many operations in one round trip).
- Previews: `cascadeur_preview` renders a contact sheet and an mp4, and a side-by-side
  before/after comparison (needs ffmpeg).
- Rig: `cascadeur_rig` builds a Cascadeur rig on an imported FBX from a Quick Rigging template.
- Unreal in one call: `unreal_fetch`, `unreal_send`, `unreal_sequence` (Level Sequence for a
  shot), `unreal_meshes`.
- Locomotion: `feet_fix_in_place` (foot sliding in in-place cycles), `cascadeur_travel` (in place
  <-> travelling), `cascadeur_loop_close`, `locomotion_set` (phase and speed across a set).
- Game projects: `clips_audit` (check a whole folder and rank the worst clips; reads Unity
  `.meta` clip ranges), `asset_replace` (swap a fixed FBX into a Unity project with a guard and a
  backup), `unreal_animations`, `unreal_export`, `unreal_import` (headless Unreal Editor).

See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next.

## Security

`cascadeur_python` runs any Python inside Cascadeur with your user rights. The script server
listens on loopback only, but any local process can reach it while it runs.

## Development

```powershell
git clone https://github.com/DaniilBaranov-UNVS/animfix-mcp
cd animfix-mcp
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

## Credits

Ideas borrowed from other open-source Cascadeur MCP projects (all MIT):
[gprethesh/cascadeur-mcp](https://github.com/gprethesh/cascadeur-mcp),
[Rickcy/mcp-for-cascadeur](https://github.com/Rickcy/mcp-for-cascadeur),
[figgiee/marionette](https://github.com/figgiee/marionette),
[Karylcode/cascadeur-mcp-plus](https://github.com/Karylcode/cascadeur-mcp-plus).

## License

MIT
