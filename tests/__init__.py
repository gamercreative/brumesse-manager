"""Keeps the suite away from the real home folder.

hm reads HOME, XDG_* and HERMES_HOME when it is first imported, so this has to run before that: HOME
becomes a temporary folder and the overrides go away. So do the Hermes API settings, so no test can
reach a real gateway. unittest discovery doesn't import this file by itself: every test module that
uses hm has `import tests` above its hm imports."""
import atexit
import os
import shutil
import sys
import tempfile

if "hm" in sys.modules:
    raise RuntimeError("import tests before hm, or the suite uses the real home folder")

HOME = tempfile.mkdtemp(prefix="brumesse-tests-")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
os.environ["HOME"] = HOME
for _name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "HERMES_HOME", "API_SERVER_KEY", "API_SERVER_PORT",
              "BRUMESSE_TEST_ECHO"):
    os.environ.pop(_name, None)
