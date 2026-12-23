# modules/

Drop-in plugins for Brumesse. Create a folder here and it is loaded on startup,
with no edits to `hm/` and no JavaScript.

A module is a Python package whose `__init__.py` defines:

```python
MODULE = {
    "key": "unique-id",        # required, str
    "label": "Display name",   # required, str
    "order": 50,               # required, int: where it sorts among modules
}
```

While importing, it registers what it adds through `hm.registry`:

- `component(...)`: a status card on Overview, with start/stop/restart actions
- `action(...)`: something the window or `manager.py` can run
- `page(...)` and `@panel(...)`: a sidebar page made of panels

Modules send data only, never HTML or JavaScript. A panel is a function that
returns data for one of the window's renderers: `meter`, `stats`, `cards`,
`table`, `form`, `log`, `actions` or `chart` (data shapes at the top of each file in
`ui/js/panels/`). The same page then works for this machine and, unless the
panel says `remote=False`, for a machine that controls this one.

```python
from hm.registry import page, panel

page("backups", "Backups", "disk", 76)

@panel("backups", "recent", "table", "Recent backups", 10, refresh=60)
def recent(settings, remote):
    return {"columns": [{"key": "when", "label": "When"}, {"key": "size", "label": "Size"}],
            "rows": [{"cells": {"when": "today 03:00", "size": "4.1 GB"}}],
            "empty": "No backups yet."}
```

`storage/` is a working example: free space where models are kept.

Icons must be names from `ICONS` in `ui/js/core.js` (others show as a cube).
Page and panel ids are lowercase letters, digits, `-` and `_`.

A module that raises on import is logged to stderr and skipped; it never stops
the app. To disable a module without deleting it, rename its folder so it
starts with an underscore (e.g. `storage` → `_storage`).
