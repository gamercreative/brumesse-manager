"""Settings layers and the one-time move of config.json out of the repo."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import cli, config, llama, ollama, paths, settings_form
from tests.fakes import save_in_between, temp_config

CFG = {
    "defaults": {"model": "qwen3.5:9b", "context": 65536},
    "machines": {
        "test-machine": {"context": 98304, "llama_presets": {"qwen4": {"model": "~/models/q4.gguf"}}},
        "other-machine": {"model": "other:1b", "runner_enabled": True},
    },
}

CHILD = """
import sys
from hm import config, paths
paths.CONFIG_PATH = sys.argv[1]
key, lost = sys.argv[2], 0
config.settings()
print("ready", flush=True)
sys.stdin.readline()
for i in range(1, 41):
    if i > 1 and config.settings()[key] != i - 1:
        lost += 1  # only this process changes this key, so the other one undid it
    config.update_settings(**{key: i})
print(lost, flush=True)
"""


def _tracked_then_untracked_config():
    """A repo whose history holds config.json: it was tracked, then untracked, so git removed it."""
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

    def test_git_history_of_other_machines_is_ignored(self):
        with temp_config(None, machine="someone-elses-box") as path:
            _tracked_then_untracked_config()
            self.assertIsNone(config.migrate_config())
            self.assertEqual(config.settings(), config.DEFAULTS)
            self.assertFalse(os.path.exists(path))

    def test_nothing_in_git_is_remembered(self):
        with temp_config(None, machine="someone-elses-box"):
            _tracked_then_untracked_config()
            with mock.patch.object(config, "run", wraps=config.run) as run:
                config.settings()
                calls = run.call_count
                config.settings()
                config.settings()
                self.assertEqual(run.call_count, calls)
                self.assertGreaterEqual(calls, 1)


class LockTest(unittest.TestCase):
    def _update_after(self, barrier, changes):
        barrier.wait()
        config.update_settings(**changes)

    def test_two_threads_never_lose_a_change(self):
        lost = 0
        with temp_config({"defaults": {}, "machines": {}}):
            for i in range(1, 41):
                barrier = threading.Barrier(2)
                threads = [threading.Thread(target=self._update_after, args=(barrier, {"context": i})),
                           threading.Thread(target=self._update_after, args=(barrier, {"num_parallel": i}))]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                s = config.settings()
                if s["context"] != i or s["num_parallel"] != i:
                    lost += 1
        self.assertEqual(lost, 0)

    def test_two_processes_never_lose_a_change(self):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                json.dump({"defaults": {}, "machines": {}}, f)
            procs = [subprocess.Popen([sys.executable, "-c", CHILD, path, key], cwd=repo,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                     for key in ("context", "max_loaded_models")]
            try:
                for p in procs:
                    self.assertEqual(p.stdout.readline().strip(), "ready")
                for p in procs:
                    p.stdin.write("\n")
                    p.stdin.flush()
                total = 0
                for p in procs:
                    out, _ = p.communicate(timeout=60)
                    total += int(out.strip())
            finally:
                for p in procs:
                    if p.poll() is None:
                        p.kill()
                        p.wait()
        self.assertEqual(total, 0)

    def test_the_lock_is_reentrant(self):
        errors = []

        def hold_and_write():
            try:
                with config.settings_lock():
                    config.update_settings(keep_alive="5m")
            except BaseException as e:
                errors.append(e)

        with temp_config({"defaults": {}, "machines": {}}):
            thread = threading.Thread(target=hold_and_write, daemon=True)
            thread.start()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            if errors:
                raise errors[0]
            self.assertEqual(config.settings()["keep_alive"], "5m")

    def test_every_caller_holds_the_lock_from_read_to_write(self):
        start = {"llama_presets": {"a": {}, "b": {}}, "llama_preset": "a", "chat_repos": {"old": {"path": "/x"}}}
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q", repo], check=True, capture_output=True)
            callers = [
                ("runner on", cli, lambda: cli.runner_cmd(["runner", "on"])),
                ("chat repo add", cli, lambda: cli.chat_cmd(["chat", "repo", "add", "demo", repo])),
                ("chat repo remove", cli, lambda: cli.chat_cmd(["chat", "repo", "remove", "old"])),
                ("save a preset", llama, lambda: llama.save_preset("c", {})),
                ("delete a preset", llama, lambda: llama.delete_preset("b")),
                ("use a preset", llama, lambda: llama.use(lambda msg: None, "b")),
                ("the Hermes model", ollama, lambda: ollama.set_hermes_model(lambda msg: None, "other:1b")),
                ("the settings form", settings_form, lambda: settings_form.save({"keep_alive": "5m"})),
            ]
            for name, module, call in callers:
                with self.subTest(name), temp_config({"defaults": {}, "machines": {"test-machine": dict(start)}}), \
                        mock.patch.object(cli, "_listening", return_value=False), mock.patch.object(llama, "start"), \
                        contextlib.redirect_stdout(io.StringIO()):
                    before = config.settings()
                    with save_in_between(module, context=4096):
                        call()
                    after = config.settings()
                    self.assertEqual(after.pop("context"), 4096, "the other save was undone")
                    before.pop("context")
                    self.assertNotEqual(after, before, "its own change is missing")


if __name__ == "__main__":
    unittest.main()
