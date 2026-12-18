"""Client for Cascadeur's built-in script server (Cascadeur 2026.2+).

The server is started inside Cascadeur with ``Commands > MCP > Start script server``
(or by the autostart hook this package installs). It listens on 127.0.0.1:8765 and
exposes ``GET /health`` and ``POST /run {"code": ...}``. Code runs on the next
``scene_idle`` event on Cascadeur's main thread; each call must finish within the
server's 30 s limit.
"""

from __future__ import annotations

import ast
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8765"
RUNTIME_SOURCE = (Path(__file__).with_name("runtime.py")).read_text(encoding="utf-8")


class CascadeurError(RuntimeError):
    """Raised when Cascadeur is unreachable or a script fails inside it."""


class CascadeurClient:
    def __init__(self, url: str | None = None, timeout: float = 40.0):
        self.url = (url or os.environ.get("ANIMFIX_CASCADEUR_URL") or DEFAULT_URL).rstrip("/")
        self.timeout = timeout

    # -- transport ---------------------------------------------------------

    def _request(self, path: str, payload: dict | None = None, timeout: float | None = None) -> dict:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.url + path,
            data=data,
            method="GET" if data is None else "POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (TimeoutError, ConnectionError) as error:
            raise CascadeurError(
                f"Cascadeur did not answer in time ({type(error).__name__}): it is busy (import, export, a long "
                "edit) or showing a dialog. Wait a few seconds and try again."
            ) from error
        except urllib.error.URLError as error:
            raise CascadeurError(
                f"Cascadeur script server is not reachable at {self.url} ({error.reason}). "
                "Start Cascadeur and run Commands > MCP > Start script server, "
                "or install autostart with `animfix-mcp install-autostart`."
            ) from error

    def health(self) -> dict | None:
        try:
            return self._request("/health", timeout=3)
        except CascadeurError:
            return None

    def run_code(self, code: str) -> dict:
        """Run raw Python in Cascadeur. Returns the server's response dict."""
        return self._request("/run", {"code": code})

    # -- runtime calls -----------------------------------------------------

    def call(self, function: str, **params):
        """Call a function from runtime.py inside Cascadeur and return its JSON result."""
        source = RUNTIME_SOURCE + f"\n_result = {function}(**_params)\n"
        expression = (
            "(lambda __ns: (exec(compile(__ns.pop('__src'), '<animfix>', 'exec'), __ns), "
            "__import__('json').dumps(__ns.get('_result'), default=str))[1])"
            f"(dict(csc=csc, __name__='animfix_runtime', __src={source!r}, "
            f"_params=__import__('json').loads({json.dumps(params)!r})))"
        )
        response = self.run_code(expression)
        if not response.get("ok"):
            raise CascadeurError(_format_error(response))
        value = response.get("value", "")
        try:
            return json.loads(ast.literal_eval(value))
        except (ValueError, SyntaxError) as error:
            raise CascadeurError(f"Unexpected reply from Cascadeur: {value[:500]}") from error

    def python(self, code: str) -> dict:
        """Run user code with helpers from runtime.py in scope.

        The code may assign ``result = ...``; that value is returned as JSON.
        ``print`` output comes back in ``messages`` (Cascadeur's event log).
        """
        source = RUNTIME_SOURCE + "\nresult = None\n" + code + "\n_result = _plain(result)\n"
        expression = (
            "(lambda __ns: (exec(compile(__ns.pop('__src'), '<animfix-user>', 'exec'), __ns), "
            "__import__('json').dumps(__ns.get('_result'), default=str))[1])"
            f"(dict(csc=csc, __name__='animfix_user', __src={source!r}))"
        )
        response = self.run_code(expression)
        out = {"ok": bool(response.get("ok")), "messages": _messages(response)}
        if response.get("ok"):
            try:
                out["result"] = json.loads(ast.literal_eval(response.get("value", "")))
            except (ValueError, SyntaxError):
                out["result"] = response.get("value")
        else:
            out["error"] = _trim_traceback(response.get("error", ""))
        return out

    def wait_for_file(self, path: str, timeout: float = 20.0) -> bool:
        """Wait until an asynchronously written file exists and stops growing."""
        deadline = time.monotonic() + timeout
        last = -1
        while time.monotonic() < deadline:
            if os.path.exists(path):
                size = os.path.getsize(path)
                if size > 0 and size == last:
                    return True
                last = size
            time.sleep(0.3)
        return os.path.exists(path) and os.path.getsize(path) > 0


def _messages(response: dict) -> list[str]:
    return [f"[{m.get('level')}] {m.get('text')}" for m in response.get("messages", [])][-50:]


def _trim_traceback(text: str) -> str:
    # Drop frames from the wrapper expression; keep the user's code frames.
    lines = text.strip().splitlines()
    return "\n".join(lines[-25:])


def _format_error(response: dict) -> str:
    parts = [_trim_traceback(response.get("error", "unknown error"))]
    messages = _messages(response)
    if messages:
        parts.append("Event log:\n" + "\n".join(messages[-10:]))
    return "\n".join(parts)


def log_path() -> Path:
    base = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    return Path(base) / "Nekki Limited" / "Cascadeur" / "logs" / "cascadeur_log.log"


def log_tail(lines: int = 80, contains: str | None = None) -> list[str]:
    path = log_path()
    if not path.exists():
        return [f"(no log at {path})"]
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - 400_000))
        text = handle.read().decode("utf-8", errors="replace")
    rows = text.splitlines()
    if contains:
        rows = [row for row in rows if contains.lower() in row.lower()]
    return rows[-lines:]
