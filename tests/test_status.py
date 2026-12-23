"""The status payload: what the window shows, and what a linked machine may see."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_store, hermes, ollama, paths, registry, server, status  # noqa: F401  (server registers every card)
from hm.platform.darwin import Darwin
from tests.fakes import FakeRun, fixture, patched_platform, patched_run, temp_config

DARWIN = {
    ("sysctl", "-n", "hw.memsize"): (0, fixture("darwin/sysctl_hw.memsize.txt")),
    ("sysctl", "-n", "machdep.cpu.brand_string"): (0, fixture("darwin/sysctl_cpu_brand.txt")),
    ("sysctl", "-n", "hw.model"): (0, fixture("darwin/sysctl_hw.model.txt")),
    ("sysctl", "-n", "vm.swapusage"): (0, fixture("darwin/sysctl_vm.swapusage.txt")),
    ("sysctl", "-n", "iogpu.wired_limit_mb"): (0, fixture("darwin/sysctl_iogpu.txt")),
    ("sw_vers",): (0, fixture("darwin/sw_vers.txt")),
    ("memory_pressure", "-Q"): (0, fixture("darwin/memory_pressure_Q.txt")),
    ("pmset", "-g"): (0, fixture("darwin/pmset_g.txt")),
    ("pmset", "-g", "batt"): (0, fixture("darwin/pmset_g_batt.txt")),
    ("launchctl", "print"): (0, fixture("darwin/launchctl_print_gateway.txt")),
    ("ps",): (0, fixture("darwin/ps_axww.txt")),
}

LOCAL_ONLY = {"drift", "awake", "login", "runner", "links"}


def no_ollama(*a, **k):
    raise OSError("connection refused")


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chat.db")
        self._saved_components = list(registry.COMPONENTS)
        self._platform = patched_platform(Darwin())
        self._platform.__enter__()
        registry.component("desktop", "Hermes desktop", 50, scope="system", icon="window", needs="hermes_desktop")(
            hermes.card_desktop)
        self.patches = [mock.patch.object(paths, "REMOTE_PATH", os.path.join(self.tmp.name, "remote.json")),
                        mock.patch.object(paths, "LLAMA_STATE", os.path.join(self.tmp.name, "llama.json")),
                        mock.patch.object(ollama, "http_json", no_ollama)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        registry.COMPONENTS[:] = self._saved_components
        self._platform.__exit__(None, None, None)
        self.tmp.cleanup()

    def payload(self, remote_view, cfg=None):
        with temp_config(cfg or {"defaults": {}, "machines": {}}), patched_run(FakeRun(DARWIN)) as fake:
            return status.status(remote_view=remote_view), fake

    def test_local_payload(self):
        st, _ = self.payload(False)
        self.assertTrue(LOCAL_ONLY <= set(st))
        self.assertEqual(st["memory"]["total_mb"], 16384)
        self.assertEqual(st["memory"]["free_percent"], 58)
        self.assertAlmostEqual(st["memory"]["swap_used_mb"], 251.44)
        self.assertEqual(st["mac"]["chip"], "Apple M5")
        cards = {c["key"]: c for c in st["cards"]}
        self.assertTrue(cards["gateway"]["running"])
        self.assertIn("12900", cards["gateway"]["detail"])
        self.assertFalse(cards["ollama"]["running"])
        self.assertIn("desktop", cards)

    def test_remote_payload_hides_local_only_parts(self):
        st, _ = self.payload(True)
        self.assertFalse(LOCAL_ONLY & set(st))
        self.assertTrue(st["remote"])
        self.assertTrue(all(c["scope"] == "engine" for c in st["cards"]))
        self.assertNotIn("desktop", {c["key"] for c in st["cards"]})
        self.assertTrue(all(a in st["caps"] for a in ("start:llama", "stop:ollama")))
        self.assertNotIn("gpu", st["caps"])

    def test_a_linked_machine_doesnt_see_where_the_chat_repos_are(self):
        repos = {"demo": {"path": "/Users/someone/secret", "base": "dev", "check": ["make"]}}
        cfg = {"defaults": {"chat_repos": repos}, "machines": {}}
        self.assertEqual(self.payload(False, cfg)[0]["settings"]["chat_repos"], repos)
        linked = self.payload(True, cfg)[0]
        self.assertEqual(linked["settings"]["chat_repos"], {"demo": {"base": "dev"}})
        self.assertNotIn("secret", str(linked))

    def test_chat_turns_follow_the_chat_switches(self):
        cid = chat_store.create_chat("hermes", None, "", db_path=self.db)["id"]
        turn = chat_store.add_turn(cid, "secret plan", "k", db_path=self.db)["id"]
        want = [{"id": turn, "chat_id": cid, "title": "secret plan", "status": "queued"}]
        for enabled, remote_on, local, linked in ((False, True, None, None), (True, False, want, None), (True, True, want, want)):
            cfg = {"defaults": {"chat_enabled": enabled, "chat_remote": remote_on}, "machines": {}}
            with mock.patch.object(paths, "CHAT_DB", self.db):
                self.assertEqual(self.payload(False, cfg)[0].get("chat_turns"), local, cfg)
                self.assertEqual(self.payload(True, cfg)[0].get("chat_turns"), linked, cfg)

    def test_a_broken_chat_database_does_not_break_the_payload(self):
        with open(self.db, "w") as f:
            f.write("this is not a database, " * 50)
        with mock.patch.object(paths, "CHAT_DB", self.db), redirect_stderr(io.StringIO()):
            st, _ = self.payload(False, {"defaults": {"chat_enabled": True}, "machines": {}})
        self.assertNotIn("chat_turns", st)

    def test_a_broken_card_does_not_break_the_payload(self):
        from hm import registry
        registry.component("broken", "Broken", 99)(lambda s: 1 / 0)
        try:
            st, _ = self.payload(False)
        finally:
            registry.COMPONENTS[:] = [c for c in registry.COMPONENTS if c.key != "broken"]
        card = next(c for c in st["cards"] if c["key"] == "broken")
        self.assertFalse(card["running"])
        self.assertIn("division by zero", card["detail"])


if __name__ == "__main__":
    unittest.main()
