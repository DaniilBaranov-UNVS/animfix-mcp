# Install animfix-mcp (instructions for an AI agent)

You are an AI agent with a terminal on the user's Windows PC. Follow the steps in order and talk to
the user in their language. Goal: the `animfix` MCP server is registered in your client and
`cascadeur_status` reports a connection to Cascadeur.

Rules:

- All commands are for PowerShell. Every block works on its own, so a new shell per block is fine.
- Ask the user before installing programs. Skip what is already installed.
- Never uninstall or overwrite an existing Cascadeur, Blender or MCP config entry without asking.
- If a step fails, read the error and the Troubleshooting section before going on.

## Versions

| Program | Version | Needed for |
|---|---|---|
| Windows | 10 or 11 | everything |
| Cascadeur | **2026.2.3** is the tested version. Older than 2026.2 does not work. 2026.3 is not tested | everything |
| Cascadeur license | Indie, Pro, Teams or Educational | FBX export (Free saves only `.casc`) |
| git, uv | any recent | installation (uv downloads Python 3.12 itself) |
| Blender | 4.2 or newer, tested on 5.1 | optional: FBX checks and cleanup |
| ffmpeg | any recent | optional: preview videos |

## 1. Find Cascadeur

```powershell
$found = @('C:\Program Files\Cascadeur', 'C:\Program Files (x86)\Cascadeur', 'D:\Cascadeur')
$found += Get-Process cascadeur -ErrorAction SilentlyContinue | ForEach-Object { Split-Path $_.Path }
$shell = New-Object -ComObject WScript.Shell
$menus = "$env:ProgramData\Microsoft\Windows\Start Menu", "$env:APPDATA\Microsoft\Windows\Start Menu", "$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop"
$found += Get-ChildItem $menus -Recurse -Filter '*ascadeur*.lnk' -ErrorAction SilentlyContinue | ForEach-Object { Split-Path $shell.CreateShortcut($_.FullName).TargetPath }
$found | Where-Object { $_ -and (Test-Path "$_\cascadeur.exe") } | Sort-Object -Unique | ForEach-Object {
  "$_  version $((Get-Item "$_\cascadeur.exe").VersionInfo.FileVersion)"
}
```

- Nothing found: ask the user where Cascadeur is. If it is not installed, ask them to install
  2026.2.3 from https://cascadeur.com/download (older versions are listed on the same page), start
  it once and sign in. Only the user can do that part.
- Older than 2026.2: ask the user to update.
- Folder other than `C:\Program Files\Cascadeur`, `C:\Program Files (x86)\Cascadeur` or
  `D:\Cascadeur`: save it, with the real path:

```powershell
setx ANIMFIX_CASCADEUR_HOME "E:\Apps\Cascadeur"
```

## 2. Install git and uv

Check first, then install only what is missing:

```powershell
git --version
uv --version
```

```powershell
winget install --id Git.Git -e --source winget --accept-source-agreements --accept-package-agreements
winget install --id astral-sh.uv -e --source winget --accept-source-agreements --accept-package-agreements
```

If winget cannot install uv, use the official script:

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Optional, if the user wants FBX checks and preview videos:

```powershell
winget install --id BlenderFoundation.Blender -e --source winget --accept-source-agreements --accept-package-agreements
winget install --id Gyan.FFmpeg -e --source winget --accept-source-agreements --accept-package-agreements
```

If a new program or variable is not visible in your shell, start the next blocks with these lines:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$env:ANIMFIX_CASCADEUR_HOME = [Environment]::GetEnvironmentVariable('ANIMFIX_CASCADEUR_HOME', 'User')
```

## 3. Install the server

```powershell
uv tool install --python 3.12 git+https://github.com/DaniilBaranov-UNVS/animfix-mcp
"$(uv tool dir --bin)\animfix-mcp.exe"
```

The last line prints the full path of the server. The next steps use it.

## 4. Add the autostart hook

This adds one small file to Cascadeur, so its built-in script server starts together with it.

```powershell
& "$(uv tool dir --bin)\animfix-mcp.exe" install-autostart
```

If it says "No write access", run it as administrator. The user has to accept the Windows prompt:

```powershell
Start-Process -Verb RunAs -Wait "$(uv tool dir --bin)\animfix-mcp.exe" -ArgumentList 'install-autostart'
```

Then ask the user to save their work and restart Cascadeur.

## 5. Register the MCP server

Use the block for your client.

Claude Code:

```powershell
claude mcp add --scope user animfix -- "$(uv tool dir --bin)\animfix-mcp.exe"
```

Codex:

```powershell
codex mcp add animfix -- "$(uv tool dir --bin)\animfix-mcp.exe"
```

Cursor (`%USERPROFILE%\.cursor\mcp.json`), Claude Desktop (Settings > Developer > Edit Config) and
other clients: add this entry to the existing `mcpServers`, keep the other servers, and use the real
path from step 3:

```json
{
  "mcpServers": {
    "animfix": {
      "command": "C:\\Users\\NAME\\.local\\bin\\animfix-mcp.exe"
    }
  }
}
```

## 6. Check

Wait until Cascadeur has fully loaded (up to a minute after start), then run:

```powershell
& "$(uv tool dir --bin)\animfix-mcp.exe" doctor
```

`problems` should be empty (a missing Blender is fine if the user does not need FBX checks) and
`script_server` should not be `null`.

Ask the user to fully close and reopen the AI client. In the new chat, call `cascadeur_status`, then
read `cascadeur_handbook` before the first edit.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Cascadeur not found` | Set `ANIMFIX_CASCADEUR_HOME` (step 1) to the folder with `cascadeur.exe` |
| `Script server is not running` | Cascadeur may still be loading: wait 30 seconds and run `doctor` again. Then restart Cascadeur. If it is still off: Commands > MCP > Start script server |
| No `Commands > MCP` menu | Cascadeur is too old, update it |
| `Blender not found` | `setx ANIMFIX_BLENDER "full path to blender.exe"` |
| ffmpeg not found | `setx ANIMFIX_FFMPEG "full path to ffmpeg.exe"` |
| Client does not see the server | Fully close it, together with its terminal, and check the path from step 3 |

Update (close the AI client first): `uv tool upgrade animfix-mcp`

Remove: run `animfix-mcp uninstall-autostart`, then `uv tool uninstall animfix-mcp`, and delete the
`animfix` entry from the client.
