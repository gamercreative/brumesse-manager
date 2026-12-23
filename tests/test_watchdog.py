"""The watchdog: what it restarts, what it leaves alone, and when it gives up."""
import contextlib
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import health_store, hermes, llama, ollama, paths, supervise, watchdog
from hm.jobs import Job
from hm.platform.base import Platform
from tests.fakes import patched_platform, temp_config

FAKE_LLAMA = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"status": "ok"}')
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


class NowJob(Job):
    """Runs the action at once, so a test sees its result on the next line."""

    def start(self, name, fn):
        if self.running:
            return False
        self.name, self.lines, self.running, self.ok = name, [], True, None
        self._run(fn)
        return True


class FakeService(watchdog.Service):
    key, label = "ollama", "Ollama"

    def __init__(self):
        super().__init__()
        self.now_is, self.starts, self.fails = "ok", [], False

    def look(self, s):
        return self.now_is

    def start(self, log, hung):
        self.starts.append(hung)
        if self.fails:
            raise RuntimeError("no luck")
        self.save(want=True, gave_up=False)


class WatchdogCase(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        d = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.dir = d
        for name, file in (("SERVICES_STATE", "services.json"), ("LLAMA_STATE", "llama.json"),
                           ("HEALTH_DB", "health.db"), ("LLAMA_LOG", "llama.log"), ("LOG_DIR", ".")):
            self.stack.enter_context(mock.patch.object(paths, name, os.path.join(d, file)))
        self.job = NowJob()
        self.stack.enter_context(mock.patch.object(watchdog, "JOB", self.job))
        self.t = time.time()

    def looks(self, svc, n, every=10):
        with mock.patch.object(watchdog, "SERVICES", [svc]):
            for _ in range(n):
                self.t += every
                watchdog.tick(self.t)

    def titles(self):
        return [a["title"] for a in health_store.alerts()]


class DecisionTest(WatchdogCase):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(temp_config({"defaults": {}, "machines": {}}))
        self.svc = FakeService()
        self.svc.save(want=True)

    def test_silence_restarts_only_after_enough_looks_in_a_row(self):
        self.svc.now_is = "silent"
        self.looks(self.svc, self.svc.silent_max - 1)
        self.svc.now_is = "ok"
        self.looks(self.svc, 1)
        self.svc.now_is = "silent"
        self.looks(self.svc, self.svc.silent_max - 1)
        self.assertEqual(self.svc.starts, [])
        self.looks(self.svc, 1)
        self.assertEqual(self.svc.starts, [True])
        self.assertEqual(self.titles(), ["Ollama was restarted"])
        self.assertEqual(health_store.open_alerts(), [])

    def test_loading_or_another_server_is_never_restarted(self):
        for how in ("busy", "other"):
            self.svc.now_is = how
            self.looks(self.svc, 50)
        self.assertEqual(self.svc.starts, [])

    def test_a_sleep_or_a_job_starts_the_count_again(self):
        self.svc.now_is = "silent"
        self.looks(self.svc, 5)
        self.looks(self.svc, 1, every=3600)
        self.looks(self.svc, 3)
        self.job.running = True
        self.looks(self.svc, 1)
        self.job.running = False
        self.looks(self.svc, 5)
        self.assertEqual(self.svc.starts, [])

    def test_what_nobody_asked_for_is_left_alone(self):
        self.svc.save(want=False)
        self.svc.now_is = "gone"
        self.looks(self.svc, 50)
        self.assertEqual(self.svc.starts, [])

    def test_the_switch_turns_it_off(self):
        self.svc.now_is = "gone"
        with temp_config({"defaults": {"watchdog": False}, "machines": {}}):
            self.looks(self.svc, 50)
        self.assertEqual(self.svc.starts, [])

    def test_stopped_in_its_own_app_stays_stopped(self):
        self.looks(self.svc, 1)
        self.svc.now_is = "stopped"
        self.looks(self.svc, 10)
        self.assertEqual(self.svc.starts, [])
        self.assertFalse(self.svc.load()["want"])
        self.assertEqual(self.titles(), ["Ollama was stopped"])

    def test_gives_up_when_restarts_do_not_last(self):
        self.svc.now_is = "gone"
        self.looks(self.svc, 100)
        self.assertEqual(len(self.svc.starts), watchdog.MAX_TRIES)
        st = self.svc.load()
        self.assertEqual((st["want"], st["gave_up"]), (False, True))
        self.assertEqual([a["title"] for a in health_store.open_alerts()], ["Ollama needs you"])
        self.svc.save(want=True, gave_up=False)  # you start it again
        self.svc.now_is = "ok"
        self.looks(self.svc, 1)
        self.assertEqual(health_store.open_alerts(), [])

    def test_slow_failures_also_end_in_giving_up(self):
        """Each try runs for five minutes first: never three in ten minutes, and still hopeless."""
        for _ in range(watchdog.MAX_TRIES + 1):
            self.svc.now_is = "ok"
            self.looks(self.svc, 30)
            self.svc.now_is = "gone"
            self.looks(self.svc, self.svc.gone_max)
        self.assertEqual(len(self.svc.starts), watchdog.MAX_TRIES)
        self.assertTrue(self.svc.load()["gave_up"])

    def test_ten_healthy_minutes_forget_earlier_restarts(self):
        for _ in range(6):
            self.svc.now_is = "gone"
            self.looks(self.svc, self.svc.gone_max)
            self.svc.now_is = "ok"
            self.looks(self.svc, 62)
        self.assertEqual(len(self.svc.starts), 6)
        self.assertFalse(self.svc.load().get("gave_up"))

    def test_a_failed_restart_is_tried_again_and_counts(self):
        """Before, one failed restart was the last, and nobody heard about it."""
        self.looks(self.svc, 1)
        self.svc.now_is, self.svc.fails = "gone", True
        self.looks(self.svc, self.svc.gone_max)
        self.svc.now_is = "stopped"  # our own attempt left it neatly stopped
        self.looks(self.svc, 50)
        self.assertEqual(len(self.svc.starts), watchdog.MAX_TRIES)
        self.assertTrue(self.svc.load()["gave_up"])

    def test_stop_during_a_failing_restart_wins(self):
        def start(log, hung):
            supervise.save("ollama", want=False, stopped=time.time())  # `manager.py stop` in a terminal
            raise RuntimeError("it went away")
        self.svc.start = start
        self.svc.now_is = "gone"
        self.looks(self.svc, 20)
        self.assertFalse(self.svc.load()["want"])
        self.assertFalse(self.svc.load().get("gave_up"))


class RealProcess(Platform):
    """Starts a small HTTP server in place of llama-server, and lists it as one."""

    def __init__(self, home):
        super().__init__(home)
        self.procs = []

    def spawn(self, unit, argv, log_path, cwd=None):
        port = argv[argv.index("--port") + 1]
        p = subprocess.Popen([sys.executable, "-c", FAKE_LLAMA, port])
        self.procs.append((p, " ".join(argv)))
        return p.pid

    def processes(self):
        return [{"pid": p.pid, "ppid": 1, "uptime": "1", "mem_mb": 1, "cmd": cmd} for p, cmd in self.procs if p.poll() is None]

    def listeners(self, port=None, pids=None):
        return []


class PausedLlamaTest(WatchdogCase):
    def test_a_paused_llama_is_noticed_and_replaced(self):
        exe, model = os.path.join(self.dir, "llama-server"), os.path.join(self.dir, "m.gguf")
        for path in (exe, model):
            open(path, "w").close()
        os.chmod(exe, 0o755)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        platform = RealProcess(self.dir)
        real_sleep = time.sleep
        for cm in (temp_config({"defaults": {"llama_server": exe, "exclusive_engines": False, "llama_preset": "p",
                                             "llama_presets": {"p": {"model": model, "port": port}}}, "machines": {}}),
                   patched_platform(platform), mock.patch.object(watchdog, "PROBE_TIMEOUT", 0.3),
                   mock.patch.object(time, "sleep", lambda s: real_sleep(s / 10))):
            self.stack.enter_context(cm)
        alive = mock.patch.object(llama, "_alive", lambda pid: any(r["pid"] == pid for r in platform.processes()))
        self.stack.enter_context(alive)
        svc = watchdog.Llama()
        try:
            llama.start(lambda m: None)
            first = llama.load_state()["pid"]
            self.looks(svc, 3)
            self.assertEqual(svc.how, "ok")
            os.kill(first, signal.SIGSTOP)
            self.looks(svc, svc.silent_max - 1)
            self.assertEqual((svc.how, llama.load_state()["pid"]), ("silent", first))
            self.looks(svc, 1)
            st = llama.load_state()
            self.assertNotEqual(st["pid"], first)
            self.assertEqual((st["want"], st["tries"]), (True, 1))
            self.looks(svc, 1)
            self.assertEqual(svc.how, "ok")
            self.assertEqual([r["pid"] for r in llama.procs()], [st["pid"]])
        finally:
            for p, _ in platform.procs:
                if p.poll() is None:
                    p.kill()
                p.wait()


class LookTest(WatchdogCase):
    """How each service is judged."""

    def look(self, svc, code, s=None):
        with mock.patch.object(watchdog, "http_status", return_value=code):
            return svc.look(s or {"ollama_api": "http://127.0.0.1:11434"})

    def test_llama(self):
        svc = watchdog.Llama()
        llama.save_state(pid=7)
        mine, other = {"pid": 7, "cmd": "llama-server --port 9"}, {"pid": 8, "cmd": "llama-server"}
        for rows, code, how in (([], None, "gone"), ([other], 200, "other"), ([mine, other], None, "other"),
                                ([mine], 200, "ok"), ([mine], 503, "busy"), ([mine], None, "silent")):
            with mock.patch.object(llama, "procs", return_value=rows):
                self.assertEqual(self.look(svc, code), how, (rows, code))

    def test_a_llama_that_writes_its_log_is_busy(self):
        svc = watchdog.Llama()
        llama.save_state(pid=7)
        with mock.patch.object(llama, "procs", return_value=[{"pid": 7, "cmd": "llama-server"}]):
            self.look(svc, 200)
            with open(paths.LLAMA_LOG, "a") as f:
                f.write("prompt processing progress\n")
            self.assertEqual(self.look(svc, None), "busy")
            self.assertEqual(self.look(svc, None), "silent")

    def test_ollama(self):
        svc, p = watchdog.Ollama(), Platform(self.dir)
        with patched_platform(p), mock.patch.object(ollama, "server_pid", return_value=None):
            for failed, how in ((True, "gone"), (None, "gone"), (False, "stopped")):
                with mock.patch.object(p, "service_failed", return_value=failed):
                    self.assertEqual(self.look(svc, None), how)
        with mock.patch.object(ollama, "server_pid", return_value=5):
            for foreign, how in ((None, "silent"), ({"takes_api": False}, "silent"), ({"takes_api": True}, "other")):
                with mock.patch.object(ollama, "foreign_server", return_value=foreign):
                    self.assertEqual(self.look(svc, None), how)
            self.assertEqual(self.look(svc, None, {"ollama_api": "http://10.0.0.5:11434"}), "ok")

    def test_a_gateway_without_an_api_server_is_not_hung(self):
        svc = watchdog.Gateway()
        with mock.patch.object(hermes, "gateway_state", return_value={"pid": 5}):
            self.assertEqual(self.look(svc, None), "ok")
            self.assertEqual(self.look(svc, 404), "ok")
            self.assertEqual(self.look(svc, None), "silent")
        with mock.patch.object(hermes, "gateway_state", return_value={"pid": 6}):
            self.assertEqual(self.look(svc, None), "ok")


class WantTest(WatchdogCase):
    """Start and Stop in Brumesse decide what is watched."""

    def test_gateway(self):
        states = iter([{"installed": True, "running": False, "pid": None}])
        up = {"installed": True, "running": True, "pid": 5}
        with mock.patch.object(hermes, "gateway_state", side_effect=lambda: next(states, up)), \
                mock.patch.object(hermes, "run", return_value=(0, "")):
            hermes.gateway_start(lambda m: None)
            self.assertTrue(supervise.load("gateway")["want"])
            hermes.gateway_stop(lambda m: None)
        self.assertFalse(supervise.load("gateway")["want"])

    def test_ollama(self):
        self.stack.enter_context(temp_config({"defaults": {}, "machines": {}}))
        p = Platform(self.dir)
        with patched_platform(p), mock.patch.object(p, "service_state", return_value={"pid": 5, "loaded": True}), \
                mock.patch.object(ollama, "apply_env"), mock.patch.object(ollama, "require_app_answers"), \
                mock.patch.object(ollama, "foreign_server", return_value=None), mock.patch.object(p, "service"):
            ollama.start(lambda m: None)
            self.assertTrue(supervise.load("ollama")["want"])
            ollama.stop(lambda m: None)
        self.assertFalse(supervise.load("ollama")["want"])


if __name__ == "__main__":
    unittest.main()
