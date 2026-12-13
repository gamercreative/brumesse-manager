# modules/

Drop-in plugins for Brumesse. Create a folder here and it is loaded on startup —
no edits to `hm/` needed.

A module is a Python package whose `__init__.py` defines:

```python
MODULE = {
    "key": "unique-id",        # required, str
    "label": "Display name",   # required, str
    "order": 50,               # required, int — where it sorts among modules
    "page": {                  # optional: an extra UI page
        "label": "Page title",
        "icon": "icon-name",
        "script": "page.js",
    },
}
```

While importing, register status cards with `hm.registry.component(...)` and
actions with `hm.registry.action(...)` — the rest of the app picks them up.
A module that raises on import is logged to stderr and skipped; it never stops
the app.

To disable a module without deleting it, rename its folder so it starts with
an underscore (e.g. `fleet` → `_fleet`); folders with a leading underscore are
never imported.