"""llama.cpp presets: values from the window are coerced or refused, and a linked machine can't
reach outside the model folders."""
import os
import tempfile
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import config, llama, paths
from tests.fakes import temp_config


class CleanTest(unittest.TestCase):
    def test_coerces_numbers_and_flags(self):
        p = llama.clean_preset({"port": "8081", "ctx": "32768.0", "temp": "0.7", "top_k": "20",
                                "jinja": 1, "cache_k": "", "gpu_layers": " "})
        self.assertEqual((p["port"], p["ctx"], p["temp"], p["top_k"]), (8081, 32768, 0.7, 20))
        self.assertIs(p["jinja"], True)
        self.assertEqual(p["cache_k"], "f16")
        self.assertEqual(p["gpu_layers"], "")

    def test_ignores_unknown_keys(self):
        self.assertNotIn("evil", llama.clean_preset({"evil": "--rpc 1.2.3.4"}))

    def test_refuses_bad_values(self):
        for bad in ({"port": "0"}, {"port": "x"}, {"ctx": "100"}, {"parallel": "64"},
                    {"cache_k": "q9"}, {"flash_attn": "maybe"}, {"host": "a b"}, {"host": "$(id)"},
                    {"load_mode": "MMAP;rm"}, {"temp": "hot"}, {"temp": "nan"}, {"top_p": float("inf")},
                    {"top_k": "1e999"}, {"ctx": "inf"}, {"extra_args": "--x 'unclosed"}):
            with self.assertRaises(RuntimeError, msg=str(bad)):
                llama.clean_preset(bad)


class RemoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.models = os.path.join(self.tmp.name, "models")
        os.makedirs(self.models)
        self.s = {"models_dir": self.models}
        self.ollama = mock.patch.object(paths, "OLLAMA_MODELS", os.path.join(self.tmp.name, "ollama"))
        self.ollama.start()

    def tearDown(self):
        self.ollama.stop()
        self.tmp.cleanup()

    def preset(self, **kw):
        return llama.clean_preset(kw)

    def test_model_inside_the_models_folder_is_fine(self):
        llama.check_remote_preset(self.s, self.preset(model=os.path.join(self.models, "a.gguf")), None)

    def test_model_outside_is_refused(self):
        for path in ("/etc/passwd", os.path.join(self.models, "..", "x.gguf"), "~/.ssh/id_ed25519"):
            with self.assertRaises(RuntimeError, msg=path):
                llama.check_remote_preset(self.s, self.preset(model=path), None)

    def test_symlink_out_of_the_folder_is_refused(self):
        link = os.path.join(self.models, "link.gguf")
        os.symlink("/etc/hosts", link)
        with self.assertRaises(RuntimeError):
            llama.check_remote_preset(self.s, self.preset(model=link), None)

    def test_unchanged_model_outside_is_allowed(self):
        """A preset made on the machine itself may point anywhere; a linked one may still edit it."""
        old = self.preset(model="/opt/big.gguf")
        llama.check_remote_preset(self.s, self.preset(model="/opt/big.gguf", ctx=65536), old)

    def test_extra_arguments_only_on_the_machine(self):
        with self.assertRaises(RuntimeError):
            llama.check_remote_preset(self.s, self.preset(extra_args="--log-file /tmp/x"), None)
        old = self.preset(extra_args="--metrics")
        llama.check_remote_preset(self.s, self.preset(extra_args="--metrics"), old)

    def test_save_from_a_linked_machine_goes_through_the_check(self):
        with temp_config({"defaults": {"models_dir": self.models}, "machines": {}}):
            with self.assertRaises(RuntimeError):
                llama.save_preset("x", {"model": "/etc/passwd"}, remote=True)
            llama.save_preset("ok", {"model": os.path.join(self.models, "a.gguf")}, remote=True)
            self.assertEqual(config.settings()["llama_preset"], "ok")

    def test_preset_names(self):
        with temp_config({"defaults": {}, "machines": {}}):
            for bad in ("", "../x", "a/b", "x" * 61):
                with self.assertRaises(RuntimeError, msg=bad):
                    llama.save_preset(bad, {})


if __name__ == "__main__":
    unittest.main()
