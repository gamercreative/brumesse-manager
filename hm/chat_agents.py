"""Chat agent interface and built-in agent descriptors (Hermes, Qwen Code, and test-only Echo)."""
import os
import shutil
import threading

from . import hermes

MODES = ("ask", "edit", "full")
MODE_LABELS = {"ask": "Ask", "edit": "Edit", "full": "Full"}


class Result(object):
    def __init__(self, ok, answer="", error=""):
        self.ok = bool(ok)
        self.answer = answer
        self.error = error


class Agent(object):
    name = ""
    label = ""
    needs_repo = False
    hidden = False

    def available(self, s):
        return True, ""

    def run(self, ctx):
        raise NotImplementedError

    def approve(self, turn, request_id, choice):
        raise RuntimeError("%s does not use interactive approvals." % (self.label or self.name))


class HermesAgent(Agent):
    name = "hermes"
    label = "Hermes"
    needs_repo = False

    def available(self, s):
        if not hermes.installed():
            return False, "Hermes is not installed on this machine."
        return True, ""

    def run(self, ctx):
        return Result(False, error="Hermes chat runner is not implemented yet.")


class QwenAgent(Agent):
    name = "qwen"
    label = "Qwen Code"
    needs_repo = True

    def available(self, s):
        if not shutil.which("qwen"):
            return False, "qwen CLI not found on PATH."
        if not (s.get("chat_repos") or {}):
            return False, "No chat repositories configured."
        return True, ""

    def run(self, ctx):
        return Result(False, error="Qwen Code chat runner is not implemented yet.")


class EchoAgent(Agent):
    """Test-only agent (never listed by /api/chat)."""

    name = "echo"
    label = "Echo"
    needs_repo = False
    hidden = True

    _lock = threading.Lock()
    _waiters = {}  # turn_id -> {"event": Event, "request_id": str, "choice": str or None}

    def available(self, s):
        return True, ""

    def approve(self, turn, request_id, choice):
        if choice not in ("once", "deny"):
            raise ValueError("choice must be 'once' or 'deny'")
        approval = turn.get("approval") or {}
        if approval.get("request_id") != request_id:
            raise ValueError("unknown approval request")
        with self._lock:
            entry = self._waiters.get(turn["id"])
            if entry is not None:
                entry["choice"] = choice
                entry["event"].set()

    def run(self, ctx):
        prompt = ctx.turn["prompt"]
        ctx.set_session(ctx.chat.get("session_id") or ("echo-" + ctx.chat["id"]))
        if prompt.startswith("sleep:"):
            try:
                delay = max(0.0, min(10.0, float(prompt.split(":", 1)[1].strip())))
            except ValueError:
                delay = 0.2
            steps = max(1, int(delay / 0.02))
            for _ in range(steps):
                if ctx.stopped():
                    return Result(False, error="stopped")
                threading.Event().wait(0.02)
        elif prompt.startswith("approve:"):
            req_id = "req-1"
            cmd = prompt.split(":", 1)[1].strip() or "echo test"
            ev = threading.Event()
            with self._lock:
                self._waiters[ctx.turn["id"]] = {"event": ev, "request_id": req_id, "choice": None}
            ctx.set_approval({"request_id": req_id, "command": cmd})
            try:
                while not ev.wait(0.02):
                    if ctx.stopped():
                        return Result(False, error="stopped")
                with self._lock:
                    choice = self._waiters[ctx.turn["id"]]["choice"]
            finally:
                with self._lock:
                    self._waiters.pop(ctx.turn["id"], None)
                ctx.set_approval(None)
            if choice == "deny":
                ctx.emit("status", "Approval denied")
                return Result(False, error="denied")
        ctx.emit("text", prompt)
        return Result(True, answer=prompt)


AGENTS = {
    "hermes": HermesAgent(),
    "qwen": QwenAgent(),
    "echo": EchoAgent(),
}


def echo_enabled():
    return os.environ.get("BRUMESSE_TEST_ECHO") == "1"


def get_agent(name):
    return AGENTS.get(name)


def list_agents(s):
    out = []
    for a in AGENTS.values():
        if a.hidden:
            continue
        ok, why = a.available(s)
        out.append({"name": a.name, "label": a.label, "needs_repo": a.needs_repo,
                    "available": bool(ok), "reason": why})
    return out


def list_modes(s):
    allow_full = bool(s.get("chat_allow_full"))
    return [{"id": m, "label": MODE_LABELS[m], "allowed": (m != "full" or allow_full)} for m in MODES]


def validate_new_chat(s, agent_name, repo_name, mode_name):
    """Validate agent, repo, and mode for creating a new chat; returns (agent, repo, mode)."""
    agent_name = str(agent_name or "").strip()
    agent = get_agent(agent_name)
    if agent is None or (agent.hidden and not echo_enabled()):
        raise ValueError("unknown agent")

    mode_name = str(mode_name or "edit").strip()
    if mode_name not in MODES:
        raise ValueError("unknown mode")
    if mode_name == "full" and not s.get("chat_allow_full"):
        raise ValueError("Full mode is disabled on this machine.")

    repo_name = str(repo_name or "").strip() or None
    repos = s.get("chat_repos") or {}
    if agent.needs_repo:
        if not repo_name or repo_name not in repos:
            raise ValueError("unknown repo")
    elif repo_name is not None:
        raise ValueError("%s does not use a repository." % agent.label)

    return agent_name, repo_name, mode_name
