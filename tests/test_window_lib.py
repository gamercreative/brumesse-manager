"""The pure parts of the window (ui/js/lib), tested with node's own test runner."""
import os
import subprocess
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from tests.node_page import NODE, NodePageTest


@unittest.skipUnless(NODE, "node is not installed")
class WindowLibTest(NodePageTest):
    script = "lib.test.mjs"
    module = "lib"

    def test_lib(self):
        result = subprocess.run([NODE, "--test", self.runner], capture_output=True, text=True, timeout=60,
                                cwd=os.path.dirname(self.runner))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
