"""SQLite for the Health page: a week of readings, and the alerts."""
import contextlib
import os
import sqlite3
import time

from . import paths

KEEP_DAYS = 7
KEEP_ALERTS = 200

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS samples (
        t INTEGER PRIMARY KEY,
        cpu REAL, gpu REAL,
        mem REAL,
        swap REAL
    )""",  # °C, °C, percent in use, MB
    """CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT NOT NULL,
        level TEXT NOT NULL,
        title TEXT NOT NULL,
        text TEXT NOT NULL,
        created REAL NOT NULL,
        ended REAL,
        dismissed INTEGER NOT NULL DEFAULT 0
    )""",
    # Two threads that notice the same problem at once open one alert, not two.
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_open ON alerts(key) WHERE ended IS NULL",
)


@contextlib.contextmanager
def _db():
    os.makedirs(os.path.dirname(paths.HEALTH_DB), exist_ok=True)
    conn = sqlite3.connect(paths.HEALTH_DB, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        with conn:
            for stmt in _SCHEMA:
                conn.execute(stmt)
            yield conn
    finally:
        conn.close()


def _read(sql, args=()):
    """Rows as dicts. Looking at an empty history must not create the file."""
    if not os.path.exists(paths.HEALTH_DB):
        return []
    with _db() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


# ---------------------------------------------------------------- readings

def add_sample(cpu, gpu, mem, swap, now=None):
    now = int(now or time.time())
    with _db() as conn:
        conn.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?)", (now, cpu, gpu, mem, swap))
        conn.execute("DELETE FROM samples WHERE t < ?", (now - KEEP_DAYS * 86400,))


def series(since, step):
    """One row per `step` seconds that has readings. Each holds the highest value, so that a short
    peak doesn't disappear from a long graph."""
    return _read("SELECT (t / ?) * ? AS t, MAX(cpu) AS cpu, MAX(gpu) AS gpu, MAX(mem) AS mem, MAX(swap) AS swap "
                 "FROM samples WHERE t >= ? GROUP BY t / ? ORDER BY 1", (step, step, int(since), step))


# ---------------------------------------------------------------- alerts

def open_alert(key, level, title, text, now=None):
    """True when this is a new alert; an open one with the same key only gets the new text."""
    with _db() as conn:
        if conn.execute("UPDATE alerts SET text = ? WHERE key = ? AND ended IS NULL", (text, key)).rowcount:
            return False
        return conn.execute("INSERT OR IGNORE INTO alerts (key, level, title, text, created) VALUES (?, ?, ?, ?, ?)",
                            (key, level, title, text, now or time.time())).rowcount == 1


def add_event(key, level, title, text, now=None):
    """Something that happened and is over: only for the list."""
    now = now or time.time()
    with _db() as conn:
        conn.execute("INSERT INTO alerts (key, level, title, text, created, ended) VALUES (?, ?, ?, ?, ?, ?)",
                     (key, level, title, text, now, now))
        conn.execute("DELETE FROM alerts WHERE ended IS NOT NULL AND id <= (SELECT MAX(id) FROM alerts) - ?",
                     (KEEP_ALERTS,))


def end_alert(key, now=None):
    if not any(a["key"] == key for a in open_alerts(dismissed=True)):
        return  # the usual case, many times an hour: nothing to write
    with _db() as conn:
        conn.execute("UPDATE alerts SET ended = ? WHERE key = ? AND ended IS NULL", (now or time.time(), key))


def dismiss(alert_id):
    with _db() as conn:
        return conn.execute("UPDATE alerts SET dismissed = 1 WHERE id = ?", (int(alert_id),)).rowcount == 1


def open_alerts(dismissed=False):
    return _read("SELECT * FROM alerts WHERE ended IS NULL%s ORDER BY id DESC" % ("" if dismissed else " AND dismissed = 0"))


def alerts_between(since, until):
    """What was wrong on this machine in that time, oldest first."""
    return _read("SELECT title, created FROM alerts WHERE created <= ? AND COALESCE(ended, ?) >= ? ORDER BY id LIMIT 20",
                 (until, until, since))


def alerts(limit=30):
    return _read("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
