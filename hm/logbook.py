"""The logbook: reads what the services write to their logs and keeps it sorted.

Every minute the new lines of each log become patterns ("request (<n> tokens) exceeds the available
context size (<n> tokens)"), with a count per hour. Warnings and errors are also kept as they were.
Plain code then opens a report when an error is new, keeps coming back, or comes far more often than
usual. It names the causes it knows (KNOWN); reports.py asks a local model about the others.

The way of finding patterns is Drain (He et al., 2017) in short: hide what always differs (numbers,
paths, addresses), then put lines together that have the same length and mostly the same words."""
import datetime
import math
import os
import re
import shutil
import sys
import threading
import time

from . import logbook_store as store
from . import paths
from .config import settings

LOOK_EVERY = 60
CHUNK = 4 << 20        # read at most this much of a log per look; a backlog goes on 5 seconds later
FIRST_LOOK = 1 << 20   # the first look at a log only learns what is normal, from its last megabyte
MAX_LOG = 100 << 20    # llama-server.log is moved to llama-server.log.1 when it gets bigger
MAX_LINE, MAX_WORDS, MAX_EVENT = 2000, 60, 2000
MAX_PATTERNS = 500     # per log and level; lines past that share one pattern
SAME = 0.6             # share of equal words that makes two lines the same pattern
HOUR, DAY = store.HOUR, store.DAY

REPEATS = 3            # an error this often in 24 hours is a repeat
BURST_MIN, BURST_CHANCE = 5, 0.001
BURST_HISTORY = 24     # hours with log lines before "more than usual" means anything
REPORTS_A_DAY = 40


def files():
    """{name: path} of the logs that are files. The systemd journal isn't read here."""
    return {n: p for n, p in paths.LOGS.items() if p and os.path.isabs(p)}


def sources(remote=False):
    """Which logs a view may show: a linked machine gets the same ones as on the Logs page."""
    return [n for n in files() if not remote or n in paths.REMOTE_LOGS]


# ---------------------------------------------------------------- what must not be kept

_SECRETS = (
    (re.compile(r"(\w+://)[^/\s@\"']+@"), r"\1…@"),
    (re.compile(r"(https?://[^\s?\"'<>]+)\?[^\s\"'<>)]+"), r"\1?…"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), r"\1 …"),
    (re.compile(r"(?i)(--api-key[ =])\S+"), r"\1…"),
    (re.compile(r"(?i)((?:key|secret|password|passwd|cookie)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;&…]{4,}"), r"\1…"),
    (re.compile(r"(?i)(token[\"']?\s*[:=]\s*[\"']?)(?!\d+\b)[^\s\"',;&…]{8,}"), r"\1…"),
    (re.compile(r"\b(?:sk|pk|ghp|gho|ghs|hf|xox[abp])[-_][\w-]{10,}"), "…"),
    (re.compile(r"\b(?:bot)?\d{8,10}:[\w-]{30,}"), "…"),  # Telegram
    (re.compile(r"\b(?=\w*\d)(?=\w*[A-Za-z])\w{40,}\b"), "…"),
)


def hide(text):
    """The line without passwords, keys and the name of the home folder."""
    for rx, new in _SECRETS:
        text = rx.sub(new, text)
    return text.replace(paths.HOME, "~") if len(paths.HOME) > 1 else text


# ---------------------------------------------------------------- one line

_CLOCK = re.compile(r"^(\d+)\.(\d\d)\.(\d{3})\.\d{3} ([A-Z]) (.*)$")  # llama-server: minutes.seconds since it started
_MARK = re.compile(r"^=== (started|watchdog) (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d):? ?(.*)$")  # written by llama.py and watchdog.py
_PYTHON = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3} (.*)$")
_GO = re.compile(r"^time=\"?(\d{4}-\d\d-\d\d)T(\d\d:\d\d:\d\d)[.\d]*(Z|[+-]\d\d:\d\d)?\"? (.*)$")
_GIN = re.compile(r"^\[GIN\] (\d{4}/\d\d/\d\d) - (\d\d:\d\d:\d\d) (\| +(\d{3}) \|.*)$")
_WORD = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARNING|WARN|INFO|DEBUG)\b")
_BAD = re.compile(r"(?i)\b(error|fatal|panic|exception|traceback|failed|assert(ion)?)\b|GGML_ASSERT|\w+Error:")
_POOR = re.compile(r"(?i)\bwarn(ing)?\b")
_LEVELS = {"CRITICAL": "E", "FATAL": "E", "ERROR": "E", "WARNING": "W", "WARN": "W", "INFO": "I", "DEBUG": "I"}


def _local(text, form="%Y-%m-%d %H:%M:%S"):
    try:
        return time.mktime(time.strptime(text, form))
    except (ValueError, OverflowError):
        return None


def _level(text):
    said = _WORD.search(text[:80])
    if said:
        return _LEVELS[said.group(1)]
    return "E" if _BAD.search(text) else "W" if _POOR.search(text) else "I"


class Line(object):
    """style: how its time was written: clock, mark, python, go, gin or none."""
    __slots__ = ("style", "t", "clock", "level", "text")

    def __init__(self, raw):
        self.style, self.t, self.clock, self.level, self.text = "none", None, None, None, raw
        m = _CLOCK.match(raw)
        if m:
            self.style, self.clock, self.text = "clock", int(m[1]) * 60 + int(m[2]) + int(m[3]) / 1000.0, m[5]
            self.level = m[4] if m[4] in "EW" else "I"
            return
        m = _MARK.match(raw)
        if m:
            self.style, self.t, self.text = "mark", _local(m[2]), "=== %s %s" % (m[1], m[3])
            self.level = "I" if m[1] == "started" else "W"
            return
        if raw.startswith("=== "):
            self.level = "I"  # the command llama-server was started with
            return
        m = _PYTHON.match(raw)
        if m:
            self.style, self.t, self.text = "python", _local(m[1]), m[2]
        m = m or _GO.match(raw)
        if m and self.style == "none":
            self.style, self.text = "go", m[4]
            self.t = _local(m[1] + " " + m[2])
            if m[3]:
                iso = "%sT%s%s" % (m[1], m[2], "+00:00" if m[3] == "Z" else m[3])
                try:
                    self.t = datetime.datetime.fromisoformat(iso).timestamp()
                except ValueError:
                    pass
        if not m:
            m = _GIN.match(raw)
            if m:
                self.style, self.t, self.text = "gin", _local(m[1] + " " + m[2], "%Y/%m/%d %H:%M:%S"), "[GIN] " + m[3]
                self.level = "E" if m[4] >= "500" else "W" if m[4] >= "400" else "I"
                return
        self.level = _level(self.text)


def is_work(source, line):
    """Does this line come from a request to a model? Then the engine was busy at that moment."""
    return (source == "llama" and line.text.startswith("slot ")) or (line.style == "gin" and "POST" in line.text)


# ---------------------------------------------------------------- patterns

_MASKS = (
    (re.compile(r"https?://[^\s\"']+"), "<url>"),
    (re.compile(r"(?:~|/)[\w.@+-]*(?:/[\w.@+-]+)+/?"), "<path>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b(?:0x[0-9a-fA-F]+|(?=[a-f]*\d)[0-9a-f]{8,}(?:-[0-9a-f]{4,}){0,4})\b"), "<id>"),
    (re.compile(r"(?<![A-Za-z_])-?\d+(?:\.\d+)?"), "<n>"),
)


def words(text):
    for rx, new in _MASKS:
        text = rx.sub(new, text)
    w = text.split()
    return w if len(w) <= MAX_WORDS else w[:MAX_WORDS] + ["…"]


class Miner(object):
    """The patterns of one log, by level, number of words and first two words."""

    def __init__(self, known=()):
        self.buckets, self.sizes = {}, {}
        for p in known:
            p = dict(p, words=p["template"].split(" "))
            self._bucket(p["level"], p["words"]).append(p)
            self.sizes[p["level"]] = self.sizes.get(p["level"], 0) + 1

    def _bucket(self, level, w):
        key = (level, len(w)) + tuple("*" if "<" in x else x for x in w[:2])
        return self.buckets.setdefault(key, [])

    def find(self, level, text):
        """(pattern, is it new?)"""
        w = words(text)
        bucket, best, most = self._bucket(level, w), None, 0
        for p in bucket:
            same = sum(a == b for a, b in zip(p["words"], w)) / float(len(w) or 1)
            if same > most or best is None:
                best, most = p, same
        if best is None or most < SAME:
            if self.sizes.get(level, 0) >= MAX_PATTERNS:
                w = ["(other", "lines)"]
                bucket = self._bucket(level, w)
                best = bucket[0] if bucket else None
            else:
                best = None
            if best is None:
                p = {"level": level, "words": w, "template": " ".join(w), "example": text[:500]}
                bucket.append(p)
                self.sizes[level] = self.sizes.get(level, 0) + 1
                return p, True
            return best, False
        if most < 1:
            best["words"] = [a if a == b else "<*>" for a, b in zip(best["words"], w)]
            best["template"] = " ".join(best["words"])
        return best, False


# ---------------------------------------------------------------- reading a log

def _new_lines(path, state):
    """(lines, state, mtime, at the end?) of what was added since the last look."""
    st = os.stat(path)
    state = dict(state)
    if not state:
        state = {"offset": max(0, st.st_size - FIRST_LOOK), "learned": False, "skip": st.st_size > FIRST_LOOK}
    elif state["ino"] != st.st_ino or st.st_size < state["offset"]:
        state.update(offset=0, base=None, clock=None)  # a new file: rotated, or emptied
    state["ino"] = st.st_ino
    with open(path, "rb") as f:
        f.seek(state["offset"])
        data = f.read(min(CHUNK, max(0, st.st_size - state["offset"])))
    at_end = state["offset"] + len(data) >= st.st_size
    end = data.rfind(b"\n") + 1
    if not end and len(data) == CHUNK:
        end = CHUNK  # one endless line
    state["offset"] += end
    lines = data[:end].decode("utf-8", "replace").splitlines()
    if state.pop("skip", False):
        lines = lines[1:]  # started in the middle of one
    return lines, state, st.st_mtime, at_end


def _times(lines, state, mtime, at_end, now):
    """Give every line its time. llama-server only writes the time since it started, so its start comes
    from the line Brumesse wrote before it. That clock stands still while a Mac sleeps, so the newest
    line is compared with the time the file was last written."""
    base, clock, run = state.get("base"), state.get("clock"), []

    def settle(start):
        for x in run:
            x.t = start + x.clock
        del run[:]

    for x in lines:
        if x.style == "clock":
            if clock is not None and x.clock < clock - 5:  # restarted without a line from Brumesse
                if run:
                    settle(base if base is not None else mtime - clock)
                base = None
            clock = x.clock
            run.append(x)
        elif x.style == "mark" and x.t is not None:
            if run:
                settle(base if base is not None else x.t - clock)
            if x.text.startswith("=== started"):
                base, clock = x.t, None
    if run:
        last = next((x for x in reversed(lines) if x.style != "none"), None)
        if base is None or (at_end and last is run[-1] and abs(mtime - base - clock) > 90):
            base = mtime - clock
        settle(base)
    # A line without a time of its own gets that of the line before it, or of the file.
    timed = [x.t for x in lines if x.t is not None]
    t = timed[0] if timed else mtime
    for x in lines:
        t = x.t = min(t if x.t is None else x.t, now)
    state.update(base=base, clock=clock)


_MINERS = {}  # source -> Miner
_LOCK = threading.Lock()


def collect(source, path, now=None):
    """Read what is new in one log. Returns (the warnings and errors seen: [(pattern, is it new?)], at the end?)."""
    now = now or time.time()
    raw, state, mtime, at_end = _new_lines(path, store.source_state(source))
    lines = [Line(hide(r[:MAX_LINE])) for r in raw if r.strip()]
    _times(lines, state, mtime, at_end, now)
    miner = _MINERS.pop(source, None) or Miner(store.source_patterns(source))
    seen, index, counts, events, new = [], {}, {}, [], set()
    prev = None  # the last line that can have more lines under it: (style, is it in events?)
    for x in lines:
        more = x.text[:1] in " \t" or (prev and prev[0] == "python")
        if x.style == "none" and prev and more:  # a traceback, or the rest of a message
            if prev[1] and len(events[-1][2]) < MAX_EVENT:
                events[-1] = events[-1][:2] + ((events[-1][2] + "\n" + x.text)[:MAX_EVENT],)
            continue
        if is_work(source, x):
            state["busy"] = x.t
        p, is_new = miner.find(x.level, x.text)
        i = index.get(id(p))
        if i is None:
            i = index[id(p)] = len(seen)
            seen.append(p)
            p.update(seen=0, last=x.t)
            if is_new:
                p.update(first=x.t, baseline=not state["learned"])
                new.add(i)
        p["seen"] += 1
        p["last"] = max(p["last"], x.t)
        key = (i, int(x.t // HOUR))
        counts[key] = counts.get(key, 0) + 1
        if x.level != "I":
            events.append((i, x.t, x.text))
        prev = (x.style, x.level != "I")
    checked = state["learned"]
    state["learned"] = checked or at_end
    if lines or state != store.source_state(source):
        store.save(source, state, seen, counts, events)
    _MINERS[source] = miner  # only now: after a failed save the next look starts from what was saved
    return [(p, i in new) for i, p in enumerate(seen) if p["level"] != "I"] if checked else [], at_end


def last_work(source):
    """When this engine's log last showed a request, or None."""
    return store.source_state(source).get("busy")


def trim(path):
    """Keep llama-server.log from growing forever. The server holds the file open and appends to it, so
    its text is copied away and the file emptied, instead of renaming it."""
    try:
        if os.path.getsize(path) <= MAX_LOG:
            return False
        shutil.copyfile(path, path + ".1")
        os.truncate(path, 0)
        return True
    except OSError as e:
        print("Brumesse: can't trim %s: %s" % (path, e), file=sys.stderr, flush=True)
        return False


# ---------------------------------------------------------------- causes that need no model

# (what the line says, category, cause, suggestion from reports.SUGGESTIONS)
KNOWN = [(re.compile(rx, re.I), category, cause, suggestion) for rx, category, cause, suggestion in (
    (r"making room for prompt cache entry", "harmless", "The server drops the oldest saved prompt to make room for a new one.", "nothing"),
    (r"stop: cancel task", "harmless", "The app that asked closed the connection, so the server stopped that answer.", "nothing"),
    (r"no API key is set and CORS allows", "harmless", "The server reminds you that it runs without an API key.", "nothing"),
    (r"supports preserving reasoning", "harmless", "The server tells which reasoning option the model has.", "nothing"),
    (r"^=== watchdog", "harmless", "Brumesse's own watchdog wrote this. The Health page tells what it did.", "nothing"),
    (r"exceeds the available context size|exceed_context_size|context length exceeded", "request limits",
     "An agent sent more text than fits in the model's context.", "context"),
    (r"reasoning_effort .*not supported", "agent settings",
     "An app asks for a reasoning effort that this model doesn't have.", "settings"),
    (r"out of memory|failed to allocate|insufficient memory|kIOGPUCommandBufferCallbackErrorOutOfMemory", "memory and heat",
     "There wasn't enough free memory for the model.", "memory"),
    (r"address already in use|couldn't bind|bind: .*in use", "engine",
     "Another program already uses this port.", "restart"),
    (r"connection refused|ECONNREFUSED|cannot connect to host|failed to connect", "network and links",
     "The server it wanted to reach wasn't running or couldn't be reached.", "network"),
    (r"\b401\b.*unauthorized|invalid api key|incorrect api key", "agent settings",
     "The API key was missing or wrong.", "settings"),
)]


def named(text):
    return next((k[1:] for k in KNOWN if k[0].search(text)), None)


# ---------------------------------------------------------------- what deserves a report

def chance(k, mean):
    """How likely k or more are in an hour that has `mean` on average (Poisson)."""
    if mean <= 0:
        return 0.0 if k else 1.0
    term = below = math.exp(-mean)
    for i in range(1, k):
        term *= mean / i
        below += term
    return max(0.0, 1 - below) if k else 1.0


def reason(p, is_new, now):
    """(kind, why) when this pattern deserves a report now, else None."""
    if is_new:
        return "new", "First seen %s." % time.strftime("%b %d, %H:%M", time.localtime(p["first"]))
    today = store.count_since(p["id"], now - DAY)
    this_hour = store.count_since(p["id"], now)
    if this_hour >= BURST_MIN:
        before, hours = store.hourly(p["id"], p["source"], now - 7 * DAY, now)
        usual = (before + 0.5) / (hours + 1.0)
        if hours >= BURST_HISTORY and chance(this_hour, usual) < BURST_CHANCE:
            return "burst", "%d times this hour. Usual is %.1f." % (this_hour, before / float(hours))
    if p["level"] == "E" and today >= REPEATS:
        return "repeat", "%d times in 24 hours." % today
    return None


def check(source, found, now=None):
    """Open a report for what plain code finds worth one. Returns their ids."""
    now, out = now or time.time(), []
    room = REPORTS_A_DAY - len(store.reports_since(now - DAY))
    for p, is_new in found:
        known = named(p["example"])
        if room <= 0 or (known and known[0] == "harmless"):
            continue
        p = store.pattern(p["id"])
        if p["cause"] is not None:
            continue  # you marked its report right: it is known, and the page shows it
        why = reason(p, is_new, now)
        last = store.last_report(p["id"])
        if last and last["made_by"] == "rules" and last["verdict"] == "wrong":
            known = None  # let the model try
        if not why or (last and (now - last["created"] < DAY or (not last["verdict"] and why[0] != "burst"))):
            continue
        report = store.add_report(why[0], source, why[1], p["id"], now)
        if known:
            store.explain(report, "rules", known[0], known[1], known[2], sure="high", now=now)
        out.append(report)
        room -= 1
    return out


# ---------------------------------------------------------------- the loop

_CLEANED = {"t": 0.0}


def tick(now=None):
    """Look at every log once. True when a log has more waiting. One that can't be read must not keep the
    others out: the first failure is raised at the end."""
    failed, more = None, False
    with _LOCK:
        for source, path in files().items():
            t = now or time.time()
            try:
                if not os.path.exists(path):
                    if not store.source_state(source):  # all of a log that starts later is new
                        store.save(source, {"offset": 0, "ino": None, "learned": True}, [], {}, [])
                    continue
                found, at_end = collect(source, path, t)
                check(source, found, t)
                more = more or not at_end
                if at_end and source == "llama":
                    trim(path)
            except Exception as e:
                failed = failed or RuntimeError("%s: %s" % (source, e))
        if (now or time.time()) - _CLEANED["t"] > DAY:
            store.forget_old(now)
            _CLEANED["t"] = now or time.time()
    if failed:
        raise failed
    return more


def start_background():
    def loop():
        said = None
        while True:
            wait = LOOK_EVERY
            try:
                if settings().get("logbook_enabled") and tick():
                    wait = 5
                said = None
            except Exception as e:  # keep going, and say it once
                if str(e) != said:
                    said = str(e)
                    print("Brumesse: the logbook couldn't read a log: %s" % e, file=sys.stderr, flush=True)
            time.sleep(wait)
    threading.Thread(target=loop, daemon=True).start()
