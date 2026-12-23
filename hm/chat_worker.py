"""Single-worker FIFO chat queue with an exclusive flock on chat.lock."""
import fcntl
import os
import sys
import threading
import time

from . import chat_agents, chat_git, chat_store, paths
from .config import settings

STOP_CHECK_EVERY = 0.5  # seconds between two looks in the database


class TurnContext(object):
    """Passed to Agent.run(ctx)."""

    def __init__(self, s, chat, turn, db_path=None):
        self.settings = s
        self.chat = chat
        self.turn = turn
        self._db_path = db_path
        self._stopped, self._next_check = False, 0.0

    def emit(self, kind, text):
        return chat_store.add_event(self.chat["id"], self.turn["id"], kind, text, db_path=self._db_path)

    def set_session(self, session_id):
        chat_store.set_chat_session(self.chat["id"], session_id, db_path=self._db_path)
        self.chat["session_id"] = session_id

    def set_run(self, run_id):
        chat_store.set_turn_run(self.turn["id"], run_id, db_path=self._db_path)
        self.turn["run_id"] = run_id

    def set_git(self, branch, worktree, base_sha):
        chat_store.set_chat_git(self.chat["id"], branch, worktree, base_sha, db_path=self._db_path)
        self.chat.update(branch=branch, worktree=worktree, base_sha=base_sha)

    def set_commit(self, commit_sha):
        chat_store.set_turn_commit(self.turn["id"], commit_sha, db_path=self._db_path)
        self.turn["commit_sha"] = commit_sha

    def set_check(self, check_status):
        chat_store.set_turn_check(self.turn["id"], check_status, db_path=self._db_path)
        self.turn["check_status"] = check_status

    def set_approval(self, approval, answered=None):
        """See chat_store.set_turn_approval. Returns whether the turn waits for nothing now."""
        clear = chat_store.set_turn_approval(self.turn["id"], approval, db_path=self._db_path, answered=answered)
        if approval is not None or clear:
            self.turn["approval"] = approval
        return clear

    def stopped(self):
        """Was Stop pressed? Agents ask this in tight loops, so the database is asked at most
        twice a second, and a yes is remembered."""
        if not self._stopped and time.monotonic() >= self._next_check:
            self._next_check = time.monotonic() + STOP_CHECK_EVERY
            self._stopped = chat_store.is_turn_stopped(self.turn["id"], db_path=self._db_path)
        return self._stopped


class Worker(object):
    """Runs queued turns one at a time while it holds chat.lock.

    Only the thread lets go of the lock, when it ends: a second worker can never start beside a
    turn that is still running."""

    def __init__(self, db_path=None, lock_path=None, settings_fn=settings, agents_map=None, poll_interval=1.0):
        self.db_path = db_path
        self.lock_path = lock_path
        self.settings_fn = settings_fn
        self.agents_map = agents_map
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._state = threading.Lock()  # guards _thread, _lock_fd and the decision to end
        self._lock_fd = None
        self._thread = None
        self._said_locked = False
        self._said_undenied = None

    def start(self):
        """Run the queue. True if this worker does: one that was asked to stop but is still busy
        simply carries on. False while another worker or process holds chat.lock."""
        with self._state:
            if self._thread is not None:
                self._stop.clear()
                return True
            fd = self._take_lock()
            if fd is None:
                return False
            self._lock_fd = fd
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, name="brumesse-chat-worker", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout=5.0):
        """Take no new turn. One that is running finishes first. Waits up to `timeout` seconds;
        True if the thread has ended."""
        with self._state:
            thread = self._thread
            if thread is None:
                return True
            self._stop.set()
            self._wake.set()
        thread.join(timeout)
        return not thread.is_alive()

    def _take_lock(self):
        path = self.lock_path or os.path.join(os.path.dirname(self.db_path or paths.CHAT_DB), "chat.lock")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            if not self._said_locked:  # the server tries again every few seconds
                print("Brumesse: chat.lock is held by another process; chat worker not started.",
                      file=sys.stderr, flush=True)
            self._said_locked = True
            return None
        self._said_locked = False
        return fd

    def _let_go(self):
        """The calling thread is done with the queue. Call with _state held."""
        if self._thread is threading.current_thread():
            self._thread = None
            os.close(self._lock_fd)  # closing the file lets go of the flock
            self._lock_fd = None

    def _ending(self):
        """Asked to stop? Decide and let go in one step, so that a start() either cancels the stop
        or finds the lock free, and never counts on a thread that is about to end."""
        with self._state:
            if self._stop.is_set():
                self._let_go()
                return True
            return False

    def _recover(self):
        """Close the turns that a crash or restart left open, and let each agent clean up what may
        still run outside Brumesse (Hermes keeps a run going on its gateway)."""
        for turn in chat_store.recover_interrupted(db_path=self.db_path):
            try:
                chat = chat_store.get_chat(turn["chat_id"], db_path=self.db_path)
                agent = self._get_agent(chat["agent"])
                if agent is not None:
                    agent.recover(turn)
            except Exception as e:
                print("Brumesse: couldn't clean up after turn %s: %s" % (turn["id"], e), file=sys.stderr, flush=True)
        for chat_id, why in chat_git.clean_up(self.settings_fn(), db_path=self.db_path):
            print("Brumesse: couldn't remove everything of chat %s: %s" % (chat_id, why), file=sys.stderr, flush=True)

    def deny_unanswered(self, now=None):
        """Deny every request that nobody answered in time, like the Deny button. The turn's own
        thread is busy waiting for that answer, so another one calls this."""
        if self._thread is None:  # another process runs the queue, and does this too
            return
        for turn in chat_store.expired_approvals(now, db_path=self.db_path):
            request = turn["approval"].get("request_id")
            try:
                chat = chat_store.get_chat(turn["chat_id"], db_path=self.db_path)
                self._get_agent(chat["agent"]).approve(turn, request, "deny")
            except Exception as e:  # still waiting, so nothing runs; the next look tries again
                if self._said_undenied != (turn["id"], request):
                    print("Brumesse: couldn't deny the unanswered request of turn %s yet: %s" % (turn["id"], e),
                          file=sys.stderr, flush=True)
                self._said_undenied = (turn["id"], request)
                continue
            chat_store.add_event(turn["chat_id"], turn["id"], "warning", "Denied automatically: nobody answered within "
                                 "%d minutes." % (chat_store.APPROVAL_WAIT // 60), db_path=self.db_path)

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
        if res_status == "stopped" or chat_store.is_turn_stopped(turn["id"], db_path=self.db_path):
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
        recovered = False
        try:
            while not self._ending():
                try:
                    if not recovered:
                        self._recover()
                        recovered = True
                    claimed = chat_store.claim_next_turn(db_path=self.db_path)
                except Exception as e:
                    print("Brumesse: chat queue poll error: %s" % e, file=sys.stderr, flush=True)
                    claimed = None
                if claimed is None:
                    self._wake.wait(self.poll_interval)
                    self._wake.clear()
                    continue
                self._run_one(*claimed)
        finally:
            with self._state:
                self._let_go()  # after an unexpected error, so that the next start() can take over


_WORKER_LOCK = threading.Lock()
_WORKER = None


def start_worker():
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is None:
            _WORKER = Worker()
    return _WORKER.start()


def stop_worker(timeout=5.0):
    return _WORKER.stop(timeout) if _WORKER is not None else True


def wake_worker():
    if _WORKER is not None:
        _WORKER.wake()


def deny_unanswered():
    if _WORKER is not None:
        _WORKER.deny_unanswered()
