"""SQLite for the logbook: which kinds of line the logs hold (patterns), how often each came per hour,
the warnings and errors themselves, and the reports about them. The raw logs stay files."""
import contextlib
import json
import os
import sqlite3
import time

from . import paths

KEEP_DAYS = 90
KEEP_REPORTS = 1000
EVENTS_PER_HOUR = 50  # lines kept per pattern and hour; the counts are always complete
HOUR, DAY = 3600, 86400

# The categories every logbook starts with. The model may add its own.
CATEGORIES = ("engine", "memory and heat", "request limits", "agent settings", "network and links", "agent job", "harmless")
MAX_CATEGORIES = 27

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS sources (name TEXT PRIMARY KEY, state TEXT NOT NULL)",  # how far it was read
    """CREATE TABLE IF NOT EXISTS patterns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        level TEXT NOT NULL,
        template TEXT NOT NULL,
        example TEXT NOT NULL,
        first REAL NOT NULL,
        last REAL NOT NULL,
        total INTEGER NOT NULL,
        baseline INTEGER NOT NULL DEFAULT 0,
        category TEXT,
        cause TEXT
    )""",  # level: E, W or I. baseline: was already in the log at the first look. cause: from a report marked right
    """CREATE TABLE IF NOT EXISTS counts (
        pattern INTEGER NOT NULL, hour INTEGER NOT NULL, n INTEGER NOT NULL,
        PRIMARY KEY (pattern, hour)
    ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        pattern INTEGER NOT NULL, t REAL NOT NULL, text TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_events_pattern ON events(pattern, t)",
    """CREATE TABLE IF NOT EXISTS reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        pattern INTEGER,
        source TEXT NOT NULL,
        created REAL NOT NULL,
        why TEXT NOT NULL,
        made_by TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        written REAL,
        seconds REAL,
        tries INTEGER NOT NULL DEFAULT 0,
        category TEXT,
        cause TEXT NOT NULL DEFAULT '',
        evidence TEXT NOT NULL DEFAULT '[]',
        sure TEXT NOT NULL DEFAULT '',
        suggestion TEXT NOT NULL DEFAULT '',
        verdict TEXT NOT NULL DEFAULT '',
        verdict_at REAL
    )""",  # kind: new, repeat, burst or daily. made_by: '' (not explained yet), rules or model. verdict: right, wrong or ''
    "CREATE INDEX IF NOT EXISTS idx_reports_pattern ON reports(pattern, created)",
    "CREATE TABLE IF NOT EXISTS categories (name TEXT PRIMARY KEY, created REAL NOT NULL)",  # only the added ones
)


@contextlib.contextmanager
def _db():
    os.makedirs(os.path.dirname(paths.LOGBOOK_DB), exist_ok=True)
    if not os.path.exists(paths.LOGBOOK_DB):  # private from the start: log lines can hold parts of a chat
        os.close(os.open(paths.LOGBOOK_DB, os.O_CREAT | os.O_RDWR, 0o600))
    conn = sqlite3.connect(paths.LOGBOOK_DB, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        with conn:
            for stmt in _SCHEMA:
                conn.execute(stmt)
            yield conn
    finally:
        conn.close()


def _read(sql, args=()):
    """Rows as dicts. Looking at an empty logbook must not create the file."""
    if not os.path.exists(paths.LOGBOOK_DB):
        return []
    with _db() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def _marks(values):
    return ", ".join("?" * len(values))


# ---------------------------------------------------------------- what the collector writes

def source_state(name):
    rows = _read("SELECT state FROM sources WHERE name = ?", (name,))
    return json.loads(rows[0]["state"]) if rows else {}


def source_patterns(name):
    return _read("SELECT * FROM patterns WHERE source = ? ORDER BY id", (name,))


def save(source, state, patterns, counts, events):
    """One look at one log, all or nothing, so that no line is counted twice or lost.

    patterns: dicts of the patterns seen; one without an id is new and gets it here.
    counts: {(index in patterns, hour): n}. events: [(index in patterns, t, text)]."""
    ids = []
    with _db() as conn:
        for p in patterns:
            if p.get("id"):
                conn.execute("UPDATE patterns SET template = ?, last = MAX(last, ?), total = total + ? WHERE id = ?",
                             (p["template"], p["last"], p["seen"], p["id"]))
                ids.append(p["id"])
            else:
                ids.append(conn.execute(
                    "INSERT INTO patterns (source, level, template, example, first, last, total, baseline) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (source, p["level"], p["template"], p["example"], p["first"], p["last"], p["seen"],
                     int(p["baseline"]))).lastrowid)
        for (i, hour), n in counts.items():
            if not conn.execute("UPDATE counts SET n = n + ? WHERE pattern = ? AND hour = ?", (n, ids[i], hour)).rowcount:
                conn.execute("INSERT INTO counts VALUES (?, ?, ?)", (ids[i], hour, n))
        room = {}
        for i, t, text in events:
            key = (ids[i], int(t // HOUR))
            if key not in room:
                room[key] = EVENTS_PER_HOUR - conn.execute(
                    "SELECT COUNT(*) FROM events WHERE pattern = ? AND t >= ? AND t < ?",
                    (key[0], key[1] * HOUR, (key[1] + 1) * HOUR)).fetchone()[0]
            if room[key] > 0:
                room[key] -= 1
                conn.execute("INSERT INTO events (pattern, t, text) VALUES (?, ?, ?)", (key[0], t, text))
        conn.execute("INSERT OR REPLACE INTO sources VALUES (?, ?)", (source, json.dumps(state)))
    for p, i in zip(patterns, ids):
        p["id"] = i


def forget_old(now=None):
    """Called about once a day."""
    old = (now or time.time()) - KEEP_DAYS * DAY
    if not os.path.exists(paths.LOGBOOK_DB):
        return
    with _db() as conn:
        conn.execute("DELETE FROM counts WHERE hour < ?", (int(old // HOUR),))
        conn.execute("DELETE FROM events WHERE t < ?", (old,))
        conn.execute("DELETE FROM reports WHERE id <= (SELECT MAX(id) FROM reports) - ?", (KEEP_REPORTS,))
        conn.execute("DELETE FROM patterns WHERE last < ? AND cause IS NULL "
                     "AND id NOT IN (SELECT pattern FROM reports WHERE pattern IS NOT NULL)", (old,))


# ---------------------------------------------------------------- what the checks ask

def pattern(pattern_id):
    rows = _read("SELECT * FROM patterns WHERE id = ?", (pattern_id,))
    return rows[0] if rows else None


def count_since(pattern_id, since):
    return _read("SELECT COALESCE(SUM(n), 0) AS n FROM counts WHERE pattern = ? AND hour >= ?",
                 (pattern_id, int(since // HOUR)))[0]["n"]


def hourly(pattern_id, source, since, until):
    """(this pattern's count, the hours in which the source wrote anything), both from `since` up to
    the hour of `until`, which is left out."""
    span = (int(since // HOUR), int(until // HOUR))
    n = _read("SELECT COALESCE(SUM(n), 0) AS n FROM counts WHERE pattern = ? AND hour >= ? AND hour < ?",
              (pattern_id,) + span)[0]["n"]
    hours = _read("SELECT COUNT(DISTINCT c.hour) AS n FROM counts c JOIN patterns p ON p.id = c.pattern "
                  "WHERE p.source = ? AND c.hour >= ? AND c.hour < ?", (source,) + span)[0]["n"]
    return n, hours


def events(pattern_id, limit=8):
    """The latest lines of a pattern, oldest first."""
    return _read("SELECT * FROM events WHERE pattern = ? ORDER BY t DESC, id DESC LIMIT ?", (pattern_id, limit))[::-1]


def notable(since, sources, limit=30):
    """The warnings and errors since then: errors first, then the most frequent."""
    return _read("SELECT p.*, SUM(c.n) AS n FROM patterns p JOIN counts c ON c.pattern = p.id "
                 "WHERE c.hour >= ? AND p.level IN ('E', 'W') AND p.source IN (%s) GROUP BY p.id "
                 "ORDER BY p.level = 'E' DESC, n DESC LIMIT ?" % _marks(sources),
                 (int(since // HOUR),) + tuple(sources) + (limit,))


def totals(sources):
    """{source: {"lines", "patterns", "last"}}"""
    return {r["source"]: r for r in _read(
        "SELECT source, SUM(total) AS lines, COUNT(*) AS patterns, MAX(last) AS last FROM patterns "
        "WHERE source IN (%s) GROUP BY source" % _marks(sources), tuple(sources))}


# ---------------------------------------------------------------- reports

def add_report(kind, source, why, pattern_id=None, now=None):
    with _db() as conn:
        return conn.execute("INSERT INTO reports (kind, pattern, source, created, why) VALUES (?, ?, ?, ?, ?)",
                            (kind, pattern_id, source, now or time.time(), why)).lastrowid


def explain(report_id, made_by, category, cause, suggestion="", sure="", evidence=(), model="", seconds=None, now=None):
    with _db() as conn:
        conn.execute("UPDATE reports SET made_by = ?, category = ?, cause = ?, suggestion = ?, sure = ?, evidence = ?, "
                     "model = ?, seconds = ?, written = ? WHERE id = ?",
                     (made_by, category, cause, suggestion, sure, json.dumps(list(evidence)), model, seconds,
                      now or time.time(), report_id))


def failed(report_id):
    with _db() as conn:
        conn.execute("UPDATE reports SET tries = tries + 1 WHERE id = ?", (report_id,))


def report(report_id):
    rows = _read("SELECT * FROM reports WHERE id = ?", (int(report_id),))
    return rows[0] if rows else None


def reports(sources, limit=30, kinds=("new", "repeat", "burst", "daily")):
    return _read("SELECT r.*, p.template, p.example FROM reports r LEFT JOIN patterns p ON p.id = r.pattern "
                 "WHERE r.source IN (%s) AND r.kind IN (%s) ORDER BY r.id DESC LIMIT ?" % (_marks(sources), _marks(kinds)),
                 tuple(sources) + tuple(kinds) + (limit,))


def last_report(pattern_id):
    rows = _read("SELECT * FROM reports WHERE pattern = ? ORDER BY id DESC LIMIT 1", (pattern_id,))
    return rows[0] if rows else None


def reports_since(since):
    return _read("SELECT * FROM reports WHERE created >= ? ORDER BY id", (since,))


def written_since(since):
    return _read("SELECT COUNT(*) AS n FROM reports WHERE made_by = 'model' AND written >= ?", (since,))[0]["n"] \
        if os.path.exists(paths.LOGBOOK_DB) else 0


def unexplained(since, tries, limit=1):
    """Reports that still need the model, oldest first."""
    return _read("SELECT * FROM reports WHERE made_by = '' AND created >= ? AND tries < ? ORDER BY tries, id LIMIT ?",
                 (since, tries, limit))


def unmarked():
    """Explained, but nobody said yet whether it was right."""
    rows = _read("SELECT COUNT(*) AS n FROM reports WHERE made_by != '' AND verdict = ''")
    return rows[0]["n"] if rows else 0


def mark(report_id, verdict, now=None):
    """Right: the pattern gets this cause, and isn't reported again. The report, or None when it is gone."""
    with _db() as conn:
        row = conn.execute("SELECT * FROM reports WHERE id = ? AND made_by != ''", (int(report_id),)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE reports SET verdict = ?, verdict_at = ? WHERE id = ?",
                     (verdict, now or time.time(), row["id"]))
        if row["pattern"]:
            if verdict == "right":
                conn.execute("UPDATE patterns SET category = ?, cause = ? WHERE id = ?",
                             (row["category"], row["cause"], row["pattern"]))
            else:  # take back only what this very report had said
                conn.execute("UPDATE patterns SET category = NULL, cause = NULL WHERE id = ? AND cause = ?",
                             (row["pattern"], row["cause"]))
        return dict(row)


def score():
    """{made_by: {"right", "wrong"}} of the marked reports. A day's summary explains no case, so it doesn't count."""
    out = {"rules": {"right": 0, "wrong": 0}, "model": {"right": 0, "wrong": 0}}
    for r in _read("SELECT made_by, verdict, COUNT(*) AS n FROM reports WHERE made_by != '' AND verdict != '' "
                   "AND kind != 'daily' GROUP BY made_by, verdict"):
        out[r["made_by"]][r["verdict"]] = r["n"]
    return out


def examples(limit=6):
    """Marked reports about patterns, newest first: what the model learns from."""
    return _read("SELECT r.category, r.cause, r.verdict, p.template FROM reports r JOIN patterns p ON p.id = r.pattern "
                 "WHERE r.verdict != '' ORDER BY r.verdict_at DESC LIMIT ?", (limit,))


# ---------------------------------------------------------------- categories

def categories():
    """[{name, reports, added}]: the fixed ones, then those the model or you added."""
    used = {r["category"]: r["n"] for r in
            _read("SELECT category, COUNT(*) AS n FROM reports WHERE category IS NOT NULL GROUP BY category")}
    added = [r["name"] for r in _read("SELECT name FROM categories ORDER BY created, name")]
    return [{"name": n, "reports": used.get(n, 0), "added": n in added} for n in list(CATEGORIES) + added]


def add_category(name, now=None):
    """False when there are too many: the report then keeps an existing one."""
    names = [c["name"] for c in categories()]
    if name in names:
        return True
    if len(names) >= MAX_CATEGORIES:
        return False
    with _db() as conn:
        conn.execute("INSERT OR IGNORE INTO categories VALUES (?, ?)", (name, now or time.time()))
    return True


def rename_category(old, new, now=None):
    """Give an added category another name. An existing name merges the two."""
    with _db() as conn:
        for table in ("reports", "patterns"):
            conn.execute("UPDATE %s SET category = ? WHERE category = ?" % table, (new, old))
        conn.execute("DELETE FROM categories WHERE name = ?", (old,))
        if new not in CATEGORIES:
            conn.execute("INSERT OR IGNORE INTO categories VALUES (?, ?)", (new, now or time.time()))
