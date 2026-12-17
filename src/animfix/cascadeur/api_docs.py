"""Search Cascadeur's bundled Python API stubs and sample commands.

Cascadeur ships ``resources/scripts/stubs/csc/*.pyi`` (the API with docstrings) and
``resources/scripts/python/commands`` (working examples). Searching them is the
fastest way to write correct ``csc`` code.
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import config


def _files(scope: str) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    stubs, scripts = config.cascadeur_stubs(), config.cascadeur_scripts()
    if scope in ("api", "all") and stubs:
        out += [("api", p) for p in sorted(stubs.rglob("*.pyi"))]
    if scope in ("examples", "all") and scripts:
        for folder in ("commands", "scripts", "fbx_import", "rig_mode", "rigging", "common", "samples"):
            root = scripts / folder
            if root.is_dir():
                out += [("example", p) for p in sorted(root.rglob("*.py"))]
    return out


def search(query: str, scope: str = "all", context: int = 3, max_hits: int = 25) -> dict:
    """Regex/word search. Returns hits with a few lines of context each."""
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)
    hits = []
    for kind, path in _files(scope):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for index, line in enumerate(lines):
            if pattern.search(line):
                start, end = max(0, index - context), min(len(lines), index + context + 1)
                hits.append(
                    {
                        "kind": kind,
                        "file": str(path),
                        "line": index + 1,
                        "snippet": "\n".join(lines[start:end]),
                    }
                )
                if len(hits) >= max_hits:
                    return {"hits": hits, "truncated": True}
    return {"hits": hits, "truncated": False}


def read_class(name: str) -> dict:
    """Return the full stub text of a class (e.g. 'Editor', 'FbxLoader')."""
    stubs = config.cascadeur_stubs()
    if not stubs:
        return {"error": "Cascadeur stubs not found; set ANIMFIX_CASCADEUR_HOME"}
    found = []
    for path in sorted(stubs.rglob("*.pyi")):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for index, line in enumerate(lines):
            if re.match(rf"class {re.escape(name)}\b", line):
                end = index + 1
                while end < len(lines) and (not lines[end] or lines[end][0] in " \t"):
                    end += 1
                module = ".".join(path.relative_to(stubs).with_suffix("").parts).replace(".__init__", "")
                found.append({"module": module, "file": str(path), "text": "\n".join(lines[index:end])[:20000]})
    return {"classes": found}
