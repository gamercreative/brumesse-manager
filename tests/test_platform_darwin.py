"""The macOS platform, answered from command output captured on an M5 MacBook Air."""
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm.platform.darwin import Darwin
from tests.fakes import FakeRun, fixture, patched_run
from tests.test_status import DARWIN


class DarwinTest(unittest.TestCase):
    def setUp(self):
        self.p = Darwin()

    def run_with(self, extra=None):
        table = dict(DARWIN)
        table.update(extra or {})
        return patched_run(FakeRun(table))

    def test_machine_info(self):
        with self.run_with():
            info = self.p.machine_info()
        self.assertEqual(info, {"cpu": "Apple M5", "model": "Mac17,4", "os": "macOS 27.2.1",
                                "ram_gb": 16, "memory": "unified"})

    def test_memory(self):
        with self.run_with():
            self.assertEqual(self.p.memory(), {"total_mb": 16384, "free_percent": 58, "swap_used_mb": 251.44})
            self.assertEqual(self.p.model_memory_mb(), 16384 * 3 // 4 - 2560)

    def test_gateway_state_from_launchctl(self):
        with self.run_with():
            st = self.p.service_state("hermes-gateway")
        self.assertEqual(st, {"installed": True, "running": True, "loaded": True, "pid": 12900})

    def test_a_crash_and_a_clean_stop_differ(self):
        for code, out, failed in ((113, "", False), (0, "state = not running\nlast exit code = 0", False),
                                  (0, "state = not running\nlast exit code = 1", True),
                                  (0, "last terminating signal = Terminated: 15", False),
                                  (0, "last exit code = (never exited)", None)):
            with self.run_with({("launchctl", "print"): (code, out)}):
                self.assertIs(self.p.service_failed("hermes-gateway"), failed, out)
        with self.run_with():
            self.assertIs(self.p.service_failed("ollama"), False)  # the whole app is gone: you quit it

    def test_ollama_not_running(self):
        with self.run_with() as fake:
            st = self.p.service_state("ollama")
        self.assertFalse(st["running"])
        self.assertIsNone(st["pid"])
        self.assertTrue(any(c[0] == "pgrep" for c in fake.calls))

    def test_listeners_dedupes_and_keeps_both_families(self):
        with self.run_with({("lsof",): (0, fixture("darwin/lsof_listen.txt"))}):
            rows = self.p.listeners()
        self.assertIn({"pid": 98501, "name": "Python", "family": "IPv4", "address": "127.0.0.1:8765"}, rows)
        self.assertIn({"pid": 98501, "name": "Python", "family": "IPv4", "address": "*:8766"}, rows)
        self.assertEqual(sum(1 for r in rows if r["address"] == "*:7000"), 2)  # IPv4 and IPv6

    def test_unknown_service_is_not_supported(self):
        from hm.platform.base import NotSupported
        with self.assertRaises(NotSupported):
            self.p.service("nope", "start")


if __name__ == "__main__":
    unittest.main()
