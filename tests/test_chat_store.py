"""Unit tests for hm.chat_store (SQLite schema, permissions, FIFO queue, idempotency, recovery)."""
import os
import sqlite3
import stat
import tempfile
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_store


class ChatStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chat.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_db_mode_0600_and_wal(self):
        chat = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        self.assertEqual(len(chat["id"]), 12)
        mode = stat.S_IMODE(os.stat(self.db).st_mode)
        self.assertEqual(mode, 0o600)
        conn = sqlite3.connect(self.db)
        try:
            jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(jm.lower(), "wal")

    def test_fifo_claim_order(self):
        c1 = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "first", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c2["id"], "second", "k2", db_path=self.db)
        t3 = chat_store.add_turn(c1["id"], "third", "k3", db_path=self.db)

        chats = {c["id"]: c for c in chat_store.list_chats(db_path=self.db)}
        self.assertEqual(chats[c1["id"]]["queue_pos"], 1)
        self.assertEqual(chats[c2["id"]]["queue_pos"], 2)

        for expected in (t1, t2, t3):
            claimed = chat_store.claim_next_turn(db_path=self.db)
            self.assertIsNotNone(claimed)
            _, turn = claimed
            self.assertEqual(turn["id"], expected["id"])
            self.assertEqual(turn["status"], "running")
        self.assertIsNone(chat_store.claim_next_turn(db_path=self.db))

    def test_idempotency_key_returns_same_turn(self):
        c1 = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        c2 = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c1["id"], "hello", "same-key", db_path=self.db)
        t2 = chat_store.add_turn(c1["id"], "hello", "same-key", db_path=self.db)
        self.assertEqual(t1["id"], t2["id"])
        self.assertEqual(len(chat_store.list_turns(c1["id"], db_path=self.db)), 1)
        with self.assertRaises(ValueError):
            chat_store.add_turn(c2["id"], "hello", "same-key", db_path=self.db)

    def test_title_and_prompt_validation(self):
        c = chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        long_prompt = "  First   line " + ("x" * 100)
        chat_store.add_turn(c["id"], long_prompt, "k1", db_path=self.db)
        got = chat_store.get_chat(c["id"], db_path=self.db)
        self.assertEqual(len(got["title"]), 60)
        self.assertTrue(got["title"].startswith("First line "))

        chat_store.add_turn(c["id"], "Second turn", "k2", db_path=self.db)
        self.assertEqual(chat_store.get_chat(c["id"], db_path=self.db)["title"], got["title"])

        with self.assertRaises(ValueError):
            chat_store.add_turn(c["id"], "   ", "k3", db_path=self.db)
        with self.assertRaises(ValueError):
            chat_store.add_turn(c["id"], "a" * (chat_store.PROMPT_MAX + 1), "k4", db_path=self.db)

    def test_event_truncation_and_paging(self):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t = chat_store.add_turn(c["id"], "hi", "k1", db_path=self.db)
        big = "z" * (chat_store.EVENT_MAX + 500)
        ev1 = chat_store.add_event(c["id"], t["id"], "text", big, db_path=self.db)
        self.assertLessEqual(len(ev1["text"]), chat_store.EVENT_MAX)
        self.assertIn("cut at 20,000 characters", ev1["text"])
        ev2 = chat_store.add_event(c["id"], t["id"], "status", "ok", db_path=self.db)
        after1 = chat_store.list_events(c["id"], after=ev1["seq"], db_path=self.db)
        self.assertEqual([e["seq"] for e in after1], [ev2["seq"]])

    def test_recover_interrupted(self):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t_run = chat_store.add_turn(c["id"], "one", "k1", db_path=self.db)
        t_wait = chat_store.add_turn(c["id"], "two", "k2", db_path=self.db)
        t_queued = chat_store.add_turn(c["id"], "three", "k3", db_path=self.db)

        chat_store.claim_next_turn(db_path=self.db)
        chat_store.claim_next_turn(db_path=self.db)
        chat_store.set_turn_approval(t_wait["id"], {"request_id": "r1"}, db_path=self.db)

        changed = chat_store.recover_interrupted(db_path=self.db)
        self.assertEqual(changed, 2)
        self.assertEqual(chat_store.get_turn(t_run["id"], db_path=self.db)["status"], "interrupted")
        wait_after = chat_store.get_turn(t_wait["id"], db_path=self.db)
        self.assertEqual(wait_after["status"], "interrupted")
        self.assertIsNone(wait_after["approval"])
        self.assertEqual(chat_store.get_turn(t_queued["id"], db_path=self.db)["status"], "queued")

    def test_stop_and_discard(self):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c["id"], "one", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c["id"], "two", "k2", db_path=self.db)

        chat_store.claim_next_turn(db_path=self.db)  # t1 is running, t2 is queued
        t2_stopped = chat_store.stop_turn(t2["id"], db_path=self.db)
        self.assertEqual(t2_stopped["status"], "stopped")

        t1_stopping = chat_store.stop_turn(t1["id"], db_path=self.db)
        self.assertEqual(t1_stopping["status"], "running")
        self.assertTrue(t1_stopping["stop"])
        self.assertTrue(chat_store.is_turn_stopped(t1["id"], db_path=self.db))

        with self.assertRaises(RuntimeError):
            chat_store.discard_chat(c["id"], db_path=self.db)

        chat_store.finish_turn(t1["id"], "stopped", db_path=self.db)
        discarded = chat_store.discard_chat(c["id"], db_path=self.db)
        self.assertEqual(discarded["state"], "discarded")


if __name__ == "__main__":
    unittest.main()
