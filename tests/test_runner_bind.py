"""Where the runner listens: runner_bind, the Tailscale wait, and never falling back to 0.0.0.0."""
import io
import socket
import unittest
from contextlib import ExitStack, redirect_stderr
from http.server import BaseHTTPRequestHandler
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import remote


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakePlatform(object):
    def __init__(self, default="tailscale"):
        self.ts, self.default = None, default
        self.lan = None

    def tailscale_ip(self):
        return self.ts

    def lan_ip(self):
        return self.lan

    def default_runner_bind(self):
        return self.default


class RunnerBindTest(unittest.TestCase):
    def setUp(self):
        self.p = FakePlatform()
        self.port = free_port()
        self.err = io.StringIO()
        self.stack = ExitStack()
        self.stack.enter_context(mock.patch.object(remote, "P", self.p))
        self.stack.enter_context(redirect_stderr(self.err))

    def tearDown(self):
        remote.stop_runner()
        remote._RUNNER["error"] = None
        self.stack.close()

    def sync(self, **s):
        remote.sync_runner(BaseHTTPRequestHandler, dict({"runner_enabled": True, "runner_port": self.port}, **s))
        return remote.runner_state()

    def test_waits_for_tailscale_and_never_falls_back(self):
        st = self.sync()
        self.assertFalse(st["listening"])
        self.assertIn("waiting for Tailscale", st["error"])
        self.sync()
        self.assertEqual(self.err.getvalue().count("waiting for Tailscale"), 1)  # logged once, retried quietly
        self.p.ts = "127.0.0.1"  # Tailscale comes up (loopback stands in for its address)
        st = self.sync()
        self.assertEqual((st["listening"], st["host"], st["error"]), (True, "127.0.0.1", None))
        self.p.ts = None  # and goes away again: the socket on its address stays
        self.assertTrue(self.sync()["listening"])

    def test_changing_bind_to_tailscale_closes_other_listeners(self):
        self.assertEqual(self.sync(runner_bind="127.0.0.1")["host"], "127.0.0.1")
        st = self.sync(runner_bind="tailscale")
        self.assertFalse(st["listening"])
        self.assertIn("waiting for Tailscale", st["error"])

    def test_lan_waits_for_an_address(self):
        st = self.sync(runner_bind="lan")
        self.assertFalse(st["listening"])
        self.assertEqual(st["error"], "waiting for a network address")
        self.sync(runner_bind="lan")
        self.assertEqual(self.err.getvalue().count("waiting for a network address"), 1)
        self.p.lan = "127.0.0.1"
        st = self.sync(runner_bind="lan")
        self.assertEqual((st["listening"], st["host"], st["error"]), (True, "127.0.0.1", None))

    def test_lan_follows_an_address_change(self):
        self.p.lan = "127.0.0.1"
        self.assertEqual(self.sync(runner_bind="lan")["host"], "127.0.0.1")
        self.p.lan = "localhost"
        st = self.sync(runner_bind="lan")
        self.assertEqual((st["listening"], st["host"]), (True, "localhost"))

    def test_lan_keeps_its_socket_while_the_network_is_away(self):
        self.p.lan = "127.0.0.1"
        self.assertTrue(self.sync(runner_bind="lan")["listening"])
        self.p.lan = None
        st = self.sync(runner_bind="lan")
        self.assertEqual((st["listening"], st["host"]), (True, "127.0.0.1"))

    def test_changing_bind_to_lan_closes_other_listeners(self):
        self.assertEqual(self.sync(runner_bind="127.0.0.1")["host"], "127.0.0.1")
        st = self.sync(runner_bind="lan")
        self.assertFalse(st["listening"])
        self.assertEqual(st["error"], "waiting for a network address")

    def test_a_port_that_doesnt_exist_is_told_and_doesnt_raise(self):
        st = self.sync(runner_bind="127.0.0.1", runner_port=99999)
        self.assertFalse(st["listening"])
        self.assertIn("99999", st["error"])

    def test_off_stops_it(self):
        self.assertTrue(self.sync(runner_bind="127.0.0.1")["listening"])
        st = self.sync(runner_enabled=False)
        self.assertEqual((st["listening"], st["error"]), (False, None))

    def test_platform_default(self):
        self.assertEqual(remote.runner_bind({"runner_bind": ""}), "tailscale")
        self.assertEqual(remote.runner_bind({"runner_bind": " 10.0.0.5 "}), "10.0.0.5")
        self.p.default = "0.0.0.0"
        self.assertEqual(remote.runner_bind({}), "0.0.0.0")
        from hm.platform.darwin import Darwin
        from hm.platform.linux import Linux
        self.assertEqual((Darwin().default_runner_bind(), Linux().default_runner_bind()), ("0.0.0.0", "tailscale"))


if __name__ == "__main__":
    unittest.main()
