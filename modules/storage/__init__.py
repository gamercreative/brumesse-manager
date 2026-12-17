"""Storage: free space where models live. An example of a module that adds a page with no
JavaScript: it registers a page and a table panel, and the window draws it from the data."""
import os
import shutil

from hm import paths
from hm.registry import page, panel

MODULE = {"key": "storage", "label": "Storage", "order": 50}

page("storage", "Storage", "disk", 75)


def _gb(n):
    return "%.1f GB" % (n / 1024.0 ** 3)


def _places(s):
    return [("GGUF models", os.path.expanduser(s.get("models_dir") or "~/models")),
            ("Ollama models", paths.OLLAMA_MODELS),
            ("Brumesse state and logs", paths.STATE_DIR)]


@panel("storage", "disks", "table", "Free space", 10, refresh=30)
def disks(s, remote):
    rows, seen = [], set()
    for label, path in _places(s):
        where = path
        while where and not os.path.exists(where):  # a folder not made yet: measure the disk it would be on
            where = os.path.dirname(where.rstrip("/")) if where != "/" else ""
        if not where:
            continue
        u, dev = shutil.disk_usage(where), os.stat(where).st_dev
        free = 100.0 * u.free / u.total if u.total else 0
        rows.append({"cells": {"what": label, "path": path, "free": _gb(u.free), "size": _gb(u.total)},
                     "tags": [{"text": "same disk as above"}] if dev in seen else
                     [{"text": "%d%% free" % free, "tone": "bad" if free < 10 else "warn" if free < 20 else "ok"}]})
        seen.add(dev)
    return {"hint": "Models need room: a 30B model is about 18 GB.",
            "columns": [{"key": "what", "label": "For"}, {"key": "path", "label": "Folder", "mono": True},
                        {"key": "free", "label": "Free"}, {"key": "size", "label": "Disk size"}],
            "rows": rows, "empty": "None of these folders exist yet."}
