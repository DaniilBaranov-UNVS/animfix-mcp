"""Command line: `animfix-mcp` (serve), `install-autostart`, `uninstall-autostart`, `doctor`."""

from __future__ import annotations

import argparse
import json
import sys

from . import config
from .cascadeur.client import CascadeurClient

HOOK_NAME = "animfix_autostart.py"
HOOK_SOURCE = """# Managed by animfix-mcp. Starts Cascadeur's built-in script server on launch.
# Remove with `animfix-mcp uninstall-autostart`.


def _start():
    import scripts.mcp.script_server.server as script_server

    if not script_server.is_running():
        import os

        script_server.start(None, port=int(os.environ.get("ANIMFIX_CASCADEUR_PORT", "8765")))


def run():
    from events import scene_idle_manager

    scene_idle_manager.execute_when_idle(_start)
"""


def _hook_path():
    scripts = config.cascadeur_scripts()
    if scripts is None:
        raise SystemExit("Cascadeur not found. Set ANIMFIX_CASCADEUR_HOME to the folder with cascadeur.exe.")
    folder = scripts / "events" / "application_started"
    if not folder.is_dir():
        raise SystemExit(f"Unexpected Cascadeur layout, missing {folder}")
    return folder / HOOK_NAME


def install_autostart() -> None:
    path = _hook_path()
    if path.exists() and "Managed by animfix-mcp" not in path.read_text(encoding="utf-8"):
        raise SystemExit(f"{path} exists and was not written by animfix-mcp; not touching it.")
    path.write_text(HOOK_SOURCE, encoding="utf-8")
    print(f"Installed autostart hook: {path}")
    print("Restart Cascadeur; the script server will start at http://127.0.0.1:8765")


def uninstall_autostart() -> None:
    path = _hook_path()
    if not path.exists():
        print("Autostart hook is not installed.")
        return
    if "Managed by animfix-mcp" not in path.read_text(encoding="utf-8"):
        raise SystemExit(f"{path} was not written by animfix-mcp; not removing it.")
    path.unlink()
    print(f"Removed {path}")


def doctor() -> None:
    client = CascadeurClient()
    health = client.health()
    report = {
        "cascadeur_home": str(config.cascadeur_home()),
        "cascadeur_stubs": str(config.cascadeur_stubs()),
        "autostart_hook": str(_hook_path()) if _hook_path().exists() else None,
        "blender": str(config.blender_exe()),
        "work_dir": str(config.work_dir()),
        "script_server": health,
    }
    if health is not None:
        report["status"] = client.call("status")
    print(json.dumps(report, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="animfix-mcp", description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "install-autostart", "uninstall-autostart", "doctor"],
    )
    args = parser.parse_args(argv)
    if args.command == "serve":
        from .server import main as serve

        serve()
    elif args.command == "install-autostart":
        install_autostart()
    elif args.command == "uninstall-autostart":
        uninstall_autostart()
    else:
        doctor()


if __name__ == "__main__":
    main(sys.argv[1:])
