"""Settings layers and the one-time move of config.json out of the repo."""
import json
import os
import subprocess
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import config, paths
from tests.fakes import temp_config

CFG = {
    "defaults": {"model": "qwen3.5:9b", "context": 65536},
    "machines": {
        "test-machine": {"context": 98304, "llama_presets": {"qwen4": {"model": "~/models/q4.gguf"}}},
        "other-machine": {"model": "other:1b", "runner_enabled": True},
    },
}


class LayersTest(unittest.TestCase):
    def test_defaults_then_shared_then_this_machine(self):
        with temp_config(CFG):
            s = config.settings()
        self.assertEqual(s["model"], "qwen3.5:9b")           # shared defaults beat built-ins
        self.assertEqual(s["context"], 98304)                # this machine beats shared defaults
        self.assertEqual(s["kv_cache_type"], config.DEFAULTS["kv_cache_type"])  # built-in
        self.assertFalse(s["runner_enabled"])                # another machine's value never leaks
        self.assertIn("qwen4", s["llama_presets"])

    def test_save_writes_only_differences_under_this_machine(self):
        with temp_config(CFG) as path:
            config.save_settings(dict(config.settings(), keep_alive="forever"))
            with open(path) as f:
                saved = json.load(f)
        mine = saved["machines"]["test-machine"]
        self.assertEqual(mine["keep_alive"], "forever")
        self.assertEqual(mine["context"], 98304)
        self.assertNotIn("model", mine)                       # equal to the shared default: not repeated
        self.assertEqual(saved["machines"]["other-machine"], CFG["machines"]["other-machine"])
        self.assertEqual(saved["defaults"], CFG["defaults"])

    def test_unknown_keys_are_not_saved(self):
        with temp_config(CFG) as path:
            config.save_settings(dict(config.settings(), injected="x"))
            with open(path) as f:
                self.assertNotIn("injected", json.load(f)["machines"]["test-machine"])

    def test_missing_everything_gives_built_in_defaults(self):
        with temp_config(None):
            s = config.settings()
        self.assertEqual(s, config.DEFAULTS)


class MigrateTest(unittest.TestCase):
    def test_moves_the_repo_file_once_and_keeps_presets(self):
        with temp_config(None) as path:
            os.makedirs(os.path.dirname(paths.LEGACY_CONFIG_PATH))
            with open(paths.LEGACY_CONFIG_PATH, "w") as f:
                json.dump(CFG, f)
            self.assertEqual(config.migrate_config(), paths.LEGACY_CONFIG_PATH)
            self.assertIn("qwen4", config.settings()["llama_presets"])
            self.assertFalse(os.path.exists(paths.LEGACY_CONFIG_PATH))
            self.assertTrue(os.path.exists(paths.LEGACY_CONFIG_PATH + ".moved"))
            self.assertIsNone(config.migrate_config())         # second run: nothing to do
            with open(path) as f:
                self.assertEqual(json.load(f), CFG)

    def test_never_overwrites_existing_settings(self):
        with temp_config({"defaults": {"model": "kept"}, "machines": {}}):
            os.makedirs(os.path.dirname(paths.LEGACY_CONFIG_PATH))
            with open(paths.LEGACY_CONFIG_PATH, "w") as f:
                json.dump(CFG, f)
            self.assertIsNone(config.migrate_config())
            self.assertEqual(config.settings()["model"], "kept")
            self.assertTrue(os.path.exists(paths.LEGACY_CONFIG_PATH))

    def test_recovers_from_git_after_a_pull_deleted_it(self):
        """The Pro's case: config.json was tracked, then untracked upstream, so git removed it."""
        with temp_config(None):
            repo = paths.PROJECT_DIR
            os.makedirs(repo)

            def git(*a):
                subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                               check=True, capture_output=True)
            git("init", "-q")
            with open(paths.LEGACY_CONFIG_PATH, "w") as f:
                json.dump(CFG, f)
            git("add", "config.json")
            git("commit", "-qm", "tracked")
            git("rm", "-q", "config.json")
            git("commit", "-qm", "untrack")
            self.assertEqual(config.migrate_config(), "git history")
            self.assertEqual(config.settings()["context"], 98304)

    def test_no_source_leaves_nothing_behind(self):
        with temp_config(None) as path:
            self.assertIsNone(config.migrate_config())
            self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
