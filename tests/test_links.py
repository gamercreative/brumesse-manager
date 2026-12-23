"""Safe links (docs/adr/0001-links.md): devices and their rights, the pinned certificate, the pairing
code, and moving a link from before 2.7 over. Real TLS on loopback ports."""
import contextlib
import io
import json
import os
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import cli, paths, registry, remote, secure, server
from tests.fakes import start_runner_server, temp_config

OLD_KEY = "shared-key-from-2-5"


class LinkCase(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(mock.patch.object(paths, "REMOTE_PATH", os.path.join(tmp, "remote.json")))
        self.stack.enter_context(temp_config({}))
        self.stack.enter_context(mock.patch.object(server, "machine_name", lambda: "test-machine"))
        remote._NONCE_SEEN.clear()
        remote._RUNNER["clients"].clear()
        self.srv, self.url, self.fp = start_runner_server(server.RunnerHandler)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pair(self, name="Air", may=("view", "engine")):
        """Add a device and return the link its machine would store."""
        device, code = remote.add_device(name, may)
        fp, did, key = secure.read_code(code)
        self.assertEqual((fp.hex(), did), (self.fp, device["id"]))
        return {"id": name.lower(), "name": name, "url": self.url, "key": key, "device": did, "fingerprint": self.fp}

    def ask(self, link, method, path, body=None):
        code, data, _ = remote._signed(link, method, path, json.dumps(body).encode() if body is not None else None)
        return code, json.loads(data)

    def send(self, headers, method="GET", path="/api/hello", body=None):
        code, data, _, _ = remote._fetch(self.url, bytes.fromhex(self.fp), method, path, body, headers)
        return code, json.loads(data)["error"] if code != 200 else None

    def save(self, **data):
        with open(paths.REMOTE_PATH, "w") as f:
            json.dump(data, f)


class DeviceTest(LinkCase):
    def test_revoking_one_device_leaves_the_others_alone(self):
        air, mini = self.pair("Air"), self.pair("Mini")
        self.assertEqual(self.ask(air, "GET", "/api/hello")[0], 200)
        remote.revoke_device(air["device"])
        code, data = self.ask(air, "GET", "/api/hello")
        self.assertEqual(code, 401)
        self.assertIn("no longer accepts this machine", data["error"])
        self.assertEqual(self.ask(mini, "GET", "/api/hello")[0], 200)

    def test_a_swapped_device_id_is_refused(self):
        view, full = self.pair("Tablet", ["view"]), self.pair("Air", ["view", "engine", "chat"])
        h = remote.sign(view["key"], "GET", "/api/hello", device=view["device"])
        self.assertEqual(self.send(dict(h, **{"X-HM-Device": full["device"]})), (401, "bad signature"))
        # even if two devices had the same key, the id is part of what is signed
        both = dict(h, **{"X-HM-Device": "other"})
        self.assertEqual(remote.verify(view["key"], "GET", "/api/hello", b"", both), (False, "bad signature"))
        self.assertEqual(self.send(h)[0], 200)

    def test_a_replayed_request_is_refused(self):
        air = self.pair()
        h = remote.sign(air["key"], "GET", "/api/hello", device=air["device"])
        self.assertEqual(self.send(h)[0], 200)
        self.assertEqual(self.send(h), (401, "replayed"))

    def test_strange_headers_are_a_401(self):
        air = self.pair()
        h = remote.sign(air["key"], "GET", "/api/hello", device=air["device"])
        self.assertEqual(self.send(dict(h, **{"X-HM-Signature": "\xe9"})), (401, "bad signature"))
        self.assertEqual(self.send(dict(h, **{"X-HM-Device": "\xe9"})), (401, "unknown device"))

    def test_looking_only_means_no_changes(self):
        tablet = self.pair("Tablet", ["view"])
        with mock.patch.object(server, "_start_job") as start:
            for path, body in (("/api/action", {"name": "start:llama"}),
                               ("/api/do", {"name": "llama:use", "arg": "x"}), ("/api/bench/run", {})):
                self.assertEqual(self.ask(tablet, "POST", path, body)[0], 403, path)
            start.assert_not_called()
        code, hello = self.ask(tablet, "GET", "/api/hello")
        self.assertEqual((code, hello["may"]), (200, ["view"]))

    def test_every_remote_route_needs_the_right_it_should(self):
        for (method, path), (_, right) in server.ROUTES.items():
            if right:
                want = "chat" if path.startswith("/api/chat") else "view" if method == "GET" else "engine"
                self.assertEqual(right, want, path)
        tablet = self.pair("Tablet", ["view"])
        for (method, path), (_, right) in list(server.ROUTES.items()):
            if right != "view":
                self.assertEqual(self.ask(tablet, method, path, {} if method == "POST" else None)[0], 403, path)

    def test_no_chat_without_the_chat_right(self):
        air, phone = self.pair("Air"), self.pair("Phone", ["view", "chat"])
        with temp_config({"machines": {"test-machine": {"chat_enabled": True, "chat_remote": True}}}), \
                mock.patch.object(server.chat_worker, "start_worker"), \
                mock.patch.dict(registry.PAGES), \
                mock.patch.object(server.chat_store, "list_chats", return_value=[]), \
                mock.patch.object(server.chat_store, "queue_snapshot", return_value={}):
            chat = [(m, p) for (m, p) in server.ROUTES if p.startswith("/api/chat")]
            self.assertGreaterEqual(len(chat), 9)
            for method, path in chat:
                self.assertEqual(self.ask(air, method, path, {} if method == "POST" else None)[0], 403, path)
            self.assertEqual(self.ask(phone, "GET", "/api/chat")[0], 200)
            self.assertEqual(self.ask(phone, "POST", "/api/action", {"name": "start:llama"})[0], 403)
            pages = {n: [p["id"] for p in self.ask(d, "GET", "/api/manifest")[1]["pages"]]
                     for n, d in (("air", air), ("phone", phone))}
            self.assertIn("chat", pages["phone"])
            self.assertNotIn("chat", pages["air"])
            with mock.patch.object(server, "status", return_value={"chat_turns": [{"title": "private"}]}):
                self.assertNotIn("chat_turns", self.ask(air, "GET", "/api/status")[1])
                self.assertIn("chat_turns", self.ask(phone, "GET", "/api/status")[1])

    def test_looking_only_shows_no_keys_and_no_buttons(self):
        tablet, air = self.pair("Tablet", ["view"]), self.pair()
        payload = {"caps": ["start:llama"], "settings": {"llama_presets": {"a": {"api_key": "s3cret", "port": 1}}}}
        ends = [{"engine": "llama.cpp", "key": "s3cret"}]
        with mock.patch.object(server, "status", return_value=payload), \
                mock.patch.object(server.clients, "local_endpoints", return_value=ends):
            for path in ("/api/status", "/api/endpoints"):
                self.assertNotIn("s3cret", json.dumps(self.ask(tablet, "GET", path)[1]), path)
                self.assertIn("s3cret", json.dumps(self.ask(air, "GET", path)[1]), path)
            self.assertEqual(self.ask(tablet, "GET", "/api/status")[1]["caps"], [])
        m = self.ask(tablet, "GET", "/api/manifest")[1]
        self.assertEqual([a for p in m["pages"] for q in p["panels"] for a in q["actions"]], [])

    def test_rights_can_change_and_view_always_stays(self):
        air = self.pair()
        remote.set_rights(air["device"], [])
        self.assertEqual(self.ask(air, "GET", "/api/hello")[1]["may"], ["view"])
        with self.assertRaises(RuntimeError):
            remote.set_rights(air["device"], ["root"])

    def test_names_come_from_the_record_and_are_unique(self):
        air = self.pair("Air")
        self.send(dict(remote.sign(air["key"], "GET", "/api/hello", device=air["device"]), **{"X-HM-Client": "Pro"}))
        self.assertEqual([c["name"] for c in remote.runner_state()["clients"]], ["Air"])
        for bad in ("air", "", "  ", "x" * 41, "shared", "a\x07b", None):
            with self.assertRaises(RuntimeError):
                remote.add_device(bad)

    def test_the_window_gets_no_key(self):
        air = self.pair()
        self.save(runner_key=OLD_KEY, devices=remote._load()["devices"], links=[air])
        shown = json.dumps(server.r_devices(server.Request("GET", "/api/devices", {}, {}, False, None)))
        for secret in (air["key"], OLD_KEY, "BR1-"):
            self.assertNotIn(secret, shown)
        self.assertEqual([d["name"] for d in remote.devices()], ["Air", "Older links"])

    def test_two_processes_never_lose_a_change(self):
        remote.add_device("first")  # the certificate exists now, so the rounds are quick
        code = ("import sys; from hm import paths, remote; paths.REMOTE_PATH = sys.argv[1]\n"
                "for i in range(15): remote.add_device(sys.argv[2] + str(i))")
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        procs = [subprocess.Popen([sys.executable, "-B", "-c", code, paths.REMOTE_PATH, n], cwd=repo) for n in "ab"]
        self.assertEqual([p.wait(30) for p in procs], [0, 0])
        self.assertEqual(len(remote.devices()), 31)


class EncryptionTest(LinkCase):
    def test_a_wrong_certificate_gets_no_request(self):
        """A middleman with a certificate of its own: the handshake ends, and not one byte follows."""
        got = []

        class Recorder(server.RunnerHandler):
            def handle(self):
                with contextlib.suppress(OSError):
                    got.append(self.rfile.read(1))
                    self.wfile.write(b"HTTP/1.0 200 OK\r\n\r\n")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(paths, "LINK_IDENTITY", os.path.join(d, "other.pem")):
            srv, url, fp = start_runner_server(Recorder)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.assertNotEqual(fp, self.fp)
        link = dict(self.pair(), url=url)
        with self.assertRaises(secure.WrongMachine):
            self.ask(link, "GET", "/api/hello")
        time.sleep(0.3)
        self.assertEqual(b"".join(got), b"")
        remote._fetch(url, bytes.fromhex(fp), "GET", "/api/hello")
        self.assertEqual(b"".join(got), b"G")  # with the right fingerprint the recorder does see a request
        with self.assertRaises(RuntimeError) as e:
            remote.add_link(url, secure.make_code(bytes.fromhex(self.fp), link["device"], link["key"]))
        self.assertIn("nothing was sent", str(e.exception))
        self.assertEqual(remote.links(), [])

    def test_no_fallback_to_plain_http(self):
        """Something that isn't TLS sees a TLS greeting and nothing it could read."""
        got = []
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def plain():
            for _ in range(2):
                c, _ = listener.accept()
                got.append(c.recv(65536))
                c.sendall(b"HTTP/1.0 400 Bad Request\r\n\r\n")
                c.close()
        threading.Thread(target=plain, daemon=True).start()
        new = dict(self.pair(), id="new", url="https://127.0.0.1:%d" % listener.getsockname()[1])
        old = {"id": "old", "name": "old", "url": new["url"].replace("https", "http"), "key": OLD_KEY}
        self.save(links=[new, old])
        for link_id in ("new", "old"):
            code, data, _ = remote.proxy(link_id, "GET", "/api/status", timeout=5)
            self.assertEqual(code, 502)
            self.assertIn("Update Brumesse there", json.loads(data)["error"])
        self.assertEqual(len(got), 2)
        for sent in got:
            self.assertEqual(sent[:1], b"\x16")
            self.assertNotIn(b"/api/", sent)

    def test_plain_http_to_the_runner_runs_nothing(self):
        """What a 2.5.1 window sends. It shows the error text of any answer that isn't a 401 or 403."""
        self.save(runner_key=OLD_KEY)
        req = urllib.request.Request(self.url.replace("https", "http") + "/api/action", data=b'{"name": "start:llama"}',
                                     headers=remote.sign(OLD_KEY, "POST", "/api/action", b'{"name": "start:llama"}'))
        with mock.patch.object(server.RunnerHandler, "_handle") as handle, \
                self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        handle.assert_not_called()
        self.assertEqual(e.exception.code, 426)
        self.assertIn("Update Brumesse", json.loads(e.exception.read())["error"])

    def test_old_tls_versions_are_refused(self):
        ctx = secure.server_context(paths.LINK_IDENTITY)
        old = ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
        self.assertTrue(getattr(ctx, "minimum_version", 0) >= ssl.TLSVersion.TLSv1_2 or ctx.options & old == old)

    def test_a_silent_client_holds_up_nobody(self):
        air = self.pair()
        with socket.create_connection(self.srv.server_address):
            t0 = time.time()
            self.assertEqual(self.ask(air, "GET", "/api/hello")[0], 200)
            self.assertLess(time.time() - t0, 3)

    def test_the_certificate_is_made_once_and_private(self):
        before = secure.fingerprint(paths.LINK_IDENTITY)
        secure.identity(paths.LINK_IDENTITY)
        self.assertEqual(secure.fingerprint(paths.LINK_IDENTITY), before)
        self.assertEqual(stat.S_IMODE(os.stat(paths.LINK_IDENTITY).st_mode), 0o600)
        left = [n for n in os.listdir(os.path.dirname(paths.LINK_IDENTITY)) if n.startswith("identity.")]
        self.assertEqual(left, [])

    def test_without_openssl_the_runner_stays_off(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()), \
                mock.patch.object(paths, "LINK_IDENTITY", os.path.join(d, "x.pem")), \
                mock.patch.object(secure, "run", lambda *a, **k: (127, "openssl: not found")):
            self.assertFalse(remote.start_runner(server.RunnerHandler, "127.0.0.1", 0))
            self.assertIn("openssl: not found", remote.runner_state()["error"])
            self.assertEqual(os.listdir(d), [])
        remote._RUNNER["error"] = None

    def test_pairing_codes(self):
        fp, key = bytes(range(32)), secure.new_key()
        code = secure.make_code(fp, "0a0b0c0d", key)
        self.assertEqual(secure.read_code(" %s\n%s " % (code[:40], code[40:])), (fp, "0a0b0c0d", key))
        for bad in ("", None, key, code[:-4], code + "AAAA", code[:-1] + "!", "BR1-é"):
            with self.assertRaises(RuntimeError):
                secure.read_code(bad)


class PairingTest(LinkCase):
    def test_link_with_a_code(self):
        device, code = remote.add_device("Air", ["view", "chat"])
        info = remote.add_link(self.url.replace("https://", ""), code, "Pro")
        self.assertEqual((info["may"], info["id"]), (["view", "chat"], "test-machine"))
        shown = remote.links()[0]
        self.assertEqual((shown["name"], shown["url"]), ("Pro", self.url))
        self.assertNotIn("key", shown)
        self.assertEqual(remote.proxy("test-machine", "GET", "/api/hello")[0], 200)
        self.assertEqual(remote.devices()[0]["seen_ago"], 0)
        remote.revoke_device(device["id"])
        with self.assertRaises(RuntimeError) as e:
            remote.test_link("test-machine")
        self.assertIn("Pair again", str(e.exception))

    def test_addresses_always_become_https(self):
        for given in ("pro.local", "http://pro.local", "https://pro.local:8766/", " pro.local:8766 "):
            self.assertEqual(remote.normalize_url(given), "https://pro.local:8766")
        for bad in ("", "http://", "https:///", "pro.local:abc", "pro.local:99999"):
            with self.assertRaises(RuntimeError):
                remote.normalize_url(bad)

    def old_link(self, **more):
        return dict({"id": "pro", "name": "Pro", "machine": "Pro", "url": self.url.replace("https", "http"),
                     "key": OLD_KEY}, **more)

    def test_an_old_link_moves_over_by_itself(self):
        self.save(runner_key=OLD_KEY, links=[self.old_link()])
        code, data, _ = remote.proxy("pro", "GET", "/api/hello")
        self.assertEqual((code, json.loads(data)["may"]), (200, ["view", "engine"]))
        saved = remote.get_link("pro")
        self.assertEqual((saved["url"], saved["fingerprint"]), (self.url, self.fp))
        with mock.patch.object(remote, "_move_over") as again:
            self.assertEqual(remote.proxy("pro", "POST", "/api/chat/new", b"{}")[0], 403)
            again.assert_not_called()
        remote.revoke_device(remote.SHARED)
        self.assertEqual(remote.proxy("pro", "GET", "/api/hello")[0], 401)

    def test_an_old_link_never_moves_to_a_machine_without_its_key(self):
        """A middleman can ask the real machine for a proof, but it names the real certificate."""
        real = secure.proof(OLD_KEY, "0" * 64, b"\1" * 32)
        for runner_key, proof in ((None, None), ("another key", None), (OLD_KEY, real)):
            self.save(runner_key=runner_key, links=[self.old_link()])
            with mock.patch.object(remote, "certificate_proof", (lambda n: proof) if proof else remote.certificate_proof), \
                    mock.patch.object(remote, "sign") as sign:
                self.assertEqual(remote.proxy("pro", "GET", "/api/hello")[0], 502)
                sign.assert_not_called()
            self.assertNotIn("fingerprint", remote.get_link("pro"))

    def test_the_proof_answers_only_a_proper_question(self):
        self.save(runner_key=OLD_KEY)
        for nonce in ("", "abc", "G" * 64, "0" * 65, "0" * 64 + "%0a"):
            self.assertEqual(self.send({}, path="/api/link-proof?nonce=" + nonce)[0], 401, nonce)
        self.assertEqual(self.send({}, path="/api/link-proof?nonce=" + "0" * 64)[0], 200)


class TerminalTest(LinkCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), \
                mock.patch("hm.system.addresses", return_value=[{"host": "pro.local", "kind": "Wi-Fi / LAN"}]), \
                mock.patch.object(remote, "runner_bind", return_value="0.0.0.0"):
            code = {"pair": cli.pair_cmd, "devices": cli.devices_cmd}[argv[0]](list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_pair_list_change_and_revoke(self):
        code, out = self.run_cli("pair", "My", "Air", "--may", "view, chat")
        self.assertEqual(code, 0)
        self.assertIn("pro.local:8766", out)
        fp, did, key = secure.read_code(next(w for w in out.split() if w.startswith("BR1-")))
        self.assertEqual((fp.hex(), remote.get_device(did)["may"]), (self.fp, ["view", "chat"]))
        listed = self.run_cli("devices")[1]
        self.assertIn("My Air", listed)
        self.assertNotIn(key, listed)
        self.assertEqual(self.run_cli("devices", "may", "my", "air", "engine")[0], 0)
        self.assertEqual(remote.get_device(did)["may"], ["view", "engine"])
        self.assertEqual(self.run_cli("devices", "revoke", "My Air")[0], 0)
        self.assertIsNone(remote.get_device(did))
        self.assertEqual(self.run_cli("devices", "revoke", "My Air")[0], 1)

    def test_wrong_use_changes_nothing(self):
        for argv in (("pair",), ("pair", "--new"), ("pair", "Air", "--may"), ("devices", "revoke"),
                     ("devices", "may", "Air"), ("devices", "bogus", "x")):
            self.assertEqual(self.run_cli(*argv)[0], 2, argv)
        self.assertEqual(self.run_cli("pair", "Air", "--may", "root")[0], 1)
        self.assertEqual(remote.devices(), [])


if __name__ == "__main__":
    unittest.main()
