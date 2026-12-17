"""Check the call protocol by evaluating it the way Cascadeur's script server does."""

import types

from animfix.cascadeur import client as client_module
from animfix.cascadeur.client import CascadeurClient


def _fake_csc():
    """Smallest csc stand-in: an application with no open scene."""
    app_module = types.SimpleNamespace(get_application=lambda: _App())
    return types.SimpleNamespace(app=app_module)


class _App:
    def get_scene_manager(self):
        return types.SimpleNamespace(current_scene=lambda: None)


def _server_execute(code: str) -> dict:
    """Mirror scripts/mcp/script_server/server.py::_execute_script."""
    namespace = {"csc": _fake_csc(), "scene": None, "app": None}
    try:
        compiled = compile(code, "<mcp script>", "eval")
        return {"ok": True, "value": repr(eval(compiled, namespace, namespace)), "messages": []}
    except SyntaxError:
        exec(compile(code, "<mcp script>", "exec"), namespace, namespace)
        return {"ok": True, "value": "", "messages": []}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": repr(error), "messages": []}


def test_call_roundtrip(monkeypatch):
    client = CascadeurClient()
    monkeypatch.setattr(client, "run_code", _server_execute)
    assert client.call("status") == {"application": True, "scene_open": False}


def test_call_error_is_raised(monkeypatch):
    client = CascadeurClient()
    monkeypatch.setattr(client, "run_code", _server_execute)
    try:
        client.call("scene_info")
    except client_module.CascadeurError as error:
        assert "No scene is open" in str(error)
    else:
        raise AssertionError("expected CascadeurError")


def test_python_returns_result(monkeypatch):
    client = CascadeurClient()
    monkeypatch.setattr(client, "run_code", _server_execute)
    out = client.python("result = {'sum': 1 + 2, 'vec': _vec([1, 2, 3])}")
    assert out["ok"] and out["result"] == {"sum": 3, "vec": [1.0, 2.0, 3.0]}
