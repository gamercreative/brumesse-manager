"""Replay and unit tests for HermesAgent in hm.chat_agents against Phase 0 fixtures."""
import http.server
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_agents, chat_store, chat_worker, hermes

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "chat")


def _load_json_fixture(name):
    with open(os.path.join(FIXTURES_DIR, name), "r", encoding="utf-8") as f:
        return json.load(f)


def _load_text_fixture(name):
    with open(os.path.join(FIXTURES_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


def _wait_until(pred, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class _MockHermesState(object):
    def __init__(self, expected_key="test-hermes-token-value"):
        self.expected_key = expected_key
        self.lock = threading.Lock()
        self.mode = "normal"
        self.retry_codes = []
        self.posts = []
        self.approvals = []
        self.stops = []
        self.get_run_calls = 0
        self.approval_event = threading.Event()
        self.stop_event = threading.Event()
        self.approval_choice = None
        self.stale_once = False
        self.stale_clears = False
        self.drop_after_first = False
        self.ignore_stop = False
        self.run_answer = None
        self.stop_delay = 0.0
        self.after_settled = None  # an Event: the stream waits for it once an approval is settled


class _ReuseHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_handler(state):
    caps = _load_json_fixture("hermes_capabilities.json")
    run_created = _load_json_fixture("hermes_run_created.json")
    run_events = _load_text_fixture("hermes_run_events.sse")
    run_done = _load_json_fixture("hermes_run_done.json")
    waiting_run = _load_json_fixture("hermes_run_waiting_approval.json")
    approval_events = _load_text_fixture("hermes_run_approval_events.sse")
    approval_done = _load_json_fixture("hermes_run_approval_done.json")

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def _check_auth(self):
            auth = self.headers.get("Authorization", "")
            if auth != "Bearer " + state.expected_key:
                self._send_json(401, {"error": "unauthorized"})
                return False
            return True

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            if not length:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            return json.loads(raw)

        def _send_json(self, code, payload):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not self._check_auth():
                return
            if self.path == "/v1/capabilities":
                self._send_json(200, caps)
                return
            if self.path.startswith("/v1/runs/") and self.path.endswith("/events"):
                self._serve_sse()
                return
            if self.path.startswith("/v1/runs/"):
                with state.lock:
                    state.get_run_calls += 1
                    mode = state.mode
                    choice = state.approval_choice
                    stale_clears = state.stale_clears
                    stopped = state.stop_event.is_set()
                if stopped:
                    cancelled = dict(run_done)
                    cancelled["status"] = "cancelled"
                    cancelled["output"] = ""
                    self._send_json(200, cancelled)
                elif state.run_answer is not None:
                    self._send_json(*state.run_answer)
                elif mode == "approval":
                    if choice is None:
                        if state.stale_once:
                            updated = json.loads(json.dumps(waiting_run))
                            updated["execution_generation"] = 2
                            updated["pending_controls"][0]["execution_generation"] = 2
                            updated["pending_controls"][0]["prompt_id"] = "prompt_gen_2"
                            self._send_json(200, updated)
                        elif stale_clears:
                            self._send_json(200, approval_done)
                        else:
                            self._send_json(200, waiting_run)
                    else:
                        if choice == "once":
                            ok_done = dict(approval_done)
                            ok_done["output"] = "Removed `/tmp/empty_dir`."
                            self._send_json(200, ok_done)
                        else:
                            self._send_json(200, approval_done)
                else:
                    self._send_json(200, run_done)
                return
            self._send_json(404, {"error": "not found"})

        def _write_sse_chunk(self, text):
            data = text.encode("utf-8")
            self.wfile.write(data)
            self.wfile.flush()

        def _serve_sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                if state.mode == "normal":
                    if state.drop_after_first:
                        first_part = run_events.split("\n\n", 2)[:2]
                        self._write_sse_chunk("\n\n".join(first_part) + "\n\n")
                        return
                    for block in run_events.split("\n\n"):
                        if block.strip():
                            self._write_sse_chunk(block + "\n\n")
                            time.sleep(0.01)
                    return

                if state.mode == "approval":
                    blocks = [b for b in approval_events.split("\n\n") if b.strip()]
                    sent_wait = False
                    for block in blocks:
                        if '"approval.settled"' in block and not sent_wait:
                            sent_wait = True
                            state.approval_event.wait(timeout=5.0)
                        if state.approval_choice == "once" and '"event": "run.completed"' in block:
                            ev = json.loads(block.split("data: ", 1)[1])
                            ev["output"] = "Removed `/tmp/empty_dir`."
                            self._write_sse_chunk("data: " + json.dumps(ev) + "\n\n")
                        else:
                            self._write_sse_chunk(block + "\n\n")
                        if state.after_settled and '"approval.settled"' in block:
                            state.after_settled.wait(timeout=5.0)
                        time.sleep(0.01)
                    return

                if state.mode == "lost":
                    self._write_sse_chunk('data: {"event": "message.delta", "delta": "Half an answer"}\n\n')
                    return

                if state.mode == "hang_until_stop":
                    self._write_sse_chunk(": open\n\n")
                    state.stop_event.wait(timeout=5.0)
                    if state.ignore_stop:
                        return
                    cancelled = {
                        "event": "run.cancelled",
                        "run_id": run_created["run_id"],
                        "output": "",
                    }
                    self._write_sse_chunk("data: " + json.dumps(cancelled) + "\n\n")
            except OSError:
                return

        def do_POST(self):
            if not self._check_auth():
                return
            if self.path == "/v1/runs":
                body = self._read_json()
                with state.lock:
                    state.posts.append({
                        "body": body,
                        "idempotency_key": self.headers.get("Idempotency-Key"),
                    })
                    if state.retry_codes:
                        code = state.retry_codes.pop(0)
                        self._send_json(code, {"error": "busy %d" % code})
                        return
                self._send_json(202, run_created)
                return

            if self.path.startswith("/v1/runs/") and self.path.endswith("/approval"):
                body = self._read_json()
                with state.lock:
                    state.approvals.append(body)
                    if state.stale_once or state.stale_clears:
                        self._send_json(409, {"error": "stale_generation"})
                        return
                    state.approval_choice = body.get("choice")
                state.approval_event.set()
                self._send_json(200, {
                    "run_id": run_created["run_id"],
                    "status": "resolved",
                    "prompt_id": body.get("request_id"),
                })
                return

            if self.path.startswith("/v1/runs/") and self.path.endswith("/stop"):
                with state.lock:
                    state.stops.append(self.path)
                if not state.ignore_stop:
                    state.stop_event.set()
                time.sleep(state.stop_delay)
                self._send_json(200, {"status": "stopping"})
                return

            self._send_json(404, {"error": "not found"})

    return Handler


class HermesAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chat.db")
        self.lock = os.path.join(self.tmp.name, "chat.lock")
        self.hermes_home = os.path.join(self.tmp.name, "hermes_home")
        os.makedirs(self.hermes_home, exist_ok=True)
        self.state = _MockHermesState()
        self.server = _ReuseHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.port = self.server.server_address[1]
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self._write_env(self.port, self.state.expected_key)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "HERMES_HOME": self.hermes_home,
                "API_SERVER_KEY": "",
                "API_SERVER_PORT": "",
            },
            clear=False,
        )
        self.env_patch.start()
        self.inst_patch = mock.patch.object(hermes, "installed", return_value=True)
        self.inst_patch.start()
        self.workers = []

    def tearDown(self):
        for w in self.workers:
            w.stop()
        self.inst_patch.stop()
        self.env_patch.stop()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _write_env(self, port, key):
        env_path = os.path.join(self.hermes_home, ".env")
        lines = [
            "# unrelated secret must be ignored by parser",
            "UNRELATED_OTHER_TOKEN=should-never-be-parsed",
        ]
        if port is not None:
            lines.append("API_SERVER_PORT=%s" % port)
        if key is not None:
            lines.append('API_SERVER_KEY="%s"' % key)
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def _start_worker(self, **agent_kwargs):
        defaults = dict(
            capabilities_timeout=1.0,
            request_timeout=2.0,
            stream_open_timeout=2.0,
            poll_interval=0.05,
            stop_timeout=0.3,
            retry_budget=0.4,
            retry_delay=0.05,
            delta_flush_interval=0.05,
            db_path=self.db,
        )
        defaults.update(agent_kwargs)
        agent = chat_agents.HermesAgent(**defaults)
        w = chat_worker.Worker(
            db_path=self.db,
            lock_path=self.lock,
            settings_fn=lambda: {"chat_enabled": True},
            agents_map={"hermes": agent},
            poll_interval=0.03,
        )
        self.workers.append(w)
        ok = w.start()
        self.assertTrue(ok)
        return agent, w

    def test_env_parser_reads_only_selected_keys(self):
        parsed = chat_agents._parse_hermes_env_selected(os.path.join(self.hermes_home, ".env"))
        self.assertEqual(set(parsed.keys()), {"API_SERVER_KEY", "API_SERVER_PORT"})
        self.assertEqual(parsed["API_SERVER_KEY"], self.state.expected_key)
        self.assertEqual(parsed["API_SERVER_PORT"], str(self.port))

    def test_normal_run_and_available(self):
        agent, w = self._start_worker()
        self.assertEqual(agent.available({}), (True, ""))
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "What is pwd?", "idem-normal", db_path=self.db)
        w.wake()

        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(done["answer"], "Current working directory is /home/user.")
        self.assertEqual(done["run_id"], "run_4ceb7e996daf457f8ad74b4c4ff16106")
        updated_chat = chat_store.get_chat(chat["id"], db_path=self.db)
        self.assertEqual(updated_chat["session_id"], "brumesse-" + chat["id"])
        self.assertEqual(self.state.posts[0]["idempotency_key"], turn["id"])
        self.assertEqual(self.state.posts[0]["body"]["session_id"], "brumesse-" + chat["id"])

        events = chat_store.list_events(chat["id"], db_path=self.db)
        kinds = [e["kind"] for e in events]
        self.assertIn("tool", kinds)
        self.assertIn("tool_result", kinds)
        self.assertIn("text", kinds)
        joined_text = "".join(e["text"] for e in events)
        self.assertNotIn(self.state.expected_key, joined_text)

    def test_dropped_stream_falls_back_to_polling(self):
        self.state.drop_after_first = True
        _, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Drop stream test", "idem-drop", db_path=self.db)
        w.wake()

        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(done["answer"], "Current working directory is /home/user.")
        self.assertGreaterEqual(self.state.get_run_calls, 1)

    def _run_approval_choice(self, choice, expected_output):
        self.state.mode = "approval"
        self.state.approval_choice = None
        self.state.approval_event.clear()
        self.state.approvals.clear()
        agent, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Delete empty dir", "idem-" + choice, db_path=self.db)
        w.wake()

        waiting = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        ap = waiting["approval"]
        self.assertEqual(ap["request_id"], "50827ad449db411987a5d726898fd764")
        self.assertEqual(ap["execution_generation"], 1)

        agent.approve(waiting, ap["request_id"], choice)
        self.assertEqual(self.state.approvals[-1], {
            "request_id": "50827ad449db411987a5d726898fd764",
            "execution_generation": 1,
            "choice": choice,
        })
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(done["answer"], expected_output)
        self.assertIsNone(done["approval"])

    def test_approval_once(self):
        self._run_approval_choice("once", "Removed `/tmp/empty_dir`.")

    def test_approval_deny(self):
        expected = _load_json_fixture("hermes_run_approval_done.json")["output"]
        self._run_approval_choice("deny", expected)

    def test_an_unanswered_approval_is_denied_at_the_gateway(self):
        self.state.mode = "approval"
        self.state.approval_choice = None
        self.state.approval_event.clear()
        self.state.approvals.clear()
        _, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Delete empty dir", "idem-late", db_path=self.db)
        w.wake()
        waiting = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        w.deny_unanswered(now=waiting["approval"]["expires"])
        self.assertEqual([a["choice"] for a in self.state.approvals], ["deny"])
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertIsNone(done["approval"])

    def _waiting_turn(self):
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Delete", "idem-" + chat["id"], db_path=self.db)
        chat_store.claim_next_turn(db_path=self.db)
        chat_store.set_turn_run(turn["id"], "run_1", db_path=self.db)
        chat_store.set_turn_approval(turn["id"], {"request_id": "first", "execution_generation": 1}, db_path=self.db)
        return chat_store.get_turn(turn["id"], db_path=self.db)

    def test_a_run_that_waits_for_two_answers_shows_the_second_after_the_first(self):
        waiting = _load_json_fixture("hermes_run_waiting_approval.json")
        first = waiting["pending_controls"][0]
        waiting["pending_controls"].append(dict(first, prompt_id="second", command="rm -r /tmp/other"))
        self.state.mode = "approval"
        self.state.run_answer = (200, waiting)  # still lists the first one right after it is settled
        self.state.after_settled = threading.Event()
        self.addCleanup(self.state.after_settled.set)
        agent, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        tid = chat_store.add_turn(chat["id"], "Delete two", "idem-two", db_path=self.db)["id"]
        w.wake()

        def shown(request_id):
            turn = chat_store.get_turn(tid, db_path=self.db)
            return turn if (turn["approval"] or {}).get("request_id") == request_id else None

        agent.approve(_wait_until(lambda: shown(first["prompt_id"])), first["prompt_id"], "once")
        second = _wait_until(lambda: shown("second"))
        self.assertEqual((second["status"], second["approval"]["command"]), ("waiting_approval", "rm -r /tmp/other"))
        self.state.after_settled.set()
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(tid, db_path=self.db)))
        self.assertIsNone(done["approval"])

    def test_an_answer_doesnt_clear_the_request_that_came_after_it(self):
        old = self._waiting_turn()
        chat_store.set_turn_approval(old["id"], {"request_id": "next", "execution_generation": 1}, db_path=self.db)
        chat_agents.HermesAgent(db_path=self.db).approve(old, "first", "once")
        now = chat_store.get_turn(old["id"], db_path=self.db)
        self.assertEqual((now["status"], now["approval"]["request_id"]), ("waiting_approval", "next"))

    def test_a_refused_answer_keeps_the_request_when_the_run_cant_be_read(self):
        old = self._waiting_turn()
        self.state.stale_clears = True  # the gateway answers 409
        self.state.run_answer = (503, {"error": "busy"})
        with self.assertRaises(RuntimeError):
            chat_agents.HermesAgent(db_path=self.db).approve(old, "first", "once")
        now = chat_store.get_turn(old["id"], db_path=self.db)
        self.assertEqual((now["status"], now["approval"]["request_id"]), ("waiting_approval", "first"))

    def test_stale_approval_409_refreshes_from_run(self):
        self.state.mode = "approval"
        self.state.stale_once = True
        agent, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Stale approval", "idem-stale", db_path=self.db)
        w.wake()

        waiting = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        with self.assertRaises(RuntimeError):
            agent.approve(waiting, waiting["approval"]["request_id"], "once")

        refreshed = chat_store.get_turn(turn["id"], db_path=self.db)
        self.assertEqual(refreshed["status"], "waiting_approval")
        self.assertEqual(refreshed["approval"]["execution_generation"], 2)
        self.assertEqual(refreshed["approval"]["request_id"], "prompt_gen_2")

        # Now resolve the stale test cleanly so the SSE thread finishes before tearDown
        self.state.stale_once = False
        self.state.stale_clears = True
        with self.assertRaises(RuntimeError):
            agent.approve(refreshed, "prompt_gen_2", "once")
        cleared = chat_store.get_turn(turn["id"], db_path=self.db)
        self.assertIsNone(cleared["approval"])
        self.state.approval_event.set()

    def test_stop_running_turn(self):
        self.state.mode = "hang_until_stop"
        _, w = self._start_worker()
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Long work", "idem-stop", db_path=self.db)
        w.wake()

        _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "running" and tr["run_id"] else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        chat_store.stop_turn(turn["id"], db_path=self.db)

        stopped = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "stopped" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(len(self.state.stops), 1)
        self.assertEqual(stopped["status"], "stopped")

    def test_stop_timeout_forces_stopped(self):
        self.state.mode = "hang_until_stop"
        self.state.ignore_stop = True
        _, w = self._start_worker(stop_timeout=0.15)
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Hung stop", "idem-stop-timeout", db_path=self.db)
        w.wake()

        _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "running" and tr["run_id"] else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        chat_store.stop_turn(turn["id"], db_path=self.db)

        stopped = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "stopped" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(stopped["status"], "stopped")
        self.state.stop_event.set()

    def test_no_key_fails_cleanly(self):
        self._write_env(self.port, None)
        agent, w = self._start_worker()
        ok, msg = agent.available({})
        self.assertFalse(ok)
        self.assertIn("key", msg.lower())

        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Hello", "idem-nokey", db_path=self.db)
        w.wake()
        failed = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "failed" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertIn("key", failed["error"].lower())

    def test_gateway_down_fails_cleanly(self):
        sock_srv = _ReuseHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        closed_port = sock_srv.server_address[1]
        sock_srv.server_close()
        self._write_env(closed_port, self.state.expected_key)

        agent, w = self._start_worker(capabilities_timeout=0.3)
        ok, msg = agent.available({})
        self.assertFalse(ok)
        self.assertIn("reachable", msg.lower())

        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Hello", "idem-down", db_path=self.db)
        w.wake()
        failed = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "failed" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertIn("reachable", failed["error"].lower())
        self.assertNotIn(self.state.expected_key, failed["error"])

    def test_429_503_retries_and_budget_exhaustion(self):
        self.state.retry_codes = [429, 503]
        _, w = self._start_worker(retry_budget=0.4, retry_delay=0.05)
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Retry succeed", "idem-retry-ok", db_path=self.db)
        w.wake()
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(done["answer"], "Current working directory is /home/user.")
        self.assertEqual(len(self.state.posts), 3)

        self.state.posts.clear()
        self.state.retry_codes = [503] * 200
        chat2 = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn2 = chat_store.add_turn(chat2["id"], "Retry fail", "idem-retry-fail", db_path=self.db)
        w.wake()
        failed = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "failed" else None
        )(chat_store.get_turn(turn2["id"], db_path=self.db)))
        self.assertIn("503", failed["error"])
        self.assertGreaterEqual(len(self.state.posts), 2)


class _HermesServerCase(unittest.TestCase):
    setUp = HermesAgentTest.setUp
    tearDown = HermesAgentTest.tearDown
    _write_env = HermesAgentTest._write_env
    _start_worker = HermesAgentTest._start_worker

    def _wait_status(self, turn_id, status, timeout=5.0):
        return _wait_until(lambda: (
            lambda tr: tr if tr["status"] == status else None
        )(chat_store.get_turn(turn_id, db_path=self.db)), timeout=timeout)


class HermesLostContactTest(_HermesServerCase):
    def setUp(self):
        super(HermesLostContactTest, self).setUp()
        self.state.mode = "lost"

    def test_stop_after_a_lost_stream_is_quick(self):
        self.state.run_answer = (200, {"status": "running"})
        _, w = self._start_worker(poll_interval=2.0, stop_timeout=30.0)
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Lost stream stop", "idem-lost-stop", db_path=self.db)
        w.wake()

        _wait_until(lambda: self.state.get_run_calls >= 1)
        chat_store.stop_turn(turn["id"], db_path=self.db)
        stopped = self._wait_status(turn["id"], "stopped", timeout=2.0)
        self.assertEqual(stopped["status"], "stopped")
        self.assertEqual(len(self.state.stops), 1)

    def test_a_dead_gateway_ends_the_turn_and_frees_the_queue(self):
        self.state.run_answer = (200, {"status": "running"})
        agent = chat_agents.HermesAgent(
            capabilities_timeout=1.0,
            request_timeout=2.0,
            stream_open_timeout=2.0,
            poll_interval=0.05,
            stop_timeout=0.3,
            retry_budget=0.4,
            retry_delay=0.05,
            delta_flush_interval=0.05,
            db_path=self.db,
        )
        agent.lost_timeout = 1.0
        w = chat_worker.Worker(
            db_path=self.db,
            lock_path=self.lock,
            settings_fn=lambda: {"chat_enabled": True},
            agents_map={"hermes": agent, "echo": chat_agents.EchoAgent()},
            poll_interval=0.03,
        )
        self.workers.append(w)
        self.assertTrue(w.start())

        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Dead gateway", "idem-dead-gw", db_path=self.db)
        echo_chat = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        nxt = chat_store.add_turn(echo_chat["id"], "next", "idem-dead-next", db_path=self.db)
        w.wake()

        _wait_until(lambda: self.state.get_run_calls >= 1)
        self.server.shutdown()
        self.server.server_close()

        interrupted = self._wait_status(turn["id"], "interrupted", timeout=5.0)
        self.assertEqual(interrupted["answer"], "Half an answer")
        self.assertEqual(
            interrupted["error"],
            "Lost contact with Hermes. The run may still be going on the gateway.",
        )
        after = self._wait_status(nxt["id"], "done", timeout=5.0)
        self.assertEqual(after["status"], "done")

    def test_unknown_status_counts_as_lost(self):
        self.state.run_answer = (200, {"status": "unknown"})
        agent, w = self._start_worker()
        agent.lost_timeout = 0.4
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Unknown status", "idem-lost-unknown", db_path=self.db)
        w.wake()

        interrupted = self._wait_status(turn["id"], "interrupted", timeout=3.0)
        self.assertEqual(interrupted["status"], "interrupted")

    def test_busy_answers_count_as_lost(self):
        self.state.run_answer = (503, {"error": "busy"})
        agent, w = self._start_worker()
        agent.lost_timeout = 0.4
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Busy answers", "idem-lost-busy", db_path=self.db)
        w.wake()

        interrupted = self._wait_status(turn["id"], "interrupted", timeout=3.0)
        self.assertEqual(interrupted["status"], "interrupted")

    def test_waiting_for_approval_is_not_lost(self):
        self.state.run_answer = (200, _load_json_fixture("hermes_run_waiting_approval.json"))
        agent, w = self._start_worker()
        agent.lost_timeout = 0.3
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        turn = chat_store.add_turn(chat["id"], "Approval wait", "idem-lost-approval", db_path=self.db)
        w.wake()

        self._wait_status(turn["id"], "waiting_approval", timeout=5.0)
        time.sleep(1.0)
        still = chat_store.get_turn(turn["id"], db_path=self.db)
        self.assertEqual(still["status"], "waiting_approval")

        chat_store.stop_turn(turn["id"], db_path=self.db)
        stopped = self._wait_status(turn["id"], "stopped", timeout=5.0)
        self.assertEqual(stopped["status"], "stopped")

    def test_lost_timeout_default(self):
        self.assertEqual(chat_agents.HermesAgent().lost_timeout, 120.0)
        self.assertEqual(chat_agents.HermesAgent(lost_timeout=1.5).lost_timeout, 1.5)


class AgentRulesTest(unittest.TestCase):
    def _list_with_stubs(self, s, echo=False):
        env_patch = mock.patch.dict(os.environ)
        env_patch.start()
        try:
            if echo:
                os.environ["BRUMESSE_TEST_ECHO"] = "1"
            else:
                os.environ.pop("BRUMESSE_TEST_ECHO", None)
            with mock.patch.object(chat_agents.HermesAgent, "available", return_value=(True, "")), \
                    mock.patch.object(chat_agents.QwenAgent, "available", return_value=(True, "")):
                return {a["name"]: a for a in chat_agents.list_agents(s)}
        finally:
            env_patch.stop()

    def test_hermes_declares_no_modes(self):
        self.assertEqual(chat_agents.HermesAgent.modes, ())

    def test_qwen_declares_all_modes(self):
        self.assertEqual(chat_agents.QwenAgent.modes, chat_agents.MODES)

    def test_hermes_blank_mode_empty_string_is_stored_empty(self):
        self.assertEqual(chat_agents.validate_new_chat({}, "hermes", None, ""), ("hermes", None, ""))

    def test_hermes_blank_mode_none_is_stored_empty(self):
        self.assertEqual(chat_agents.validate_new_chat({}, "hermes", None, None), ("hermes", None, ""))

    def test_hermes_rejects_ask_mode(self):
        with self.assertRaises(ValueError) as cm:
            chat_agents.validate_new_chat({}, "hermes", None, "ask")
        self.assertEqual(str(cm.exception), "Hermes has no modes.")

    def test_hermes_rejects_edit_mode(self):
        with self.assertRaises(ValueError) as cm:
            chat_agents.validate_new_chat({}, "hermes", None, "edit")
        self.assertEqual(str(cm.exception), "Hermes has no modes.")

    def test_hermes_rejects_full_mode(self):
        with self.assertRaises(ValueError) as cm:
            chat_agents.validate_new_chat({}, "hermes", None, "full")
        self.assertEqual(str(cm.exception), "Hermes has no modes.")

    def test_list_agents_hermes_has_no_modes(self):
        out = self._list_with_stubs({})
        self.assertEqual(out["hermes"]["modes"], [])

    def test_list_agents_qwen_modes_without_full(self):
        out = self._list_with_stubs({})
        self.assertEqual(out["qwen"]["modes"], [
            {"id": "ask", "label": "Ask"},
            {"id": "edit", "label": "Edit"},
        ])

    def test_list_agents_qwen_modes_with_full_when_allowed(self):
        out = self._list_with_stubs({"chat_allow_full": True})
        self.assertEqual(out["qwen"]["modes"], [
            {"id": "ask", "label": "Ask"},
            {"id": "edit", "label": "Edit"},
            {"id": "full", "label": "Full"},
        ])

    def test_list_agents_hides_echo_without_test_env(self):
        out = self._list_with_stubs({}, echo=False)
        self.assertNotIn("echo", out)

    def test_list_agents_lists_echo_with_test_env(self):
        out = self._list_with_stubs({}, echo=True)
        self.assertIn("echo", out)

    def test_base_agent_recover_returns_none(self):
        self.assertIsNone(chat_agents.Agent().recover({}))


class HermesRecoverTest(_HermesServerCase):
    def test_recover_sends_stop_for_the_run(self):
        agent = chat_agents.HermesAgent()
        agent.recover({"id": "t1", "run_id": "run_x"})
        self.assertEqual(self.state.stops, ["/v1/runs/run_x/stop"])

    def test_recover_without_run_id_sends_nothing(self):
        agent = chat_agents.HermesAgent()
        agent.recover({"id": "t1", "run_id": None})
        self.assertEqual(self.state.stops, [])

    def test_recover_with_gateway_shut_down_returns_none(self):
        self.server.shutdown()
        self.server.server_close()
        agent = chat_agents.HermesAgent()
        self.assertIsNone(agent.recover({"id": "t1", "run_id": "run_x"}))

    def test_recover_returns_quickly_when_gateway_stalls(self):
        self.state.stop_delay = 1.5
        agent = chat_agents.HermesAgent()
        agent.recover_timeout = 0.2
        started = time.monotonic()
        agent.recover({"id": "t1", "run_id": "run_x"})
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
