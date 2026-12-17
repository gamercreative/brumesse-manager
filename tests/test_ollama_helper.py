"""linux/ollama-helper, the one program the Linux sudo rule allows: it must refuse anything
but its three verbs and the listed OLLAMA_* keys with plain values."""
import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from unittest import mock

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "linux", "ollama-helper")


def load():
    loader = importlib.machinery.SourceFileLoader("ollama_helper", HELPER)
    spec = importlib.util.spec_from_loader("ollama_helper", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class HelperTest(unittest.TestCase):
    def setUp(self):
        self.h = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        d = os.path.join(self.tmp.name, "ollama.service.d")
        self.patches = [mock.patch.object(self.h, "DROPIN_DIR", d),
                        mock.patch.object(self.h, "DROPIN", os.path.join(d, "brumesse.conf")),
                        mock.patch.object(self.h.os, "geteuid", lambda: 0),
                        mock.patch.object(self.h.subprocess, "call", lambda cmd: self.calls.append(cmd) or 0)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def main(self, *argv):
        with self.assertRaises(SystemExit) as e:
            self.h.main(list(argv))
        return e.exception.code

    def test_verbs(self):
        self.assertEqual(self.main("restart"), 0)
        self.assertEqual(self.calls[-1][1:], ["restart", "ollama.service"])
        for bad in (["reload"], ["start", "nginx.service"], ["daemon-reexec"], []):
            self.assertEqual(self.main(*bad), 2, bad)
        self.assertEqual(len(self.calls), 1)

    def test_env_writes_the_dropin(self):
        self.assertEqual(self.main("env", "OLLAMA_KEEP_ALIVE=30m", "OLLAMA_CONTEXT_LENGTH=32768",
                                   "OLLAMA_KV_CACHE_TYPE="), 0)
        with open(self.h.DROPIN) as f:
            text = f.read()
        self.assertIn('[Service]\nEnvironment="OLLAMA_CONTEXT_LENGTH=32768"\nEnvironment="OLLAMA_KEEP_ALIVE=30m"\n', text)
        self.assertNotIn("KV_CACHE", text)
        self.assertEqual(self.calls[-1][1:], ["daemon-reload"])
        self.assertEqual(self.main("env", "OLLAMA_KEEP_ALIVE="), 0)
        self.assertFalse(os.path.exists(self.h.DROPIN))

    def test_env_refuses_anything_else(self):
        for bad in ("OLLAMA_HOST=0.0.0.0", "LD_PRELOAD=/tmp/x.so", "OLLAMA_KEEP_ALIVE=30m\nExecStart=/bin/sh",
                    'OLLAMA_KEEP_ALIVE=1" "LD_PRELOAD=x', "OLLAMA_KEEP_ALIVE=$(id)", "OLLAMA_KEEP_ALIVE", "OLLAMA_KEEP_ALIVE=30m\n"):
            self.assertEqual(self.main("env", bad), 2, bad)
        self.assertFalse(os.path.exists(self.h.DROPIN))
        self.assertEqual(self.calls, [])

    def test_needs_root(self):
        with mock.patch.object(self.h.os, "geteuid", lambda: 1000):
            self.assertEqual(self.main("start"), 2)


if __name__ == "__main__":
    unittest.main()
