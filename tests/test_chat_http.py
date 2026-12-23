"""HTTP, remote-guard, validation, path-redaction, and CLI tests for Phase 1 chat."""
import io
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_store, chat_worker, cli, config, paths, registry, remote, server
from tests.fakes import save_in_between, start_runner_server, temp_config

KEY = "chat-http-test-key"
SECRET_REPO_PATH = "/super/secret/local/repo/path"


class ChatHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.remote_path = mock.patch.object(paths, "REMOTE_PATH", os.path.join(cls.tmp.name, "remote.json"))
        cls.chat_db = mock.patch.object(paths, "CHAT_DB", os.path.join(cls.tmp.name, "chat.db"))
        cls.remote_path.start()
        cls.chat_db.start()

        cls.local_srv = ThreadingHTTPServer(("127.0.0.1", 0), server.LocalHandler)
        cls.local_port = cls.local_srv.server_address[1]
        server.ALLOWED_HOSTS.add("127.0.0.1:%d" % cls.local_port)
        threading.Thread(target=cls.local_srv.serve_forever, daemon=True).start()
        cls.local_url = "http://127.0.0.1:%d" % cls.local_port

        cls.runner_srv, cls.runner_url, fp = start_runner_server(server.RunnerHandler)

        with open(paths.REMOTE_PATH, "w") as f:
            json.dump({
                "devices": [{"id": "0a0b0c0d", "name": "Air", "key": KEY, "may": ["view", "engine", "chat"]}],
                "links": [{"id": "self", "name": "self", "url": cls.runner_url, "key": KEY, "device": "0a0b0c0d",
                           "fingerprint": fp}],
            }, f)

    @classmethod
    def tearDownClass(cls):
        cls.local_srv.shutdown()
        cls.local_srv.server_close()
        cls.runner_srv.shutdown()
        cls.runner_srv.server_close()
        cls.chat_db.stop()
        cls.remote_path.stop()
        cls.tmp.cleanup()

    def setUp(self):
        remote._NONCE_SEEN.clear()
        for ext in ("", "-wal", "-shm"):
            p = paths.CHAT_DB + ext
            if os.path.exists(p):
                os.unlink(p)

    def local_req(self, method, path, body=None):
        return self.local_req_raw(method, path, json.dumps(body).encode() if body is not None else None)

    def local_req_raw(self, method, path, data):
        headers = {"X-Token": server.TOKEN}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.local_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def via_link(self, method, path, body=None):
        code, data, _ = remote.proxy("self", method, path, json.dumps(body).encode() if body is not None else None)
        return code, data.decode()

    def _cfg(self, enabled=True, remote_on=True, allow_full=False, repos=None):
        return {
            "defaults": {},
            "machines": {
                "test-machine": {
                    "chat_enabled": enabled,
                    "chat_remote": remote_on,
                    "chat_allow_full": allow_full,
                    "chat_repos": repos if repos is not None else {
                        "demo": {"path": SECRET_REPO_PATH, "base": "main", "check": ["python3", "-m", "unittest"]}
                    },
                }
            },
        }

    def test_both_guards_return_403_across_all_routes(self):
        routes = [
            ("GET", "/api/chat", None),
            ("GET", "/api/chat/thread?id=abc", None),
            ("POST", "/api/chat/new", {"agent": "hermes", "mode": "edit"}),
            ("POST", "/api/chat/send", {"id": "abc", "text": "hi", "key": "k1"}),
            ("POST", "/api/chat/stop", {"turn": "t1"}),
            ("POST", "/api/chat/approve", {"turn": "t1", "request_id": "r1", "choice": "once"}),
            ("GET", "/api/chat/diff?id=abc", None),
            ("GET", "/api/chat/search?q=abc", None),
            ("POST", "/api/chat/rename", {"id": "abc", "title": "t"}),
            ("POST", "/api/chat/pr", {"id": "abc"}),
            ("POST", "/api/chat/discard", {"id": "abc"}),
        ]
        # Guard 1: chat_enabled = False -> 403 locally and remotely
        with temp_config(self._cfg(enabled=False, remote_on=True)):
            for method, path, body in routes:
                c_loc, _ = self.local_req(method, path, body)
                c_rem, _ = self.via_link(method, path, body)
                self.assertEqual(c_loc, 403, (method, path))
                self.assertEqual(c_rem, 403, (method, path))

        # Guard 2: chat_enabled = True, chat_remote = False -> local ok, remote 403
        with temp_config(self._cfg(enabled=True, remote_on=False)):
            c_loc, _ = self.local_req("GET", "/api/chat")
            self.assertEqual(c_loc, 200)
            for method, path, body in routes:
                c_rem, _ = self.via_link(method, path, body)
                self.assertEqual(c_rem, 403, (method, path))

    def test_echo_not_listed_and_no_repo_path_in_responses(self):
        with temp_config(self._cfg(enabled=True, remote_on=True)):
            code, raw = self.via_link("GET", "/api/chat")
            self.assertEqual(code, 200)
            self.assertNotIn(SECRET_REPO_PATH, raw)
            data = json.loads(raw)
            self.assertEqual(data["repos"], [{"name": "demo", "base": "main"}])
            self.assertNotIn("echo", [a["name"] for a in data["agents"]])

            code, raw_new = self.via_link("POST", "/api/chat/new", {"agent": "qwen", "repo": "demo", "mode": "edit"})
            self.assertEqual(code, 200)
            self.assertNotIn(SECRET_REPO_PATH, raw_new)
            cid = json.loads(raw_new)["id"]

            # Even if a chat record had an internal worktree path, responses must hide it
            with chat_store.connect() as conn, chat_store._tx(conn):
                conn.execute("UPDATE chats SET worktree = ? WHERE id = ?", (SECRET_REPO_PATH + "/wt", cid))

            code, raw_send = self.via_link("POST", "/api/chat/send", {"id": cid, "text": "hello", "key": "k-1"})
            self.assertEqual(code, 200)
            self.assertNotIn(SECRET_REPO_PATH, raw_send)

            code, raw_thread = self.via_link("GET", "/api/chat/thread?id=" + cid)
            self.assertEqual(code, 200)
            self.assertNotIn(SECRET_REPO_PATH, raw_thread)
            self.assertNotIn("worktree", json.loads(raw_thread)["chat"])

            code, raw_list = self.via_link("GET", "/api/chat")
            self.assertEqual(code, 200)
            self.assertNotIn(SECRET_REPO_PATH, raw_list)
            self.assertNotIn("worktree", json.loads(raw_list)["chats"][0])

    def test_unknown_agent_repo_and_mode_return_400(self):
        with temp_config(self._cfg(enabled=True, remote_on=True, allow_full=False)):
            for payload in (
                {"agent": "bogus", "mode": "edit"},
                {"agent": "echo", "mode": "edit"},  # hidden without BRUMESSE_TEST_ECHO=1
                {"agent": "qwen", "repo": "missing", "mode": "edit"},
                {"agent": "qwen", "mode": "edit"},
                {"agent": "hermes", "repo": "demo", "mode": "edit"},
                {"agent": "hermes", "mode": "bogus"},
                {"agent": "hermes", "mode": "full"},
            ):
                code, _ = self.local_req("POST", "/api/chat/new", payload)
                self.assertEqual(code, 400, payload)

        with temp_config(self._cfg(enabled=True, remote_on=True, allow_full=True)):
            code, _ = self.local_req("POST", "/api/chat/new", {"agent": "qwen", "repo": "demo", "mode": "full"})
            self.assertEqual(code, 200)

    def test_hermes_has_no_modes(self):
        with temp_config(self._cfg(enabled=True, remote_on=True, allow_full=True)):
            for mode in ("ask", "edit", "full"):
                code, raw = self.local_req("POST", "/api/chat/new", {"agent": "hermes", "mode": mode})
                self.assertEqual((code, json.loads(raw)["error"]), (400, "Hermes has no modes."))
            code, raw = self.local_req("POST", "/api/chat/new", {"agent": "hermes"})
            self.assertEqual(code, 200)
            self.assertEqual(chat_store.get_chat(json.loads(raw)["id"])["mode"], "")
            agents = {a["name"]: a for a in json.loads(self.local_req("GET", "/api/chat")[1])["agents"]}
            self.assertEqual(agents["hermes"]["modes"], [])
            self.assertEqual([m["id"] for m in agents["qwen"]["modes"]], ["ask", "edit", "full"])

    def test_send_idempotency_stop_and_discard(self):
        with temp_config(self._cfg(enabled=True, remote_on=True)), mock.patch.object(chat_worker, "wake_worker"):
            code, raw = self.via_link("POST", "/api/chat/new", {"agent": "hermes"})
            self.assertEqual(code, 200)
            cid = json.loads(raw)["id"]

            c1, r1 = self.via_link("POST", "/api/chat/send", {"id": cid, "text": "hi", "key": "dup-1"})
            c2, r2 = self.via_link("POST", "/api/chat/send", {"id": cid, "text": "hi", "key": "dup-1"})
            self.assertEqual((c1, c2), (200, 200))
            t1 = json.loads(r1)["turn"]
            t2 = json.loads(r2)["turn"]
            self.assertEqual(t1["id"], t2["id"])

            # Bad text / missing chat
            c_empty, _ = self.via_link("POST", "/api/chat/send", {"id": cid, "text": "  ", "key": "k2"})
            self.assertEqual(c_empty, 400)
            c_404, _ = self.via_link("POST", "/api/chat/send", {"id": "nonexistent00", "text": "hi", "key": "k3"})
            self.assertEqual(c_404, 404)

            # Discard refused while queued
            c_disc, _ = self.via_link("POST", "/api/chat/discard", {"id": cid})
            self.assertEqual(c_disc, 409)

            # Stop queued turn, then discard succeeds
            c_stop, _ = self.via_link("POST", "/api/chat/stop", {"turn": t1["id"]})
            self.assertEqual(c_stop, 200)
            c_disc2, _ = self.via_link("POST", "/api/chat/discard", {"id": cid})
            self.assertEqual(c_disc2, 200)

    def test_rename_and_search_through_a_link(self):
        with temp_config(self._cfg()):
            cid = chat_store.create_chat("hermes", None, "")["id"]
            chat_store.add_turn(cid, "where is the needle", "k-search")
            self.assertEqual(self.via_link("POST", "/api/chat/rename", {"id": cid, "title": "  Hay \n stack "}),
                             (200, json.dumps({"title": "Hay stack"})))
            code, raw = self.via_link("GET", "/api/chat/search?q=NEEDLE")
            self.assertEqual((code, json.loads(raw)), (200, {"found": [{"id": cid, "snippet": "where is the needle"}]}))
            for method, path, body, want in (
                ("POST", "/api/chat/rename", {"id": "nope", "title": "x"}, 404),
                ("POST", "/api/chat/rename", {"id": cid, "title": "  "}, 400),
                ("POST", "/api/chat/rename", {"id": cid, "title": ["x"]}, 400),
                ("POST", "/api/chat/rename", {"title": "x"}, 400),
                ("GET", "/api/chat/search", None, 400),
                ("GET", "/api/chat/search?q=" + "x" * 201, None, 400),
            ):
                self.assertEqual(self.via_link(method, path, body)[0], want, (path, body))

    def test_cli_chat_export(self):
        with temp_config(self._cfg()):
            cid = chat_store.create_chat("hermes", None, "")["id"]
            old, new = [chat_store.add_turn(cid, text, text)["id"] for text in ("old", "new")]
            with chat_store.connect() as conn:
                conn.execute("UPDATE turns SET created = created - 10 * 86400 WHERE id = ?", (old,))
                conn.execute("UPDATE chats SET worktree = ? WHERE id = ?", (SECRET_REPO_PATH, cid))

            def export(*args):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = cli.main(["chat", "export"] + list(args))
                self.assertNotIn(SECRET_REPO_PATH, out.getvalue())
                return code, [json.loads(line)["turn"] for line in out.getvalue().splitlines()]

            self.assertEqual(export(), (0, [old, new]))
            self.assertEqual(export("--since", time.strftime("%Y-%m-%d")), (0, [new]))
            self.assertEqual(export("--since", "yesterday"), (2, []))
            self.assertEqual(export("--since"), (2, []))
            chat_store.stop_turn(old), chat_store.stop_turn(new)
            chat_store.discard_chat(cid)
            self.assertEqual(export(), (0, []))

    def test_thread_since_sends_only_what_changed(self):
        with temp_config(self._cfg()), mock.patch.object(chat_worker, "wake_worker"):
            cid = chat_store.create_chat("hermes", None, "")["id"]
            first = chat_store.add_turn(cid, "one", "s1")
            chat_store.add_turn(cid, "two", "s2")
            chat_store.add_event(cid, first["id"], "text", "hello")

            _, raw = self.via_link("GET", "/api/chat/thread?id=%s" % cid)
            full = json.loads(raw)
            self.assertEqual([t["prompt"] for t in full["turns"]], ["one", "two"])
            self.assertEqual(full["rev"], max(t["rev"] for t in full["turns"]))

            path = "/api/chat/thread?id=%s&after=%d&since=%d" % (cid, full["last"], full["rev"])
            idle = json.loads(self.via_link("GET", path)[1])
            self.assertEqual((idle["turns"], idle["events"], idle["more"]), ([], [], False))
            self.assertEqual((idle["rev"], idle["last"]), (full["rev"], full["last"]))

            chat_store.finish_turn(first["id"], "done", answer="x")
            changed = json.loads(self.via_link("GET", path)[1])
            self.assertEqual([(t["id"], t["status"]) for t in changed["turns"]], [(first["id"], "done")])
            self.assertGreater(changed["rev"], full["rev"])

            for bad in ("since=abc", "after=abc"):
                self.assertEqual(self.via_link("GET", "/api/chat/thread?id=%s&%s" % (cid, bad))[0], 400, bad)

    def test_thread_says_when_there_are_more_events(self):
        with temp_config(self._cfg()):
            cid = chat_store.create_chat("hermes", None, "")["id"]
            turn = chat_store.add_turn(cid, "long", "m1")["id"]

            def add(n):
                with chat_store.connect() as conn, chat_store._tx(conn):
                    conn.executemany("INSERT INTO events (chat_id, turn_id, kind, text, created) VALUES (?, ?, ?, ?, ?)",
                                     [(cid, turn, "text", "x", 1.0)] * n)
            add(chat_store.MAX_EVENTS_PAGE)
            page = json.loads(self.local_req("GET", "/api/chat/thread?id=" + cid)[1])
            self.assertEqual((len(page["events"]), page["more"]), (chat_store.MAX_EVENTS_PAGE, False))
            add(1)
            page = json.loads(self.local_req("GET", "/api/chat/thread?id=" + cid)[1])
            self.assertEqual((len(page["events"]), page["more"]), (chat_store.MAX_EVENTS_PAGE, True))
            rest = json.loads(self.local_req("GET", "/api/chat/thread?id=%s&after=%d" % (cid, page["last"]))[1])
            self.assertEqual((len(rest["events"]), rest["more"]), (1, False))

    def test_turning_chat_off_stops_the_queue(self):
        self.addCleanup(registry.PAGES.pop, "chat", None)
        self.addCleanup(chat_worker.stop_worker)

        def status_of(turn):
            return chat_store.get_turn(turn["id"])["status"]

        def wait_done(turn):
            deadline = time.time() + 5
            while status_of(turn) != "done":
                self.assertLess(time.time(), deadline, "still " + status_of(turn))
                time.sleep(0.02)

        def switch(on):
            code, _ = self.local_req("POST", "/api/settings", {"settings": {"chat_enabled": on}})
            self.assertEqual(code, 200)

        with temp_config(self._cfg(enabled=False)):
            cid = chat_store.create_chat("echo", None, "edit")["id"]
            switch(True)
            self.assertIn("chat", registry.PAGES)
            wait_done(chat_store.add_turn(cid, "while on", "q1"))

            switch(False)
            self.assertNotIn("chat", registry.PAGES)
            waiting = chat_store.add_turn(cid, "while off", "q2")
            time.sleep(1.5)  # the worker looks at the queue every second
            self.assertEqual(status_of(waiting), "queued")

            switch(True)
            wait_done(waiting)

    def test_chat_turned_on_in_a_terminal_shows_after_a_reload(self):
        self.addCleanup(registry.PAGES.pop, "chat", None)
        self.addCleanup(chat_worker.stop_worker)

        def pages():
            return [p["id"] for p in json.loads(self.local_req("GET", "/api/manifest")[1])["pages"]]
        with temp_config({"defaults": {}, "machines": {}}):
            self.assertNotIn("chat", pages())  # off is the default
            with redirect_stdout(io.StringIO()):
                cli.chat_cmd(["chat", "on"])
            self.assertIn("chat", pages())
            with redirect_stdout(io.StringIO()):
                cli.chat_cmd(["chat", "off"])
            self.assertNotIn("chat", pages())

    def test_saving_settings_keeps_a_save_that_lands_in_between(self):
        with temp_config(self._cfg(enabled=False)), mock.patch.object(remote, "sync_runner"):
            with save_in_between(server, context=4096):
                code, _ = self.local_req("POST", "/api/settings", {"settings": {"num_parallel": 3}})
            self.assertEqual(code, 200)
            s = config.settings()
            self.assertEqual((s["context"], s["num_parallel"]), (4096, 3))

    def test_every_response_has_its_headers(self):
        """The window page runs only its own scripts, and no answer is taken for another type. A PUT is
        answered by http.server itself, with a page of its own."""
        policy = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; "
                  "base-uri 'none'; frame-ancestors 'none'")
        for url, method, path, html in ((self.local_url, "GET", "/", True), (self.local_url, "PUT", "/", True),
                                        (self.local_url, "GET", "/ui/js/main.js", False),
                                        (self.local_url, "GET", "/nope", False),
                                        (self.runner_url, "GET", "/api/hello", False)):
            with self.subTest(method=method, path=path):
                req = urllib.request.Request(url + path, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=5, context=ssl._create_unverified_context()) as r:
                        headers = r.headers
                except urllib.error.HTTPError as e:
                    headers = e.headers
                    e.close()
                self.assertEqual(headers.get_content_type() == "text/html", html)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Content-Security-Policy"], policy if html else None)

    def test_the_window_has_no_inline_handlers(self):
        """The policy blocks them, so one would silently do nothing."""
        ui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
        for folder, _, names in os.walk(ui):
            for name in names:
                if name.endswith((".html", ".js")):
                    with self.subTest(file=name), open(os.path.join(folder, name), encoding="utf-8") as f:
                        self.assertNotRegex(f.read(), r"\son[a-z]+=[\"']")

    def test_bad_input_gets_a_400(self):
        with temp_config(self._cfg()):
            for body in ([1], "text", 5, None):
                for path in ("/api/chat/new", "/api/form", "/api/settings"):
                    data = json.dumps(body).encode()
                    code, raw = self.local_req_raw("POST", path, data)
                    self.assertEqual((code, json.loads(raw)["error"]),
                                     (400, "The request body must be a JSON object."), (path, body))
            code, _ = self.local_req("POST", "/api/settings", {"settings": [1]})
            self.assertEqual(code, 400)
            for port in (0, 65536, "8766", None, True):  # a bad one, once saved, breaks the Devices page
                code, _ = self.local_req("POST", "/api/settings", {"settings": {"runner_port": port}})
                self.assertEqual((code, config.settings()["runner_port"]), (400, 8766), port)
            self.assertEqual(self.local_req_raw("POST", "/api/form", b"[" * 100000)[0], 400)
            self.assertEqual(self.local_req("GET", "/api/logs?name=llama&lines=abc")[0], 400)
            self.assertEqual(self.local_req("GET", "/api/logs?name=llama&lines=-5")[0], 200)

    def test_bad_content_length_through_a_link_gets_a_400(self):
        for length in ("abc", "-5", "99999999"):
            with socket.create_connection(("127.0.0.1", self.local_port), timeout=5) as s:
                s.sendall(("POST /api/link/self/api/hello HTTP/1.0\r\nHost: 127.0.0.1:%d\r\nX-Token: %s\r\n"
                           "Content-Length: %s\r\n\r\n" % (self.local_port, server.TOKEN, length)).encode())
                reply = s.recv(4096).decode()
            self.assertIn(" 400 ", reply.split("\r\n")[0], length)

    def test_cli_chat_commands(self):
        repo_dir = os.path.join(self.tmp.name, "real_git_repo")
        non_git_dir = os.path.join(self.tmp.name, "not_a_repo")
        os.makedirs(repo_dir, exist_ok=True)
        os.makedirs(non_git_dir, exist_ok=True)
        subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)

        with temp_config({"defaults": {}, "machines": {}}) as cfg_path:
            def run_cli(*args):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = cli.main(["chat", *args])
                return rc, out.getvalue(), err.getvalue()

            rc, out, _ = run_cli("on")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("remote", "on")
            self.assertEqual(rc, 0)
            rc, _, err = run_cli("repo", "add", "bad", non_git_dir)
            self.assertNotEqual(rc, 0)
            self.assertIn("Not a Git", err)

            rc, out, _ = run_cli("repo", "add", "myrepo", repo_dir, "--base", "main", "--check", "python3 -m unittest")
            self.assertEqual(rc, 0)
            self.assertIn("['python3', '-m', 'unittest']", out)

            with open(cfg_path) as f:
                saved = json.load(f)["machines"]["test-machine"]
            self.assertTrue(saved["chat_enabled"])
            self.assertTrue(saved["chat_remote"])
            self.assertEqual(saved["chat_repos"]["myrepo"]["check"], ["python3", "-m", "unittest"])

            with mock.patch.dict(os.environ, {"BRUMESSE_TEST_ECHO": "1"}):
                rc, out, _ = run_cli("send", "--agent", "echo", "--mode", "edit", "hello from cli")
                self.assertEqual(rc, 0)
                cid = out.split()[1]

            rc, raw_json, _ = run_cli("list", "--json")
            self.assertEqual(rc, 0)
            self.assertNotIn(repo_dir, raw_json)
            listed = json.loads(raw_json)
            self.assertEqual(listed[0]["id"], cid)

            rc, shown, _ = run_cli("show", cid)
            self.assertEqual(rc, 0)
            self.assertIn("hello from cli", shown)

            rc, _, _ = run_cli("repo", "remove", "myrepo")
            self.assertEqual(rc, 0)


class ImportTest(unittest.TestCase):
    def test_importing_the_server_uses_no_settings(self):
        """An import that saves settings wrote a config file into every HOME it ran in."""
        code = ("import hm.config as c\n"
                "def used(*a, **k): raise AssertionError('settings were used at import')\n"
                "c.load_config = c.write_json = used\n"
                "import hm.server\n")
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.run([sys.executable, "-B", "-c", code], env=dict(os.environ, HOME=home), capture_output=True, text=True,
                               cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual([f for _, _, files in os.walk(home) for f in files], [])


if __name__ == "__main__":
    unittest.main()
