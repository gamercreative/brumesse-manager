"""Run a program for a chat turn in its own process group, so that stopping it stops everything it
started. Used for Qwen Code, for a repo's check command and for slow Git commands."""
import collections
import os
import queue
import signal
import subprocess
import threading
import time

from .util import run

STOP_GRACE = 8.0  # seconds between asking a group to end and ending it: a stop is over within 10
TAIL_LINES = 200
# Never in the environment of an agent or of code that an agent wrote.
SECRET_ENV = ("API_SERVER_KEY", "GH_TOKEN", "GITHUB_TOKEN")
# Set by a Git command that started Brumesse; they would point ours at another repository.
GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
           "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX")


def clean_env(drop=SECRET_ENV, **extra):
    env = {k: v for k, v in os.environ.items() if k not in drop and k not in GIT_ENV}
    env.update(extra)
    return env


class Outcome(object):
    def __init__(self, code, tail, stopped=False, timed_out=False):
        self.code, self.tail = code, tail  # tail: the last lines of its output (stdout and stderr)
        self.stopped, self.timed_out = stopped, timed_out

    @property
    def ok(self):
        return self.code == 0 and not self.stopped and not self.timed_out


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError):  # macOS says "not permitted" about a dead group
        return False


def _signal_group(pgid, sig):
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def end_group(pgid, grace=STOP_GRACE, reap=None):
    """Ask every process of the group to end, and end what is left after `grace` seconds."""
    _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if reap:
            reap()
        if not _group_alive(pgid):
            return
        time.sleep(0.05)
    _signal_group(pgid, signal.SIGKILL)


def run_group(argv, cwd=None, env=None, text="", on_line=None, on_start=None, stopped=None, timeout=None,
              grace=STOP_GRACE):
    """Run argv until it ends, `stopped()` says so, or `timeout` seconds pass. `text` goes to its
    stdin. Each line of stdout goes to on_line, in this thread. Whatever it left running in its
    group ends with it. Raises OSError when the program can't be started."""
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=True)
    lines, tail = queue.Queue(), collections.deque(maxlen=TAIL_LINES)

    def read(stream, to_caller):
        with stream:
            for raw in iter(stream.readline, b""):
                lines.put((to_caller, raw.decode("utf-8", "replace").rstrip("\r\n")))

    def write():
        try:
            with p.stdin:
                p.stdin.write(text.encode("utf-8", "replace"))
        except OSError:
            pass  # it ended without reading everything

    readers = [threading.Thread(target=read, args=a, daemon=True) for a in ((p.stdout, True), (p.stderr, False))]
    for t in readers + [threading.Thread(target=write, daemon=True)]:
        t.start()

    def take(wait):
        """Handle the next line. False when none came within `wait` seconds."""
        try:
            to_caller, line = lines.get(timeout=wait) if wait else lines.get_nowait()
        except queue.Empty:
            return False
        tail.append(line)
        if to_caller and on_line:
            on_line(line)
        return True

    was_stopped = timed_out = False
    deadline = time.monotonic() + timeout if timeout else None
    try:
        if on_start:
            on_start(p.pid)
        while p.poll() is None:
            take(0.1)
            if stopped and stopped():
                was_stopped = True
                break
            if deadline and time.monotonic() >= deadline:
                timed_out = True
                break
    finally:
        # Also after a normal end: a server that the agent started must not stay behind.
        end_group(p.pid, grace, reap=p.poll)
        p.wait()
    for t in readers:
        t.join(1.0)  # a process that left the group may still hold the pipe: don't wait for it
    while take(0):
        pass
    return Outcome(p.returncode, list(tail), was_stopped, timed_out)


def _started(pid):
    code, out = run(["ps", "-o", "lstart=", "-p", str(pid)], timeout=5, env=clean_env(LC_ALL="C"))
    return " ".join(out.split()) if code == 0 else ""


def tag(pid):
    """What to remember about a running group, to find it again after a restart."""
    return "pid:%d:%s" % (pid, _started(pid))


def end_tagged(value, grace=3.0):
    """End the group remembered as `value`, but only if that is still the same process: the
    number may belong to another program by now."""
    kind, _, rest = str(value or "").partition(":")
    pid, _, started = rest.partition(":")
    if kind != "pid" or not pid.isdigit() or int(pid) <= 1 or not started or _started(int(pid)) != started:
        return False
    end_group(int(pid), grace)
    return True
