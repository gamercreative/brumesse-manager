"""SQLite persistence for Brumesse chat: chats, turns, events, and the single FIFO queue."""
import contextlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time

from . import paths

TURN_STATUSES = ("queued", "running", "waiting_approval", "done", "failed", "stopped", "interrupted")
ACTIVE_STATUSES = ("queued", "running", "waiting_approval")
APPROVAL_WAIT = 60 * 60  # seconds: a request nobody answers for this long is denied
TERMINAL_STATUSES = ("done", "failed", "stopped", "interrupted")
EVENT_KINDS = ("text", "tool", "tool_result", "status", "check", "warning")

PROMPT_MAX = 20000
EVENT_MAX = 20000
EVENT_CUT_NOTICE = "\n... [event cut at 20,000 characters]"
MAX_EVENTS_PAGE = 500
TITLE_MAX = 100
SEARCH_MAX = 200     # characters in a search
SEARCH_RESULTS = 50  # chats in its answer
SNIPPET_AROUND = 40  # characters shown on each side of what was found

SCHEMA_VERSION = 1  # PRAGMA user_version; 0 is a database from before turns had a rev
BUSY_SECONDS = 5.0

# Every insert or update of a turn gives it the next number, so a window can ask what changed since N.
_NEXT_REV = "(SELECT COALESCE(MAX(rev), 0) + 1 FROM turns)"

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
        finished REAL,
        rev INTEGER NOT NULL DEFAULT 0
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


_CREATE_LOCK = threading.Lock()


def _ensure_private_file(path):
    """Create the database file, readable by this user only, if it isn't there yet.

    Never open an existing one: closing any handle on a file drops all POSIX locks this process
    holds on it, and SQLite's locks for our other connections are among them."""
    with _CREATE_LOCK:
        if not os.path.exists(path):
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    os.chmod(path, 0o600)


def _use_wal(conn):
    """In WAL mode readers don't block the writer. Changing into it doesn't wait for other
    connections by itself, so keep trying for as long as any other statement would wait."""
    deadline = time.monotonic() + BUSY_SECONDS
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _schema_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _ensure_schema(conn):
    """Create the tables, or bring those of an older version up to date."""
    if _schema_version(conn) >= SCHEMA_VERSION:
        return
    with _tx(conn):
        if _schema_version(conn) >= SCHEMA_VERSION:
            return  # another connection did it while this one waited
        for stmt in _SCHEMA_STATEMENTS:
            conn.execute(stmt)
        if "rev" not in [r["name"] for r in conn.execute("PRAGMA table_info(turns)")]:
            conn.execute("ALTER TABLE turns ADD COLUMN rev INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_turns_rev ON turns(rev)")
        conn.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)


@contextlib.contextmanager
def connect(db_path=None):
    """Open one SQLite connection for this call and close it when done."""
    path = db_path or paths.CHAT_DB
    _ensure_private_file(path)
    conn = sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        _use_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        _ensure_schema(conn)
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


def rename_chat(chat_id, title, db_path=None):
    """Give a chat another title. It keeps its place in the list, which is sorted by the last message."""
    title = " ".join(title.split()) if isinstance(title, str) else ""
    if not title or len(title) > TITLE_MAX:
        raise ValueError("title must be 1 to %d characters" % TITLE_MAX)
    with connect(db_path) as conn, _tx(conn):
        if conn.execute("UPDATE chats SET title = ? WHERE id = ? AND state = 'open'", (title, chat_id)).rowcount == 0:
            raise LookupError("no such chat")
    return title


def _holds(text, needle):
    """SQLite's own LIKE only ignores the case of A to Z, so É would not find é."""
    return int(needle in (text or "").casefold())


def _snippet(text, needle):
    """One line around the first match, or "" when `text` doesn't hold it."""
    m = re.search(re.escape(needle), text or "", re.IGNORECASE)
    if m is None:  # casefold() can match what the line above can't, such as ß for ss
        return " ".join((text or "").split())[:2 * SNIPPET_AROUND] if _holds(text, needle.casefold()) else ""
    start, end = max(0, m.start() - SNIPPET_AROUND), m.end() + SNIPPET_AROUND
    return ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")


def search_chats(query, db_path=None):
    """Open chats with `query` in their title, a message or an answer, newest first: [{id, snippet}].
    The snippet comes from the newest message or answer that holds it, "" when only the title does."""
    query = query.strip() if isinstance(query, str) else ""
    if not query or len(query) > SEARCH_MAX:
        raise ValueError("search for 1 to %d characters" % SEARCH_MAX)
    needle = query.casefold()
    found = []
    with connect(db_path) as conn:
        conn.create_function("holds", 2, _holds)
        for chat in conn.execute(
            "SELECT id, title FROM chats WHERE state = 'open' ORDER BY updated DESC, rowid DESC"
        ).fetchall():
            turn = conn.execute(
                "SELECT prompt, answer FROM turns WHERE chat_id = ? AND (holds(prompt, ?) OR holds(answer, ?)) "
                "ORDER BY created DESC, rowid DESC LIMIT 1", (chat["id"], needle, needle),
            ).fetchone()
            if turn is None and not _holds(chat["title"], needle):
                continue
            snippet = (_snippet(turn["prompt"], query) or _snippet(turn["answer"], query)) if turn else ""
            found.append({"id": chat["id"], "snippet": snippet})
            if len(found) == SEARCH_RESULTS:
                break
    return found


def attention(db_path=None):
    """What the window needs to tell you about chats while you look elsewhere: every turn that is
    active and the last ones that ended. [{id, chat_id, title, status}]"""
    columns = "SELECT t.id, t.chat_id, c.title, t.status FROM turns t JOIN chats c ON c.id = t.chat_id "
    with connect(db_path) as conn:
        rows = conn.execute(
            columns + "WHERE t.status IN ('queued', 'running', 'waiting_approval') ORDER BY t.created, t.rowid"
        ).fetchall() + conn.execute(
            columns + "WHERE t.finished IS NOT NULL ORDER BY t.finished DESC LIMIT 10"
        ).fetchall()
    return [dict(r) for r in rows]


def active_turns(db_path=None):
    """The jobs that run, wait for an answer or are queued, oldest first, without their text:
    [{id, agent, status, started, last_event}]."""
    if not os.path.exists(db_path or paths.CHAT_DB):
        return []  # looking must not create the file
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT t.id, c.agent, t.status, t.started, (SELECT MAX(e.created) FROM events e WHERE e.turn_id = t.id "
            "AND e.chat_id = t.chat_id) AS last_event FROM turns t JOIN chats c ON c.id = t.chat_id "
            "WHERE t.status IN ('queued', 'running', 'waiting_approval') ORDER BY t.created, t.rowid").fetchall()
    return [dict(r) for r in rows]


def export_turns(since=0.0, db_path=None):
    """Every turn of the open chats made at or after `since` (a timestamp), oldest first, for a record
    outside Brumesse. No path of this machine is in it."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT t.id AS turn, t.chat_id AS chat, c.title, c.agent, c.repo, c.mode, t.status, t.prompt, "
            "t.answer, t.error, t.created, t.finished FROM turns t JOIN chats c ON c.id = t.chat_id "
            "WHERE c.state = 'open' AND t.created >= ? ORDER BY t.created, t.rowid", (since,)
        ).fetchall()
    return [dict(r) for r in rows]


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
            "INSERT INTO turns (id, chat_id, key, prompt, status, stop, client, created, rev) "
            "VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, %s)" % _NEXT_REV,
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


def list_turns(chat_id, since=None, db_path=None):
    """The turns of a chat, oldest first. With `since`, only those that changed after that rev."""
    where, args = "chat_id = ?", [chat_id]
    if since is not None:
        where += " AND rev > ?"
        args.append(int(since))
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM turns WHERE %s ORDER BY created ASC, rowid ASC" % where, args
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
            "UPDATE turns SET status = 'running', started = ?, rev = %s WHERE id = ?" % _NEXT_REV,
            (now, trow["id"]),
        )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, trow["chat_id"]))
        crow = conn.execute("SELECT * FROM chats WHERE id = ?", (trow["chat_id"],)).fetchone()
        trow = conn.execute("SELECT * FROM turns WHERE id = ?", (trow["id"],)).fetchone()
    return _chat_dict(crow), _turn_dict(trow)


def recover_interrupted(db_path=None):
    """Mark turns left running or waiting_approval by a process that is gone as interrupted; returns them."""
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM turns WHERE status IN ('running', 'waiting_approval')"
        ).fetchall()]
        for tid in ids:
            conn.execute(
                "UPDATE turns SET status = 'interrupted', approval = NULL, finished = ?, "
                "error = COALESCE(error, 'Brumesse restarted during this turn.'), rev = %s "
                "WHERE id = ?" % _NEXT_REV,
                (now, tid),
            )
        rows = [conn.execute("SELECT * FROM turns WHERE id = ?", (tid,)).fetchone() for tid in ids]
    return [_turn_dict(r) for r in rows]


def stop_turn(turn_id, db_path=None):
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        if row["status"] == "queued":
            conn.execute(
                "UPDATE turns SET status = 'stopped', stop = 1, finished = ?, rev = %s WHERE id = ?" % _NEXT_REV,
                (now, turn_id),
            )
            conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, row["chat_id"]))
        elif row["status"] in ("running", "waiting_approval"):
            conn.execute("UPDATE turns SET stop = 1, rev = %s WHERE id = ?" % _NEXT_REV, (turn_id,))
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


def set_chat_git(chat_id, branch, worktree, base_sha, db_path=None):
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE chats SET branch = ?, worktree = ?, base_sha = ? WHERE id = ?",
                     (branch, worktree, base_sha, chat_id))


def set_chat_pr(chat_id, url, db_path=None):
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE chats SET pr_url = ?, updated = ? WHERE id = ?", (url, time.time(), chat_id))


def discarded_with_worktree(db_path=None):
    """Discarded chats whose folder hasn't been removed yet."""
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM chats WHERE state = 'discarded' AND worktree IS NOT NULL").fetchall()
    return [_chat_dict(r) for r in rows]


def set_turn_commit(turn_id, commit_sha, db_path=None):
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE turns SET commit_sha = ?, rev = %s WHERE id = ?" % _NEXT_REV, (commit_sha, turn_id))


def set_turn_check(turn_id, check_status, db_path=None):
    if check_status not in ("passed", "failed"):
        raise ValueError("invalid check status %r" % check_status)
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE turns SET check_status = ?, rev = %s WHERE id = ?" % _NEXT_REV, (check_status, turn_id))


def set_turn_run(turn_id, run_id, db_path=None):
    with connect(db_path) as conn, _tx(conn):
        conn.execute("UPDATE turns SET run_id = ?, rev = %s WHERE id = ?" % _NEXT_REV, (run_id, turn_id))


def _same_request(a, b):
    return all(a.get(k) == b.get(k) for k in ("request_id", "execution_generation"))


def set_turn_approval(turn_id, approval, db_path=None, answered=None):
    """Save what an agent asks for, or None once it is answered. `expires` is added here, so that a
    request that is read again keeps its time and a new one gets the full wait.

    `answered`: clear only the request with this id. The agent may have asked for the next thing
    already, and that one must stay visible. Returns whether the turn waits for nothing now."""
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT chat_id, status, approval FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        if approval is not None:
            old = _turn_dict(row)["approval"]
            known = old and _same_request(old, approval) and old.get("expires")
            approval = dict(approval, expires=known or now + APPROVAL_WAIT)
            new_status = "waiting_approval" if row["status"] == "running" else row["status"]
            conn.execute(
                "UPDATE turns SET approval = ?, status = ?, rev = %s WHERE id = ?" % _NEXT_REV,
                (json.dumps(approval), new_status, turn_id),
            )
        else:
            old = _turn_dict(row)["approval"]
            if answered is not None and old and old.get("request_id") != answered:
                return False
            new_status = "running" if row["status"] == "waiting_approval" else row["status"]
            conn.execute(
                "UPDATE turns SET approval = NULL, status = ?, rev = %s WHERE id = ?" % _NEXT_REV,
                (new_status, turn_id),
            )
        conn.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, row["chat_id"]))
    return approval is None


def expired_approvals(now=None, db_path=None):
    """The turns whose request has waited too long."""
    now = time.time() if now is None else now
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM turns WHERE status = 'waiting_approval'").fetchall()
    turns = [_turn_dict(r) for r in rows]
    return [t for t in turns if t["approval"] and now >= t["approval"].get("expires", now + 1)]


def finish_turn(turn_id, status, answer=None, error=None, db_path=None):
    if status not in TERMINAL_STATUSES:
        raise ValueError("invalid terminal status %r" % status)
    now = time.time()
    with connect(db_path) as conn, _tx(conn):
        row = conn.execute("SELECT chat_id FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            raise LookupError("no such turn")
        conn.execute(
            "UPDATE turns SET status = ?, answer = ?, error = ?, approval = NULL, finished = ?, rev = %s "
            "WHERE id = ?" % _NEXT_REV,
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
