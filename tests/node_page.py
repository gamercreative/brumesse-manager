"""A page module (under ui/js) run in node with a small stand-in for the browser."""
import os
import shutil
import subprocess
import tempfile
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)

NODE = shutil.which("node")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NodePageTest(unittest.TestCase):
    script = None
    module = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        shutil.copytree(os.path.join(REPO, "ui", "js"), os.path.join(cls.tmp.name, "ui", "js"))
        shutil.copytree(os.path.join(REPO, "tests", "js"), os.path.join(cls.tmp.name, "tests", "js"))
        with open(os.path.join(cls.tmp.name, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"type": "module"}')
        cls.runner = os.path.join(cls.tmp.name, "tests", "js", cls.script)
        cls.page = os.path.join(cls.tmp.name, "ui", "js", cls.module)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def scenario(self, name):
        result = subprocess.run([NODE, self.runner, self.page, name], capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            self.fail(f"scenario {name} exited with {result.returncode}:\n{result.stderr}")
