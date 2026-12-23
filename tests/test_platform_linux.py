"""The Linux backend: parsing of /proc, ip, ss, systemctl and journalctl output, and the commands
it runs. Fixtures follow each tool's documented format (see tests/fixtures/linux/README.md)."""
import os
import tempfile
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm.platform import linux as linux_mod
from tests.fakes import FakeRun, fixture, linux_platform, patched_platform, patched_run

LINUX = {
    ("ip", "-j", "-4", "addr"): (0, fixture("linux/ip_j_addr.json")),
    ("tailscale", "ip", "-4"): (0, fixture("linux/tailscale_ip.txt")),
    ("ss", "-Hltnp"): (0, fixture("linux/ss_Hltnp.txt")),
    ("systemctl", "show", "ollama.service", "--no-pager", "-p", "LoadState"): (0, fixture("linux/systemctl_show_ollama.txt")),
    ("systemctl", "show", "ollama.service", "--no-pager", "-p", "Environment"): (0, fixture("linux/systemctl_show_ollama_env.txt")),
    ("systemctl", "show", "ollama.service", "--no-pager", "-p", "InvocationID"): (0, "InvocationID=5d1c0ffee"),
    ("systemctl", "--user", "show", "hermes-gateway.service"): (0, fixture("linux/systemctl_show_gateway.txt")),
    ("systemctl", "--user", "show", "brumesse.service"): (0, "LoadState=loaded\nUnitFileState=enabled"),
    ("loginctl", "show-user"): (0, "no"),
    ("journalctl", "_SYSTEMD_INVOCATION_ID=5d1c0ffee"): (0, fixture("linux/journal_server_config.txt")),
    ("ps", "-A"): (0, fixture("linux/ps_A.txt")),
}
MAC_ONLY = ("launchctl", "osascript", "sysctl", "pmset", "scutil", "sw_vers", "memory_pressure", "lsof",
            "ipconfig", "open", "defaults")


class LinuxTest(unittest.TestCase):
    def setUp(self):
        self.p = linux_platform()

    def fake(self, extra=None):
        table = dict(LINUX)
        table.update(extra or {})
        return patched_run(FakeRun(table))

    def test_paths_follow_xdg(self):
        self.assertEqual(self.p.paths["config"], "/home/me/.config/brumesse")
        self.assertEqual(self.p.paths["state"], "/home/me/.local/state/brumesse")
        self.assertEqual(self.p.paths["ollama_log"], "journal:ollama.service")

    def test_machine_info_and_memory(self):
        with self.fake():
            info, mem = self.p.machine_info(), self.p.memory()
        self.assertEqual(info, {"cpu": "Intel(R) Core(TM) i5-10500T CPU @ 2.30GHz (4 threads)",
                                "model": "HP HP EliteDesk 800 G6 Desktop Mini PC", "os": "Ubuntu 24.04.1 LTS",
                                "ram_gb": 15, "memory": "cpu"})
        self.assertEqual(mem, {"total_mb": 15779, "free_percent": 82, "swap_used_mb": 128.0})
        self.assertEqual(self.p.model_memory_mb(), 15779 - 3072)
        self.assertEqual(self.p.features, frozenset({"autostart"}))

    def test_lan_ip_skips_docker_and_tailscale(self):
        with self.fake():
            self.assertEqual(self.p.lan_ip(), "192.168.1.140")
            self.assertEqual(self.p.tailscale_ip(), "100.101.102.103")
        self.assertEqual(self.p.default_runner_bind(), "tailscale")

    def test_listeners(self):
        with self.fake() as fake:
            rows = self.p.listeners()
            ollama = self.p.listeners(11434)
        self.assertIn({"pid": None, "name": "", "family": "IPv4", "address": "127.0.0.1:11434"}, rows)
        self.assertIn({"pid": 3307, "name": "llama-server", "family": "IPv4", "address": "*:8080"}, rows)
        self.assertIn({"pid": 2211, "name": "python3", "family": "IPv4", "address": "100.101.102.103:8766"}, rows)
        self.assertIn({"pid": None, "name": "", "family": "IPv6", "address": "*:22"}, rows)
        self.assertIn({"pid": None, "name": "", "family": "IPv4", "address": "127.0.0.53:53"}, rows)
        self.assertEqual(fake.calls[-1], ["ss", "-Hltnp", "sport", "=", ":11434"])
        self.assertTrue(ollama)  # the fake answers the same table; the filter is ss's job
        with self.fake():
            self.assertEqual([r["pid"] for r in self.p.listeners(pids=[3307])], [3307])

    def test_service_states(self):
        with self.fake():
            self.assertEqual(self.p.service_state("ollama"),
                             {"installed": True, "running": True, "loaded": True, "pid": 1187})
            self.assertEqual(self.p.service_state("hermes-gateway"),
                             {"installed": True, "running": True, "loaded": True, "pid": 1420})
        with self.fake({("systemctl", "show", "ollama.service", "--no-pager", "-p", "LoadState"):
                        (0, "LoadState=not-found\nActiveState=inactive\nMainPID=0")}):
            self.assertEqual(self.p.service_state("ollama"),
                             {"installed": False, "running": False, "loaded": False, "pid": None})

    def test_a_crash_and_a_clean_stop_differ(self):
        for state, failed in (("failed", True), ("inactive", False), ("activating", None)):
            with self.fake({("systemctl", "show", "ollama.service"): (0, "ActiveState=" + state),
                            ("systemctl", "--user", "show", "hermes-gateway.service"): (0, "ActiveState=" + state)}):
                self.assertIs(self.p.service_failed("ollama"), failed)
                self.assertIs(self.p.service_failed("hermes-gateway"), failed)

    def test_temperatures_by_driver(self):
        """Hand-written to the kernel's hwmon interface, like the other fixtures here."""
        files = {"/hw/0/name": "coretemp", "/hw/0/temp1_input": "47000", "/hw/0/temp2_input": "51500",
                 "/hw/1/name": "nvme", "/hw/1/temp1_input": "38850", "/hw/2/name": "acpitz",
                 "/hw/2/temp1_input": "-273000", "/hw/2/temp2_input": "", "/hw/2/temp3_input": "27800"}
        with mock.patch.object(self.p, "read", lambda path: files[path] + "\n"), \
                mock.patch.object(self.p, "glob", lambda pattern: sorted(f for f in files if f.endswith("_input"))):
            self.assertEqual([(r["group"], r["c"]) for r in self.p.temperatures()],
                             [("CPU", 47.0), ("CPU", 51.5), ("SSD", 38.9), ("Other", 27.8)])

    def test_gateway_unit_name_per_hermes_home(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/home/me/.hermes"}):
            self.assertEqual(self.p.gateway_unit(), "hermes-gateway.service")
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/home/me/.hermes/profiles/work"}):
            self.assertEqual(self.p.gateway_unit(), "hermes-gateway-work.service")

    def test_service_env_from_systemd(self):
        with self.fake():
            env = self.p.service_env("ollama", ["OLLAMA_CONTEXT_LENGTH", "OLLAMA_HOST", "OLLAMA_NUM_PARALLEL"])
        self.assertEqual(env, {"OLLAMA_CONTEXT_LENGTH": "32768", "OLLAMA_HOST": "127.0.0.1:11434",
                               "OLLAMA_NUM_PARALLEL": ""})

    def test_server_config_from_the_current_run(self):
        with self.fake() as fake:
            line = self.p.service_log_find("ollama", "server config")
        self.assertIn("OLLAMA_CONTEXT_LENGTH:32768", line)
        self.assertIn("-g", fake.calls[-1])

    def test_ollama_control_needs_the_helper(self):
        with self.fake() as fake, mock.patch.object(linux_mod.os.path, "exists", lambda p: False):
            with self.assertRaises(RuntimeError) as e:
                self.p.service("ollama", "restart")
        self.assertIn("install-linux.sh --ollama", str(e.exception))
        self.assertFalse(any(c[0] == "sudo" for c in fake.calls))

    def test_ollama_control_through_sudo_without_password(self):
        helper = linux_mod.HELPER
        exists = lambda p: p == helper
        with self.fake({("sudo",): (0, "")}) as fake, mock.patch.object(linux_mod.os.path, "exists", exists):
            self.p.service("ollama", "restart")
            self.p.set_service_env("ollama", {"OLLAMA_KEEP_ALIVE": "30m", "OLLAMA_CONTEXT_LENGTH": "32768",
                                              "OLLAMA_KV_CACHE_TYPE": ""}, log=lambda m: None)
        sudo = [c for c in fake.calls if c[0] == "sudo"]
        self.assertEqual(sudo[0], ["sudo", "-n", helper, "restart"])
        self.assertEqual(sudo[1], ["sudo", "-n", helper, "env", "OLLAMA_CONTEXT_LENGTH=32768",
                                   "OLLAMA_KEEP_ALIVE=30m", "OLLAMA_KV_CACHE_TYPE="])
        with self.fake({("sudo",): (1, "sudo: a password is required")}), \
                mock.patch.object(linux_mod.os.path, "exists", exists):
            with self.assertRaises(RuntimeError) as e:
                self.p.service("ollama", "stop")
        self.assertIn("asked for a password", str(e.exception))

    def test_read_log_from_the_journal(self):
        with self.fake({("journalctl", "-u", "ollama.service"): (0, "line 1\nline 2")}) as fake:
            self.assertEqual(self.p.read_log("journal:ollama.service", 50), "line 1\nline 2")
        self.assertEqual(fake.calls[-1][:5], ["journalctl", "-u", "ollama.service", "-n", "50"])
        with self.fake({("journalctl", "--user"): (0, "")}):
            self.assertIn("systemd-journal group", self.p.read_log("journal-user:brumesse.service", 50))
        with self.fake({("journalctl", "-u"): (0, "-- No entries --\nHint: You are currently not seeing messages from other users and the system.")}):
            self.assertIn("systemd-journal group", self.p.read_log("journal:ollama.service", 50))
        with tempfile.NamedTemporaryFile("w", suffix=".log") as f:
            f.write("a\nb\n")
            f.flush()
            self.assertEqual(self.p.read_log(f.name, 1), "b")

    def test_spawn_runs_a_transient_user_unit(self):
        with self.fake({("systemd-run",): (0, ""),
                        ("systemctl", "--user", "show", "brumesse-llama.service"): (0, "MainPID=4242"),
                        ("systemctl", "--user", "reset-failed"): (1, "")}) as fake:
            pid = self.p.spawn("brumesse-llama", ["/usr/local/bin/llama-server", "-m", "/m.gguf"], "/tmp/l.log")
        self.assertEqual(pid, 4242)
        run = next(c for c in fake.calls if c[0] == "systemd-run")
        self.assertEqual(run[:5], ["systemd-run", "--user", "--unit=brumesse-llama", "--collect", "--quiet"])
        self.assertIn("StandardOutput=append:/tmp/l.log", run)
        self.assertEqual(run[run.index("--") + 1:], ["/usr/local/bin/llama-server", "-m", "/m.gguf"])
        with self.fake({("systemd-run",): (0, ""),
                        ("systemctl", "--user", "show", "brumesse-llama.service"): (0, "MainPID=0")}):
            with self.assertRaises(RuntimeError):
                self.p.spawn("brumesse-llama", ["x"], "/tmp/l.log")

    def test_autostart(self):
        with self.fake({("systemctl", "--user", "enable"): (0, "")}) as fake:
            st = self.p.autostart_state()
            said = []
            self.p.autostart(True, said.append)
        self.assertIn(["systemctl", "--user", "enable", "brumesse.service"], fake.calls)
        self.assertIn("enable-linger", said[-1])
        self.assertEqual((st["enabled"], st["supported"], st["linger"]), (True, True, False))
        self.assertIn("enable-linger", st["hint"])  # without linger it stops at logout: say how to fix


class LinuxProcessesTest(unittest.TestCase):
    def test_units_on_linux(self):
        from hm import ollama, processes
        with mock.patch.object(ollama, "http_json", mock.Mock(side_effect=OSError("refused"))), \
                patched_platform(linux_platform()), patched_run(FakeRun(LINUX)):
            units = {u["kind"]: u for u in processes.list_units({"ollama_api": "http://127.0.0.1:11434",
                                                                   "ollama_models": "/nonexistent"})}
        self.assertEqual(units["ollama-server"]["title"], "Ollama server (systemd)")
        self.assertTrue(units["ollama-server"]["managed"])
        self.assertEqual(units["llama-server"]["ports"], ["*:8080"])
        self.assertIn("gateway", units)
        self.assertTrue(units["manager"]["protected"])  # python3 -B .../manager.py serve


class LinuxStatusTest(unittest.TestCase):
    """The whole status payload built on the Linux backend: right numbers, no macOS commands."""

    def test_status_on_linux(self):
        from hm import ollama, paths, server, status  # noqa: F401  (server registers every card)
        from tests.fakes import temp_config
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(paths, "REMOTE_PATH", os.path.join(d, "remote.json")), \
                mock.patch.object(paths, "LLAMA_STATE", os.path.join(d, "llama.json")), \
                mock.patch.object(ollama, "http_json", mock.Mock(side_effect=OSError("refused"))), \
                temp_config({"defaults": {}, "machines": {}}), \
                patched_platform(linux_platform()), patched_run(FakeRun(LINUX)) as fake:
            st = status.status()
        ran = {c[0] for c in fake.calls}
        self.assertFalse(ran & set(MAC_ONLY), "macOS commands ran on Linux: %s" % (ran & set(MAC_ONLY)))
        self.assertEqual(st["memory"]["total_mb"], 15779)
        self.assertEqual(st["mac"]["cpu"], "Intel(R) Core(TM) i5-10500T CPU @ 2.30GHz (4 threads)")
        self.assertEqual(st["mac"]["macos"], "")
        self.assertEqual(st["features"], ["autostart"])
        self.assertIsNone(st["awake"])
        self.assertTrue(next(c for c in st["cards"] if c["key"] == "gateway")["running"])
        self.assertFalse([d for d in st["drift"] if d["where"] == "gpu"])

    def test_cli_status_on_linux(self):
        import io
        from contextlib import redirect_stdout
        from hm import cli, ollama, paths
        from tests.fakes import temp_config
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(paths, "REMOTE_PATH", os.path.join(d, "remote.json")), \
                mock.patch.object(paths, "LLAMA_STATE", os.path.join(d, "llama.json")), \
                mock.patch.object(ollama, "http_json", mock.Mock(side_effect=OSError("refused"))), \
                temp_config({"defaults": {}, "machines": {}}), \
                patched_platform(linux_platform()), patched_run(FakeRun(LINUX)), redirect_stdout(out):
            cli.print_status()
        self.assertIn("RAM 15 GB   free 82%   swap 128.0 MB", out.getvalue())
        self.assertIn("[ollama env] OLLAMA_NUM_PARALLEL: have (unset), want 1", out.getvalue())
        self.assertNotIn("stay awake", out.getvalue())


if __name__ == "__main__":
    unittest.main()
