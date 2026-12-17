"""SQLite persistence for Brumesse chat: chats, turns, events, and the single FIFO queue."""
import contextlib
import json
import os
import secrets
import sqlite3
import time

from . import paths

TURN_STATUSES = ("queued", "running", "waiting_approval", "done", "failed", "stopped", "interrupted")
ACTIVE_STATUSES = ("queued", "running", "waiting_approval")
TERMINAL_STATUSES = ("done", "failed", "stopped", "interrupted")
EVENT_KINDS = ("text", "tool", "tool_result", "status", "check", "warning")

PROMPT_MAX = 20000
EVENT_MAX = 20000
EVENT_CUT_NOTICE = "\n... [event cut at 20,000 characters]"
MAX_EVENTS_PAGE = 500

_SCHEMA_STATEMENTS = (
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


def new_id():
    return secrets.token_hex(6)


def _ensure_private_file(path):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)


@contextlib.contextmanager
def connect(db_path=None):
    """Open one SQLite connection for this call and close it when done."""
    path = db_path or paths.CHAT_DB
    _ensure_private_file(path)
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone()
        if not row:
            with _tx(conn):
                for stmt in _SCHEMA_STATEMENTS:
                    conn.execute(stmt)
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _tx(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    else:
        conn.execute("COMMIT")


def _chat_dict(row):
    if row is None:
        return None
    return dict(row)


def public_chat(chat):
    """Copy of a chat record safe to send over HTTP or CLI JSON (never exposes worktree paths)."""
    if chat is None:
        return None
    out = dict(chat)
    out.pop("worktree", None)
    return out


def _turn_dict(row):
    if row is None:
        return None
    d = dict(row)
    raw = d.get("approval")
    if isinstance(raw, str) and raw:
        try:
            d["approval"] = json.loads(raw)
        except ValueError:
            d["approval"] = None
    else:
        d["approval"] = None
    d["stop"] = bool(d.get("stop"))
    return d


def _event_dict(row):
    return dict(row) if row is not None else None


def _clip_event(text):
    text = str(text or "")
    if len(text) <= EVENT_MAX:
        return text
    keep = EVENT_MAX - len(EVENT_CUT_NOTICE)
    return text[:keep] + EVENT_CUT_NOTICE


def create_chat(agent, repo, mode, db_path=None):
    now = time.time()
    cid = new_id()
    with connect(db_path) as conn, _tx(conn):
        conn.execute(
            "INSERT INTO chats (id, agent, repo, mode, title, state, created, updated) "
            "VALUES (?, ?, ?, ?, '', 'open', ?, ?)",
            (cid, agent, repo, mode, now, now),
        )
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (cid,)).fetchone()
    return _chat_dict(row)


def get_chat(chat_id, db_path=None):
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _chat_dict(row)


def list_chats(include_discarded=False, db_path=None):
    with connect(db_path) as conn:
        where = "" if include_discarded else "WHERE state = 'open'"
        chats = [public_chat(_chat_dict(r)) for r in conn.execute(
            "SELECT * FROM chats %s ORDER BY updated DESC, rowid DESC" % where
        ).fetchall()]
        queued_rows = conn.execute(
            "SELECT id, chat_id FROM turns WHERE status = 'queued' ORDER BY created ASC, rowid ASC"
        ).fetchall()
        qpos = {}
        for idx, r in enumerate(queued_rows, 1):
            qpos.setdefault(r["chat_id"], idx)
        latest_rows = conn.execute(
            "SELECT chat_id, status FROM turns ORDER BY created ASC, rowid ASC"
        ).fetchall()
        latest = {}
        for r in latest_rows:
            latest[r["chat_id"]] = r["status"]
        for c in chats:
            c["status"] = latest.get(c["id"])
            c["queue_pos"] = qpos.get(c["id"])
    return chats


def queue_snapshot(db_path=None):
    with connect(db_path) as conn:
        running = conn.execute(
            "SELECT id, chat_id, status FROM turns WHERE status IN ('running', 'waiting_approval') "
            "ORDER BY created ASC, rowid ASC LIMIT 1"
        ).fetchone()
        queued = conn.execute(
            "SELECT id, chat_id FROM turns WHERE status = 'queued' ORDER BY created ASC, rowid ASC"
        ).fetchall()
    return {
        "running": {"turn_id": running["id"], "chat_id": running["chat_id"], "status": running["status"]}
        if running else None,
        "queued": [{"turn_id": r["id"], "chat_id": r["chat_id"], "position": i}
                   for i, r in enumerate(queued, 1)],
    }


def add_turn(chat_id, prompt, key, client=None, db_path=None):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > PROMPT_MAX:
        raise ValueError("message must be 1 to %d characters" % PROMPT_MAX)
    if not isinstance(key, str) or not key.strip() or len(key.strip()) > 128:
        raise ValueError("key must be a non-empty string (up to 128 characters)")
    key = key.strip()
    now = time.time()
    tid = new_id()
    with connect(db_path) as conn, _tx(conn):
        existing = conn.execute("SELECT * FROM turns WHERE key = ?", (key,)).fetchone()
        if existing is not None:
            if existing["chat_id"] != chat_id:
                raise ValueError("key already used on another chat")
            return _turn_dict(existing)
        chat = conn.execute("SELECT id, title, state FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat is None:
            raise LookupError("no such chat")
        if chat["state"] != "open":
            raise ValueError("chat is discarded")
        conn.execute(
            "INSERT INTO turns (id, chat_id, key, prompt, status, stop, client, created) "
            "VALUES (?, ?, ?, ?, 'queued', 0, ?, ?)",
            (tid, chat_id, key, prompt, client, now),
        )
        if not chat["title"]:
            title = " ".join(prompt.split())[:60]
            conn.execute("UPDATE chats SET title = ?, updated = ? WHERE id = ?", (title, now, chat_id))
        else:
            conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, chat_id))
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (tid,)).fetchone()
    return _turn_dict(row)


def get_turn(turn_id, db_path=None):
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return _turn_dict(row)


def list_turns(chat_id, db_path=None):
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM turns WHERE chat_id = ? ORDER BY created ASC, rowid ASC", (chat_id,)
        ).fetchall()
    return [_turn_dict(r) for r in rows]


def add_event(chat_id, turn_id, kind, text, db_path=None):
    if kind not in EVENT_KINDS:
        raise ValueError("unknown event kind %r" % kind)
    now = time.time()
    clipped = _clip_event(text)
    with connect(db_path) as conn, _tx(conn):
        cur = conn.execute(
            "INSERT INTO events (chat_id, turn_id, kind, text, created) VALUES (?, ?, ?, ?, ?)",
            (chat_id, turn_id, kind, clipped, now),
        )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, chat_id))
        row = conn.execute("SELECT * FROM events WHERE seq = ?", (cur.lastrowid,)).fetchone()
    return _event_dict(row)


def list_events(chat_id, after=0, limit=MAX_EVENTS_PAGE, db_path=None):
    after = max(0, int(after or 0))
    limit = max(1, min(int(limit or MAX_EVENTS_PAGE), MAX_EVENTS_PAGE))
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE chat_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
            (chat_id, after, limit),
        ).fetchall()
    return [_event_dict(r) for r in rows]


def claim_next_turn(db_path=None):
    """Atomically claim the oldest queued turn as running; returns (chat, turn) or None."""
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        trow = conn.execute(
            "SELECT * FROM turns WHERE status = 'queued' ORDER BY created ASC, rowid ASC LIMIT 1"
        ).fetchone()
        if trow is None:
            return None
        conn.execute(
            "UPDATE turns SET status = 'running', started = ? WHERE id = ?",
            (now, trow["id"]),
        )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, trow["chat_id"]))
        crow = conn.execute("SELECT * FROM chats WHERE id = ?", (trow["chat_id"],)).fetchone()
        trow = conn.execute("SELECT * FROM turns WHERE id = ?", (trow["id"],)).fetchone()
    return _chat_dict(crow), _turn_dict(trow)


def recover_interrupted(db_path=None):
    """Mark turns left running or waiting_approval from a prior process as interrupted."""
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        cur = conn.execute(
            "UPDATE turns SET status = 'interrupted', approval = NULL, finished = ?, "
            "error = COALESCE(error, 'Interrupted by restart') "
            "WHERE status IN ('running', 'waiting_approval')",
            (now,),
        )
        return cur.rowcount


def stop_turn(turn_id, db_path=None):
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        if row["status"] == "queued":
            conn.execute(
                "UPDATE turns SET status = 'stopped', stop = 1, finished = ? WHERE id = ?",
                (now, turn_id),
            )
            conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, row["chat_id"]))
        elif row["status"] in ("running", "waiting_approval"):
            conn.execute("UPDATE turns SET stop = 1 WHERE id = ?", (turn_id,))
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return _turn_dict(row)


def is_turn_stopped(turn_id, db_path=None):
    with connect(db_path) as conn:
        row = conn.execute("SELECT stop FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return bool(row and row["stop"])


def set_chat_session(chat_id, session_id, db_path=None):
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        conn.execute(
            "UPDATE chats SET session_id = ?, updated = ? WHERE id = ?",
            (session_id, now, chat_id),
        )


def set_turn_run(turn_id, run_id, db_path=None):
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE turns SET run_id = ? WHERE id = ?", (run_id, turn_id))


def set_turn_approval(turn_id, approval, db_path=None):
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT chat_id, status FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        if approval is not None:
            new_status = "waiting_approval" if row["status"] == "running" else row["status"]
            conn.execute(
                "UPDATE turns SET approval = ?, status = ? WHERE id = ?",
                (json.dumps(approval), new_status, turn_id),
            )
        else:
            new_status = "running" if row["status"] == "waiting_approval" else row["status"]
            conn.execute(
                "UPDATE turns SET approval = NULL, status = ? WHERE id = ?",
                (new_status, turn_id),
            )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, row["chat_id"]))


def finish_turn(turn_id, status, answer=None, error=None, db_path=None):
    if status not in TERMINAL_STATUSES:
        raise ValueError("invalid terminal status %r" % status)
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT chat_id FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        conn.execute(
            "UPDATE turns SET status = ?, answer = ?, error = ?, approval = NULL, finished = ? WHERE id = ?",
            (status, answer, error, now, turn_id),
        )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, row["chat_id"]))
        out = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return _turn_dict(out)


def has_active_turn(chat_id, db_path=None):
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM turns WHERE chat_id = ? AND status IN ('queued', 'running', 'waiting_approval') LIMIT 1",
            (chat_id,),
        ).fetchone()
    return row is not None


def discard_chat(chat_id, db_path=None):
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        chat = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat is None:
            raise LookupError("no such chat")
        active = conn.execute(
            "SELECT 1 FROM turns WHERE chat_id = ? AND status IN ('queued', 'running', 'waiting_approval') LIMIT 1",
            (chat_id,),
        ).fetchone()
        if active is not None:
            raise RuntimeError("Cannot discard a chat while a turn is active.")
        conn.execute("UPDATE chats SET state = 'discarded', updated = ? WHERE id = ?", (now, chat_id))
        chat = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return public_chat(_chat_dict(chat))
