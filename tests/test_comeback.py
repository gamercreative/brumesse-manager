"""Brumesse herself after a crash: who brings her back, when nobody does, and when that ends."""
import os
import subprocess
import sys
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import comeback, health_store, lifecycle, server
from hm.platform.darwin import Darwin
from tests.fakes import FakeRun, linux_platform, patched_run
from tests.test_health import T0, HealthCase


class AppWatchTest(HealthCase):
    def setUp(self):
        super().setUp()
        self.running, self.app, self.opened = {100}, 100, 0
        self.p.app_pid = lambda: self.app
        self.p.open_app = self.open_app
        self.stack.enter_context(mock.patch.object(comeback, "_alive", lambda pid: pid in self.running))
        self.stack.enter_context(mock.patch.object(comeback, "_say", lambda msg: None))
        self.watch, self.comes_up = comeback.AppWatch(100), True

    def open_app(self):
        self.opened += 1
        if self.comes_up:
            self.app = 100 + self.opened
            self.running = {self.app}

    def crash(self):
        self.running, self.app = set(), None

    def looks(self, seconds):
        for _ in range(0, seconds, comeback.LOOK_EVERY):
            self.t += comeback.LOOK_EVERY
            self.watch.look(self.t)

    def test_a_crashed_app_is_opened_once_and_followed(self):
        self.looks(60)
        self.assertEqual(self.opened, 0)
        self.crash()
        self.looks(60)
        self.assertEqual((self.opened, self.watch.pid), (1, 101))
        self.assertEqual(self.p.sent, [])  # it is back, so nobody is called

    def test_an_app_you_opened_yourself_is_followed(self):
        self.crash()
        self.running, self.app = {555}, 555
        self.looks(10)
        self.assertEqual((self.opened, self.watch.pid), (0, 555))

    def test_it_gives_up_and_calls_once(self):
        for _ in range(6):
            self.crash()
            self.looks(60)
        self.assertEqual(self.opened, 3)
        self.assertEqual(self.p.sent, ["Brumesse's window needs you"])
        self.running, self.app = {555}, 555  # you opened it
        self.looks(10)
        self.assertEqual(health_store.open_alerts(), [])
        self.crash()
        self.looks(10)
        self.assertEqual(self.opened, 4)

    def test_an_app_that_never_appears_counts_too(self):
        self.comes_up = False
        self.crash()
        self.looks(600)
        self.assertEqual((self.opened, len(self.p.sent)), (3, 1))

    def test_ten_good_minutes_start_the_count_again(self):
        for _ in range(5):
            self.crash()
            self.looks(comeback.HEALTHY_AFTER + 60)
        self.assertEqual((self.opened, self.p.sent), (5, []))


class ReturnTest(HealthCase):
    def serve(self, **kw):
        with mock.patch.object(server, "ThreadingHTTPServer"), mock.patch.object(server.remote, "sync_runner"), \
                mock.patch.object(server, "_sync_chat"), mock.patch.object(server.threading, "Thread"), \
                mock.patch.object(server.LocalHandler, "app_server", False), \
                mock.patch.object(lifecycle, "start_background") as background, \
                mock.patch.object(comeback, "watch_app") as watch, mock.patch.object(comeback, "_say"):
            server.serve(1, **kw)
            return background.call_args[1]["on_launch"], watch.call_args, server.LocalHandler.app_server

    def test_start_all_runs_at_a_start_but_not_after_a_crash(self):
        self.assertEqual(self.serve(), (True, None, False))
        self.assertEqual(self.serve(app_pid=7, again=True), (False, mock.call(7), True))


class PlatformTest(unittest.TestCase):
    def test_linux_knows_a_restart_by_systemd(self):
        me = str(os.getpid())
        for pid, count, back in ((me, "2", True), (me, "0", False), ("1", "2", False)):  # 1: started by hand beside it
            run = FakeRun({("systemctl", "--user", "show"): (0, "MainPID=%s\nNRestarts=%s" % (pid, count))})
            with patched_run(run):
                self.assertIs(linux_platform().came_back(), back)
        with patched_run(FakeRun({})):
            self.assertIs(linux_platform().came_back(), False)

    def test_the_mac_app_opens_as_at_login(self):
        p = Darwin(home="/Users/me")
        with patched_run(FakeRun({("open",): (0, ""), ("pgrep", "-f"): (0, "42")})) as fake:
            p.open_app()
            self.assertEqual(p.app_pid(), 42)
        self.assertEqual(fake.calls[0], ["open", "-g", "-j", "-a", "/Users/me/Applications/Brumesse.app", "--args", "--hidden"])
        with patched_run(FakeRun({("open",): (1, "no such app")})), self.assertRaises(RuntimeError):
            p.open_app()


class HeaderTest(unittest.TestCase):
    def test_only_an_apps_server_says_its_pid(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.LocalHandler)
        threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True).start()
        host = "127.0.0.1:%d" % srv.server_address[1]
        try:
            for on, pid in ((False, None), (True, str(os.getpid()))):
                with mock.patch.object(server.LocalHandler, "app_server", on), \
                        mock.patch.object(server, "ALLOWED_HOSTS", {host}):
                    c = http.client.HTTPConnection(host, timeout=5)
                    c.request("GET", "/")
                    self.assertEqual(c.getresponse().getheader("X-Brumesse-Pid"), pid)
                    c.close()
        finally:
            srv.shutdown()
            srv.server_close()


class AliveTest(unittest.TestCase):
    def test_alive(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertFalse(comeback._alive(p.pid))
        self.assertTrue(comeback._alive(os.getpid()))


if __name__ == "__main__":
    unittest.main()
