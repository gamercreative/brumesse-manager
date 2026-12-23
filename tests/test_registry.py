"""Action scopes: what a linked machine may run, checked on the real registrations."""
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import registry, server  # noqa: F401  (importing server registers every action)

# Things only the machine itself may do: passwords, system settings, login items, Hermes config,
# deleting files, killing processes, Start all / Stop all.
SYSTEM_ONLY = {"gpu", "awake:on", "awake:off", "login:on", "login:off", "apply", "up", "down",
               "start:desktop", "stop:desktop", "restart:desktop"}
# The engine actions the README promises a linked machine.
ENGINE = {"start:llama", "stop:llama", "restart:llama", "llama:use",
          "start:ollama", "stop:ollama", "restart:ollama",
          "start:gateway", "stop:gateway", "restart:gateway"}


class ScopeTest(unittest.TestCase):
    def test_system_actions_are_never_remote(self):
        for name in SYSTEM_ONLY & set(registry.ACTIONS):
            self.assertFalse(registry.allowed(name, remote=True), name)
            self.assertTrue(registry.allowed(name, remote=False), name)

    def test_engine_actions_are_remote(self):
        for name in ENGINE:
            self.assertIn(name, registry.ACTIONS)
            self.assertTrue(registry.allowed(name, remote=True), name)

    def test_remote_caps_are_exactly_the_engine_scope(self):
        engine = sorted(n for n, a in registry.ACTIONS.items() if a.scope == "engine")
        self.assertEqual(registry.caps(remote=True), engine)
        self.assertEqual(registry.caps(remote=False), sorted(registry.ACTIONS))

    def test_unknown_action_is_refused(self):
        self.assertFalse(registry.allowed("rm -rf", remote=False))

    def test_argument_rules(self):
        use = registry.ACTIONS["llama:use"]
        self.assertTrue(use.check_arg("qwen4 (ollama)"))
        for bad in ("", "../etc", "a;b", "x" * 61, "-rf", "qwen\n"):
            self.assertFalse(use.check_arg(bad), bad)

    def test_remote_routes_never_include_settings_or_keys(self):
        remote_paths = {path for (method, path), (fn, ok) in server.ROUTES.items() if ok}
        for path in ("/api/settings", "/api/devices", "/api/devices/add", "/api/devices/rights",
                     "/api/devices/revoke", "/api/devices/link",
                     "/api/form", "/api/clients/qwen", "/api/clients/hermes"):
            self.assertNotIn(path, remote_paths)
            self.assertIn(path, {p for _, p in server.ROUTES})


if __name__ == "__main__":
    unittest.main()
