"""Unit tests for hm.chat_store (SQLite schema, permissions, FIFO queue, idempotency, recovery, rev cursor)."""
import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_store


OLD_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        repo TEXT,
        mode TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        session_id TEXT,
        branch TEXT,
        worktree TEXT,
        base_sha TEXT,
        pr_url TEXT,
        state TEXT NOT NULL DEFAULT 'open',
        created REAL NOT NULL,
        updated REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS turns (
        id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL REFERENCES chats(id),
        key TEXT NOT NULL UNIQUE,
        prompt TEXT NOT NULL,
        status TEXT NOT NULL,
        run_id TEXT,
        answer TEXT,
        error TEXT,
        commit_sha TEXT,
        check_status TEXT,
        approval TEXT,
        stop INTEGER NOT NULL DEFAULT 0,
        client TEXT,
        created REAL NOT NULL,
        started REAL,
        finished REAL
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL REFERENCES chats(id),
        turn_id TEXT NOT NULL REFERENCES turns(id),
        kind TEXT NOT NULL,
        text TEXT NOT NULL,
        created REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_turns_chat ON turns(chat_id, created)",
    "CREATE INDEX IF NOT EXISTS idx_turns_status ON turns(status, created)",
    "CREATE INDEX IF NOT EXISTS idx_events_chat_seq ON events(chat_id, seq)",
)


class ChatStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chat.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _make_old_db(self):
        conn = sqlite3.connect(self.db)
        try:
            for stmt in OLD_SCHEMA:
                conn.execute(stmt)
            conn.commit()
        finally:
            conn.close()

    def _raw_user_version(self):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

    def _raw_index_names(self):
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
        finally:
            conn.close()
        return {r[0] for r in rows}

    def _rev(self, turn_id):
        return chat_store.get_turn(turn_id, db_path=self.db)["rev"]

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
        chat_store.set_turn_run(t_run["id"], "run_9", db_path=self.db)

        changed = chat_store.recover_interrupted(db_path=self.db)
        self.assertEqual({t["id"] for t in changed}, {t_run["id"], t_wait["id"]})
        by_id = {t["id"]: t for t in changed}
        self.assertEqual(by_id[t_run["id"]]["run_id"], "run_9")
        self.assertEqual(by_id[t_run["id"]]["status"], "interrupted")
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

    def _chat(self, *prompts):
        cid = chat_store.create_chat("echo", None, "", db_path=self.db)["id"]
        return cid, [chat_store.add_turn(cid, p, chat_store.new_id(), db_path=self.db)["id"] for p in prompts]

    def test_rename_keeps_the_order_and_survives_the_next_message(self):
        a, _ = self._chat("first")
        b, _ = self._chat("second")
        self.assertEqual(chat_store.rename_chat(a, " My \n title ", db_path=self.db), "My title")
        self.assertEqual([c["id"] for c in chat_store.list_chats(db_path=self.db)], [b, a])
        chat_store.add_turn(a, "more", "k-more", db_path=self.db)
        self.assertEqual(chat_store.get_chat(a, db_path=self.db)["title"], "My title")
        for bad in ("", "   ", "x" * 101, None, 5):
            with self.assertRaises(ValueError):
                chat_store.rename_chat(a, bad, db_path=self.db)
        with self.assertRaises(LookupError):
            chat_store.rename_chat("nope", "x", db_path=self.db)

    def test_search_looks_in_titles_messages_and_answers(self):
        cid, (t1, t2) = self._chat("Tell me about the CAFÉ", "and 100% of_it")
        other, _ = self._chat("something else")
        chat_store.finish_turn(t2, "done", answer="long " * 30 + "The straße\nis here " + "tail " * 30, db_path=self.db)
        chat_store.rename_chat(cid, "Paris", db_path=self.db)

        def search(q):
            return [(f["id"], f["snippet"]) for f in chat_store.search_chats(q, db_path=self.db)]
        self.assertEqual(search("paris"), [(cid, "")])
        self.assertEqual(search("café"), [(cid, "Tell me about the CAFÉ")])
        self.assertEqual(search("0% of_"), [(cid, "and 100% of_it")])
        self.assertEqual(search("%"), [(cid, "and 100% of_it")])  # not a wildcard
        self.assertEqual([hit for hit, _ in search("STRASSE")], [cid])
        (hit, snippet), = search("is here")
        self.assertTrue(snippet.startswith("…") and snippet.endswith("…") and "straße is here" in snippet, snippet)
        self.assertEqual(search("nowhere"), [])
        chat_store.stop_turn(t1, db_path=self.db)
        chat_store.discard_chat(cid, db_path=self.db)
        self.assertEqual(search("paris"), [])

    def test_attention_lists_active_and_ended_turns(self):
        cid, (t1, t2) = self._chat("one", "two")
        chat_store.claim_next_turn(db_path=self.db)
        chat_store.set_turn_approval(t1, {"request_id": "r"}, db_path=self.db)

        def seen():
            return [(t["id"], t["title"], t["status"]) for t in chat_store.attention(db_path=self.db)]
        self.assertEqual(seen(), [(t1, "one", "waiting_approval"), (t2, "one", "queued")])
        chat_store.finish_turn(t1, "done", answer="x", db_path=self.db)
        self.assertEqual(seen(), [(t2, "one", "queued"), (t1, "one", "done")])

    def test_every_change_to_a_turn_raises_rev(self):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t = chat_store.add_turn(c["id"], "one", "k1", db_path=self.db)
        tid = t["id"]
        self.assertGreater(self._rev(tid), 0)

        steps = (
            ("claim_next_turn", lambda: chat_store.claim_next_turn(db_path=self.db)),
            ("set_turn_run", lambda: chat_store.set_turn_run(tid, "r1", db_path=self.db)),
            ("set_turn_approval", lambda: chat_store.set_turn_approval(tid, {"request_id": "a"}, db_path=self.db)),
            ("clear_turn_approval", lambda: chat_store.set_turn_approval(tid, None, db_path=self.db)),
            ("stop_turn", lambda: chat_store.stop_turn(tid, db_path=self.db)),
            ("finish_turn", lambda: chat_store.finish_turn(tid, "stopped", db_path=self.db)),
        )
        for name, step in steps:
            with self.subTest(step=name):
                before = self._rev(tid)
                step()
                after = self._rev(tid)
                self.assertGreater(after, before)

        t2 = chat_store.add_turn(c["id"], "two", "k2", db_path=self.db)
        before = self._rev(t2["id"])
        chat_store.stop_turn(t2["id"], db_path=self.db)
        self.assertGreater(self._rev(t2["id"]), before)

        t3 = chat_store.add_turn(c["id"], "three", "k3", db_path=self.db)
        chat_store.claim_next_turn(db_path=self.db)
        before = self._rev(t3["id"])
        chat_store.recover_interrupted(db_path=self.db)
        self.assertGreater(self._rev(t3["id"]), before)

    def test_list_turns_since(self):
        c = chat_store.create_chat("echo", None, "edit", db_path=self.db)
        t1 = chat_store.add_turn(c["id"], "one", "k1", db_path=self.db)
        t2 = chat_store.add_turn(c["id"], "two", "k2", db_path=self.db)
        t3 = chat_store.add_turn(c["id"], "three", "k3", db_path=self.db)

        turns = chat_store.list_turns(c["id"], db_path=self.db)
        self.assertEqual(len(turns), 3)
        top = max(t["rev"] for t in turns)
        self.assertEqual(chat_store.list_turns(c["id"], since=top, db_path=self.db), [])

        chat_store.finish_turn(t1["id"], "done", answer="x", db_path=self.db)
        newer = chat_store.list_turns(c["id"], since=top, db_path=self.db)
        self.assertEqual([t["id"] for t in newer], [t1["id"]])

        everything = chat_store.list_turns(c["id"], db_path=self.db)
        self.assertEqual([t["id"] for t in everything], [t1["id"], t2["id"], t3["id"]])

    def test_old_database_is_upgraded(self):
        self._make_old_db()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO chats (id, agent, repo, mode, title, state, created, updated) "
                "VALUES ('chat1', 'hermes', NULL, 'edit', 'Old', 'open', 1.0, 1.0)"
            )
            conn.execute(
                "INSERT INTO turns (id, chat_id, key, prompt, status, answer, stop, created, finished) "
                "VALUES ('turn1', 'chat1', 'k1', 'hello', 'done', 'the answer', 0, 1.0, 2.0)"
            )
            conn.execute(
                "INSERT INTO events (chat_id, turn_id, kind, text, created) "
                "VALUES ('chat1', 'turn1', 'text', 'hi there', 1.5)"
            )
            conn.commit()
        finally:
            conn.close()

        turns = chat_store.list_turns("chat1", db_path=self.db)
        self.assertEqual([t["id"] for t in turns], ["turn1"])
        self.assertEqual(turns[0]["answer"], "the answer")
        self.assertEqual(turns[0]["rev"], 0)

        events = chat_store.list_events("chat1", db_path=self.db)
        self.assertEqual([(e["kind"], e["text"]) for e in events], [("text", "hi there")])

        self.assertEqual(self._raw_user_version(), 1)
        self.assertIn("idx_turns_rev", self._raw_index_names())

        new_turn = chat_store.add_turn("chat1", "next", "k2", db_path=self.db)
        self.assertEqual(new_turn["rev"], 1)

    def test_an_existing_database_is_only_opened_by_sqlite(self):
        """Closing any other handle on the file drops the POSIX locks SQLite holds on it."""
        chat_store.list_chats(db_path=self.db)
        with mock.patch.object(chat_store.os, "open", side_effect=AssertionError("chat.db opened outside SQLite")):
            chat_store.list_chats(db_path=self.db)
        self.assertEqual(stat.S_IMODE(os.stat(self.db).st_mode), 0o600)

    def test_new_database_has_version_1(self):
        chat_store.create_chat("hermes", None, "edit", db_path=self.db)
        self.assertEqual(self._raw_user_version(), 1)

    def test_upgrade_from_many_threads_at_once(self):
        self._make_old_db()
        barrier = threading.Barrier(8, timeout=30)
        errors = []
        lock = threading.Lock()

        def worker():
            barrier.wait()
            try:
                chat_store.list_chats(db_path=self.db)
            except BaseException as exc:
                with lock:
                    errors.append(repr(exc))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=60)
        self.assertFalse(any(th.is_alive() for th in threads))
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
