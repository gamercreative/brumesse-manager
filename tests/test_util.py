"""util.write_json: atomic, private when asked, safe when two threads save at once."""
import json
import os
import stat
import tempfile
import threading
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import util


class WriteJsonTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "config.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_private_file_is_0600(self):
        util.write_json(self.path, {"a": 1}, private=True)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_concurrent_saves_never_fail(self):
        """Two windows saving settings at once used to crash on a shared .tmp name."""
        errors = []

        def save(i):
            try:
                for _ in range(50):
                    util.write_json(self.path, {"writer": i})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        with open(self.path) as f:
            self.assertIn(json.load(f)["writer"], range(8))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["config.json"])


if __name__ == "__main__":
    unittest.main()
