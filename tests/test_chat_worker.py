"""Unit tests for hm.chat_worker (FIFO execution, stop, crash isolation, flock, approvals)."""
import contextlib
import io
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_agents, chat_store, chat_worker


class _CrashingAgent(chat_agents.Agent):
    name = "crash"
    label = "Crash"

    def run(self, ctx):
        raise RuntimeError("agent exploded")


class _GateAgent(chat_agents.Agent):
    """Each run waits until the test opens the gate."""
    name = "gate"
    label = "Gate"

    def __init__(self):
        self.gate, self.started, self.order = threading.Event(), threading.Event(), []

    def recover(self, turn):
        self.order.append(("recover", turn["id"]))

    def run(self, ctx):
        self.order.append(("run", ctx.turn["id"]))
        self.started.set()
        self.gate.wait(10)
        return chat_agents.Result(True, answer="ok")


class _FailingRecoverGateAgent(_GateAgent):
    def recover(self, turn):
        raise RuntimeError("gateway gone")


def _wait_until(pred, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class ChatWorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chat.db")
        self.lock = os.path.join(self.tmp.name, "chat.lock")
        self.workers = []

    def tearDown(self):
        for w in self.workers:
            w.stop()
        self.tmp.cleanup()

    def _start_worker(self, agents_map=None):
        w = chat_worker.Worker(
            db_path=self.db,
            lock_path=self.lock,
            settings_fn=lambda: {"chat_enabled": True},
            agents_map=agents_map,
            poll_interval=0.05,
        )
        self.workers.append(w)
        return w, w.start()

    def _make_worker(self, agents_map=None):
        w = chat_worker.Worker(
            db_path=self.db,
            lock_path=self.lock,
            settings_fn=lambda: {"chat_enabled": True},
            agents_map=agents_map,
            poll_interval=0.05,
        )
        self.workers.append(w)
        return w

    def test_echo_fifo_and_session(self):
        w, ok = self._start_worker()
        self.assertTrue(ok)
        c1 = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "alpha", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c2["id"], "beta", "k2", db_path=self.db)
        w.wake()

        _wait_until(lambda: chat_store.get_turn(t2["id"], db_path=self.db)["status"] == "done")
        r1 = chat_store.get_turn(t1["id"], db_path=self.db)
        r2 = chat_store.get_turn(t2["id"], db_path=self.db)
        self.assertEqual(r1["status"], "done")
        self.assertEqual(r1["answer"], "alpha")
        self.assertEqual(r2["answer"], "beta")
        self.assertLessEqual(r1["finished"], r2["started"])
        self.assertEqual(chat_store.get_chat(c1["id"], db_path=self.db)["session_id"], "echo-" + c1["id"])

    def test_stop_running_turn(self):
        w, ok = self._start_worker()
        self.assertTrue(ok)
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t = chat_store.add_turn(c["id"], "sleep:3.0", "k1", db_path=self.db)
        w.wake()

        _wait_until(lambda: chat_store.get_turn(t["id"], db_path=self.db)["status"] == "running")
        chat_store.stop_turn(t["id"], db_path=self.db)
        final = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "stopped" else None
        )(chat_store.get_turn(t["id"], db_path=self.db)))
        self.assertEqual(final["status"], "stopped")

    def test_crashing_agent_marks_failed_and_keeps_going(self):
        agents = dict(chat_agents.AGENTS, crash=_CrashingAgent())
        w, ok = self._start_worker(agents_map=agents)
        self.assertTrue(ok)
        c1 = chat_store.create_chat("crash", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "boom", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c2["id"], "still alive", "k2", db_path=self.db)
        w.wake()

        _wait_until(lambda: chat_store.get_turn(t2["id"], db_path=self.db)["status"] == "done")
        failed = chat_store.get_turn(t1["id"], db_path=self.db)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("agent exploded", failed["error"])

    def test_flock_prevents_second_worker(self):
        w1, ok1 = self._start_worker()
        self.assertTrue(ok1)
        w2, ok2 = self._start_worker()
        self.assertFalse(ok2)
        w1.stop()
        ok2_after = w2.start()
        self.assertTrue(ok2_after)

    def test_approval_allow_and_deny(self):
        w, ok = self._start_worker()
        self.assertTrue(ok)
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t_allow = chat_store.add_turn(c["id"], "approve:ls -la", "k1", db_path=self.db)
        w.wake()

        waiting = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(t_allow["id"], db_path=self.db)))
        chat_agents.get_agent("echo").approve(waiting, "req-1", "once")
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "done" else None
        )(chat_store.get_turn(t_allow["id"], db_path=self.db)))
        self.assertEqual(done["answer"], "approve:ls -la")

        t_deny = chat_store.add_turn(c["id"], "approve:rm -rf x", "k2", db_path=self.db)
        w.wake()
        waiting2 = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(t_deny["id"], db_path=self.db)))
        chat_agents.get_agent("echo").approve(waiting2, "req-1", "deny")
        failed = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "failed" else None
        )(chat_store.get_turn(t_deny["id"], db_path=self.db)))
        self.assertEqual(failed["error"], "denied")

    def _waiting(self, w, key="k1"):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t = chat_store.add_turn(c["id"], "approve:rm -rf x", key, db_path=self.db)
        w.wake()
        return _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "waiting_approval" else None
        )(chat_store.get_turn(t["id"], db_path=self.db)))

    def test_an_unanswered_request_is_denied_after_the_wait(self):
        w, _ = self._start_worker()
        turn = self._waiting(w)
        expires = turn["approval"]["expires"]
        self.assertAlmostEqual(expires, time.time() + 3600, delta=30)
        w.deny_unanswered(now=expires - 1)
        self.assertEqual(chat_store.get_turn(turn["id"], db_path=self.db)["status"], "waiting_approval")
        w.deny_unanswered(now=expires)
        done = _wait_until(lambda: (
            lambda tr: tr if tr["status"] == "failed" else None
        )(chat_store.get_turn(turn["id"], db_path=self.db)))
        self.assertEqual(done["error"], "denied")
        said = _wait_until(lambda: [e["text"] for e in chat_store.list_events(turn["chat_id"], db_path=self.db)
                                    if e["kind"] == "warning"])
        self.assertEqual(said, ["Denied automatically: nobody answered within 60 minutes."])

    def test_a_request_read_again_keeps_its_time_and_a_new_one_gets_the_full_wait(self):
        w, _ = self._start_worker()
        turn = self._waiting(w)

        def ask(request_id, now):
            with mock.patch.object(chat_store.time, "time", return_value=now):
                chat_store.set_turn_approval(turn["id"], {"request_id": request_id}, db_path=self.db)
            return chat_store.get_turn(turn["id"], db_path=self.db)["approval"]["expires"]
        self.assertEqual(ask("req-1", 5e9), turn["approval"]["expires"])
        self.assertEqual(ask("req-2", 5e9), 5e9 + 3600)
        chat_agents.get_agent("echo").approve({"id": turn["id"], "approval": {"request_id": "req-1"}}, "req-1", "deny")
        _wait_until(lambda: chat_store.get_turn(turn["id"], db_path=self.db)["status"] == "failed")

    def test_a_deny_that_fails_is_said_once_and_tried_again(self):
        w, _ = self._start_worker()
        turn = self._waiting(w)
        late, agent = turn["approval"]["expires"], chat_agents.get_agent("echo")
        err = io.StringIO()
        with mock.patch.object(agent, "approve", side_effect=RuntimeError("gateway gone")) as approve, \
                contextlib.redirect_stderr(err):
            w.deny_unanswered(now=late)
            w.deny_unanswered(now=late)
        self.assertEqual([c.args[1:] for c in approve.call_args_list], [("req-1", "deny")] * 2)
        self.assertEqual(err.getvalue().count("gateway gone"), 1)
        self.assertEqual(chat_store.get_turn(turn["id"], db_path=self.db)["status"], "waiting_approval")
        w.deny_unanswered(now=late)
        _wait_until(lambda: chat_store.get_turn(turn["id"], db_path=self.db)["status"] == "failed")

    def test_stop_during_a_run_keeps_the_lock_and_takes_no_new_turn(self):
        agent = _GateAgent()
        self.addCleanup(agent.gate.set)
        agents = {"gate": agent}
        w, ok = self._start_worker(agents_map=agents)
        self.assertTrue(ok)
        c1 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "one", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c2["id"], "two", "k2", db_path=self.db)
        w.wake()
        _wait_until(agent.started.is_set)

        self.assertFalse(w.stop(timeout=0.1))
        second, ok2 = self._start_worker(agents_map=agents)
        self.assertFalse(ok2)

        agent.gate.set()
        _wait_until(lambda: chat_store.get_turn(t1["id"], db_path=self.db)["status"] == "done")
        time.sleep(0.3)
        self.assertEqual(chat_store.get_turn(t2["id"], db_path=self.db)["status"], "queued")

        _wait_until(second.start)
        _wait_until(lambda: chat_store.get_turn(t2["id"], db_path=self.db)["status"] == "done")
        self.assertEqual(chat_store.get_turn(t2["id"], db_path=self.db)["status"], "done")

    def test_start_cancels_a_stop_that_is_still_draining(self):
        agent = _GateAgent()
        self.addCleanup(agent.gate.set)
        w, ok = self._start_worker(agents_map={"gate": agent})
        self.assertTrue(ok)
        c1 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "one", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c2["id"], "two", "k2", db_path=self.db)
        w.wake()
        _wait_until(agent.started.is_set)

        w.stop(timeout=0)
        self.assertTrue(w.start())
        time.sleep(0.3)
        self.assertEqual(chat_store.get_turn(t2["id"], db_path=self.db)["status"], "queued")

        agent.gate.set()
        _wait_until(lambda: chat_store.get_turn(t2["id"], db_path=self.db)["status"] == "done")
        self.assertEqual(chat_store.get_turn(t1["id"], db_path=self.db)["status"], "done")
        self.assertEqual(agent.order, [("run", t1["id"]), ("run", t2["id"])])

    def test_stopping_and_starting_quickly_never_loses_the_worker(self):
        agent = _GateAgent()
        self.addCleanup(agent.gate.set)
        w, ok = self._start_worker(agents_map={"gate": agent})
        self.assertTrue(ok)
        for _ in range(50):
            w.stop(timeout=0)
            self.assertTrue(w.start())

        agent.gate.set()
        c = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        t = chat_store.add_turn(c["id"], "after churn", "k1", db_path=self.db)
        w.wake()
        _wait_until(lambda: chat_store.get_turn(t["id"], db_path=self.db)["status"] == "done")
        self.assertEqual(chat_store.get_turn(t["id"], db_path=self.db)["status"], "done")

    def test_recover_runs_before_the_first_claim(self):
        agent = _GateAgent()
        self.addCleanup(agent.gate.set)
        agents = {"gate": agent}
        c1 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        a = chat_store.add_turn(c1["id"], "A", "k1", db_path=self.db)
        chat_store.claim_next_turn(db_path=self.db)
        b = chat_store.add_turn(c2["id"], "B", "k2", db_path=self.db)
        agent.gate.set()
        w = self._make_worker(agents_map=agents)
        self.assertTrue(w.start())
        w.wake()

        _wait_until(lambda: chat_store.get_turn(b["id"], db_path=self.db)["status"] == "done")
        self.assertEqual(chat_store.get_turn(b["id"], db_path=self.db)["status"], "done")
        self.assertEqual(chat_store.get_turn(a["id"], db_path=self.db)["status"], "interrupted")
        self.assertEqual(agent.order, [("recover", a["id"]), ("run", b["id"])])

    def test_a_failing_recover_does_not_stop_the_queue(self):
        agent = _FailingRecoverGateAgent()
        self.addCleanup(agent.gate.set)
        agents = {"gate": agent}
        c1 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("gate", None, "edit", db_path=self.db)
        chat_store.add_turn(c1["id"], "A", "k1", db_path=self.db)
        chat_store.claim_next_turn(db_path=self.db)
        b = chat_store.add_turn(c2["id"], "B", "k2", db_path=self.db)
        agent.gate.set()
        w = self._make_worker(agents_map=agents)
        self.assertTrue(w.start())
        w.wake()

        _wait_until(lambda: chat_store.get_turn(b["id"], db_path=self.db)["status"] == "done")
        self.assertEqual(chat_store.get_turn(b["id"], db_path=self.db)["status"], "done")

    def test_a_held_lock_is_logged_once(self):
        w1, ok1 = self._start_worker()
        self.assertTrue(ok1)
        second = self._make_worker()
        message = "chat worker not started"
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            for _ in range(3):
                self.assertFalse(second.start())
            self.assertEqual(buf.getvalue().count(message), 1)

            w1.stop()
            self.assertTrue(second.start())
            second.stop()
            self.assertTrue(w1.start())
            self.assertFalse(second.start())
            self.assertEqual(buf.getvalue().count(message), 2)

    def test_stopped_asks_the_database_at_most_every_half_second(self):
        ctx = chat_worker.TurnContext({}, {"id": "c"}, {"id": "t"}, db_path=self.db)
        with mock.patch.object(chat_store, "is_turn_stopped", return_value=False) as fake:
            for _ in range(50):
                self.assertFalse(ctx.stopped())
            self.assertEqual(fake.call_count, 1)

            time.sleep(0.55)
            for _ in range(50):
                self.assertFalse(ctx.stopped())
            self.assertEqual(fake.call_count, 2)

            fake.return_value = True
            time.sleep(0.55)
            self.assertTrue(ctx.stopped())
            self.assertEqual(fake.call_count, 3)

            fake.return_value = False
            time.sleep(0.55)
            self.assertTrue(ctx.stopped())
            self.assertEqual(fake.call_count, 3)


if __name__ == "__main__":
    unittest.main()
