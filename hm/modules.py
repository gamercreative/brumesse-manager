"""Drop-in modules: any package under the top-level modules/ folder is a plugin.

A module's __init__.py defines

    MODULE = {"key": str, "label": str, "order": int,
              "page": {"label": str, "icon": str, "script": str}}   # optional

and registers its cards and actions through hm.registry while it imports.
load_all() imports each package once; a module that fails to import is logged
to stderr and skipped, so one bad module never stops the app.
"""
import importlib
import os
import pkgutil
import sys
import traceback

from . import paths

MODULES_DIR = os.path.join(paths.PROJECT_DIR, "modules")

_MODULES = []
_LOADED = False


def load_all():
    """Import every package under modules/ once, then return loaded()."""
    global _LOADED
    if _LOADED:
        return loaded()
    _LOADED = True
    if not os.path.isdir(MODULES_DIR):
        return loaded()
    if paths.PROJECT_DIR not in sys.path:
        sys.path.insert(0, paths.PROJECT_DIR)
    for info in pkgutil.iter_modules([MODULES_DIR]):
        if not info.ispkg or info.name.startswith("_"):
            continue  # "_" prefix disables a module without deleting it
        name = "modules.%s" % info.name
        try:
            mod = importlib.import_module(name)
        except Exception:
            print("brumesse: module %s failed to load, skipping:\n%s" % (name, traceback.format_exc()),
                  file=sys.stderr)
            continue
        meta = getattr(mod, "MODULE", None)
        if isinstance(meta, dict):
            _MODULES.append(meta)
    _MODULES.sort(key=lambda m: m.get("order", 0))
    return loaded()


def loaded():
    """The MODULE dict of every module that loaded, sorted by order."""
    return list(_MODULES)