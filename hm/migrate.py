"""One-time move from the old name (Hermes Manager) to Brumesse. Safe to run on every start.

- per-Mac state (pairing key, linked Macs, preset state, benchmarks) moves to the new folder
- an "open at login" item made under the old name is replaced by one for Brumesse.app
"""
import os
import shutil

from . import paths
from .util import run


def run_once():
    moved = []
    if os.path.isdir(paths.OLD_STATE_DIR):
        os.makedirs(paths.STATE_DIR, exist_ok=True)
        for name in os.listdir(paths.OLD_STATE_DIR):
            src, dst = os.path.join(paths.OLD_STATE_DIR, name), os.path.join(paths.STATE_DIR, name)
            if not os.path.exists(dst):
                shutil.move(src, dst)
                moved.append(name)
        try:
            os.rmdir(paths.OLD_STATE_DIR)  # only if nothing is left in it
        except OSError:
            pass
    if os.path.exists(paths.OLD_LOGIN_PLIST):
        run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), paths.OLD_LOGIN_LABEL)], timeout=10)
        os.remove(paths.OLD_LOGIN_PLIST)
        from . import lifecycle
        from xml.sax.saxutils import escape
        with open(paths.LOGIN_PLIST, "w") as f:
            f.write(lifecycle.PLIST % (paths.LOGIN_LABEL, escape(paths.APP_PATH)))
        moved.append("login item")
    return moved
