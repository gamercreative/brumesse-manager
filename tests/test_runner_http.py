"""The runner over real HTTP on loopback: signing, scopes and what a linked machine gets back."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import paths, remote, server
from tests.fakes import FakeRun, fixture, patched_run

KEY = "runner-test-key"


class RunnerHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.remote_path = mock.patch.object(paths, "REMOTE_PATH", os.path.join(cls.tmp.name, "remote.json"))
        cls.remote_path.start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.RunnerHandler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        with open(paths.REMOTE_PATH, "w") as f:
            json.dump({"runner_key": KEY, "links": [{"id": "self", "name": "self", "url": cls.url, "key": KEY}]}, f)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.remote_path.stop()
        cls.tmp.cleanup()

    def setUp(self):
        remote._NONCE_SEEN.clear()
        self.fake = FakeRun({
            ("sysctl", "-n", "machdep.cpu.brand_string"): (0, fixture("darwin/sysctl_cpu_brand.txt")),
            ("sysctl", "-n", "hw.model"): (0, fixture("darwin/sysctl_hw.model.txt")),
            ("sysctl", "-n", "hw.memsize"): (0, fixture("darwin/sysctl_hw.memsize.txt")),
            ("sw_vers",): (0, fixture("darwin/sw_vers.txt")),
        })

    def via_link(self, method, path, body=None):
        with patched_run(self.fake):
            code, data, _ = remote.proxy("self", method, path, json.dumps(body).encode() if body else None)
        return code, json.loads(data.decode() or "{}")

    def raw(self, method, path, headers=None, body=None):
        req = urllib.request.Request(self.url + path, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def test_hello_through_a_link(self):
        code, data = self.via_link("GET", "/api/hello")
        self.assertEqual(code, 200)
        self.assertEqual(data["auth"], "hmac-v1")

    def test_unsigned_request_is_refused(self):
        code, data = self.raw("GET", "/api/hello")
        self.assertEqual((code, data["error"]), (401, "missing signature"))

    def test_bearer_key_alone_no_longer_works(self):
        code, _ = self.raw("GET", "/api/hello", {"Authorization": "Bearer " + KEY})
        self.assertEqual(code, 401)

    def test_local_only_route_is_403(self):
        code, data = self.via_link("GET", "/api/devices")
        self.assertEqual(code, 403)
        self.assertNotIn("key", data)

    def test_system_action_is_403_and_never_runs(self):
        with mock.patch.object(server, "_start_job") as start:
            code, _ = self.via_link("POST", "/api/action", {"name": "apply"})
            self.assertEqual(code, 403)
            code, _ = self.via_link("POST", "/api/settings", {"settings": {"runner_enabled": False}})
            self.assertEqual(code, 403)
            start.assert_not_called()

    def test_manifest_through_a_link_has_no_local_pages(self):
        with mock.patch("hm.status.recent", return_value={"cards": []}):
            code, m = self.via_link("GET", "/api/manifest")
        self.assertEqual((code, m["api"]), (200, 1))
        ids = [p["id"] for p in m["pages"]]
        self.assertIn("overview", ids)
        self.assertNotIn("devices", ids)  # pairing keys stay on the machine itself
        self.assertNotIn("clients", ids)
        panels = {q["id"] for p in m["pages"] for q in p["panels"]}
        self.assertNotIn("processes", panels)
        for p in m["pages"]:
            for q in p["panels"]:
                for a in q["actions"]:
                    self.assertTrue(server.registry.allowed(a, remote=True), a)

    def test_panel_query_is_signed_and_local_panels_are_404(self):
        with mock.patch("hm.status.recent", return_value={"cards": []}):
            code, data = self.via_link("GET", "/api/panel?id=engines")
        self.assertEqual((code, data["data"]), (200, {"items": []}))
        code, _ = self.via_link("GET", "/api/panel?id=processes")
        self.assertEqual(code, 404)

    def test_forms_cannot_be_saved_remotely(self):
        with mock.patch.object(server.registry, "save_form") as save:
            code, _ = self.via_link("POST", "/api/form", {"panel": "settings", "values": {"watchdog": False}})
        self.assertEqual(code, 403)
        save.assert_not_called()

    def test_signed_body_cannot_be_swapped(self):
        body = json.dumps({"name": "start:llama"}).encode()
        h = remote.sign(KEY, "POST", "/api/action", body)
        h["Content-Type"] = "application/json"
        code, data = self.raw("POST", "/api/action", h, json.dumps({"name": "stop:llama"}).encode())
        self.assertEqual((code, data["error"]), (401, "bad signature"))


if __name__ == "__main__":
    unittest.main()
