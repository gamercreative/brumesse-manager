"""Single-worker FIFO chat queue with an exclusive flock on chat.lock."""
import fcntl
import os
import sys
import threading

from . import chat_agents, chat_store, paths
from .config import settings


class TurnContext(object):
    """Passed to Agent.run(ctx)."""

    def __init__(self, s, chat, turn, db_path=None):
        self.settings = s
        self.chat = chat
        self.turn = turn
        self._db_path = db_path

    def emit(self, kind, text):
        return chat_store.add_event(self.chat["id"], self.turn["id"], kind, text, db_path=self._db_path)

    def set_session(self, session_id):
        chat_store.set_chat_session(self.chat["id"], session_id, db_path=self._db_path)
        self.chat["session_id"] = session_id

    def set_run(self, run_id):
        chat_store.set_turn_run(self.turn["id"], run_id, db_path=self._db_path)
        self.turn["run_id"] = run_id

    def set_approval(self, approval):
        chat_store.set_turn_approval(self.turn["id"], approval, db_path=self._db_path)
        self.turn["approval"] = approval

    def stopped(self):
        return chat_store.is_turn_stopped(self.turn["id"], db_path=self._db_path)


class Worker(object):
    def __init__(self, db_path=None, lock_path=None, settings_fn=settings, agents_map=None, poll_interval=1.0):
        self.db_path = db_path
        self.lock_path = lock_path or os.path.join(
            os.path.dirname(db_path) if db_path else paths.STATE_DIR, "chat.lock"
        )
        self.settings_fn = settings_fn
        self.agents_map = agents_map
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock_fd = None
        self._thread = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return True
        folder = os.path.dirname(self.lock_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        os.chmod(self.lock_path, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            print("Brumesse: chat.lock is held by another process; chat worker not started.",
                  file=sys.stderr, flush=True)
            return False
        self._lock_fd = fd
        chat_store.recover_interrupted(db_path=self.db_path)
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._loop, name="brumesse-chat-worker", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout=5.0):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = None

    def wake(self):
        self._wake.set()

    def _get_agent(self, name):
        if self.agents_map is not None:
            return self.agents_map.get(name)
        return chat_agents.get_agent(name)

    def _run_one(self, chat, turn):
        agent = self._get_agent(chat["agent"])
        if agent is None:
            chat_store.finish_turn(turn["id"], "failed", error="unknown agent: %s" % chat["agent"],
                                   db_path=self.db_path)
            return
        ctx = TurnContext(self.settings_fn(), chat, turn, db_path=self.db_path)
        try:
            res = agent.run(ctx)
        except Exception as e:
            chat_store.finish_turn(turn["id"], "failed", error=str(e) or type(e).__name__, db_path=self.db_path)
            return
        res_status = getattr(res, "status", None) if res else None
        if ctx.stopped() or res_status == "stopped":
            chat_store.finish_turn(turn["id"], "stopped",
                                   answer=res.answer if res and res.answer else None,
                                   db_path=self.db_path)
            return
        if res_status == "interrupted":
            chat_store.finish_turn(turn["id"], "interrupted",
                                   answer=res.answer if res and res.answer else None,
                                   error=res.error if res and res.error else None,
                                   db_path=self.db_path)
            return
        if res and res.ok:
            chat_store.finish_turn(turn["id"], "done", answer=res.answer or "", db_path=self.db_path)
        else:
            err = (res.error if res and res.error else "turn failed")
            ans = (res.answer if res and res.answer else None)
            chat_store.finish_turn(turn["id"], "failed", answer=ans, error=err, db_path=self.db_path)

    def _loop(self):
        while not self._stop.is_set():
            try:
                claimed = chat_store.claim_next_turn(db_path=self.db_path)
            except Exception as e:
                print("Brumesse: chat queue poll error: %s" % e, file=sys.stderr, flush=True)
                claimed = None
            if claimed is None:
                self._wake.wait(self.poll_interval)
                self._wake.clear()
                continue
            chat, turn = claimed
            self._run_one(chat, turn)


_WORKER_LOCK = threading.Lock()
_WORKER = None


def start_worker():
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is None:
            _WORKER = Worker()
        return _WORKER.start()


def stop_worker(timeout=5.0):
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is not None:
            _WORKER.stop(timeout=timeout)
            _WORKER = None


def wake_worker():
    with _WORKER_LOCK:
        if _WORKER is not None:
            _WORKER.wake()
