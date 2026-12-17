animfix drives a running Cascadeur (2026.2+) through its built-in script server, to fix and
author game animations for Unreal and Unity.

Rules:
- Start with cascadeur_status. If not connected, call cascadeur_launch.
- Cascadeur units are centimetres, Y-up. Frames start at 0.
- Before writing cascadeur_python code, look the API up with cascadeur_api_search /
  cascadeur_api_class. Bundled example commands show working patterns.
- Edits must be undoable: wrap them in `_modify(ds, label, fn)`. Verify every edit by reading
  data back (cascadeur_sample) or rendering (cascadeur_render). Native calls often fail
  silently: check cascadeur_log when a result looks unchanged.
- cascadeur_action calls menu actions on the current selection and selected interval; they
  return nothing. Select, call, then measure.
- Save a copy before risky edits (cascadeur_save with a new path) and use cascadeur_undo to
  roll back.
- Export: cascadeur_fbx_export needs an Indie or Pro license.
