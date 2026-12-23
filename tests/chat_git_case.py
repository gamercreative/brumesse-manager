"""A throwaway repo with an origin, a chat database and a stand-in for `qwen`, all in one temporary folder."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_agents, chat_git, chat_store, chat_worker, paths

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "chat")

# Plays the steps in $PLAN_DIR/plan.json and writes down how it was called.
FAKE_QWEN = r'''#!%s
import json, os, signal, subprocess, sys, time
folder = %r
prompt = sys.stdin.read()
with open(os.path.join(folder, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd(), "env": dict(os.environ)}) + "\n")
with open(os.path.join(folder, "plan.json")) as f:
    plan = json.load(f)
for step in plan:
    kind, arg = step[0], step[1]
    if kind == "no_resume":
        if "--resume" in sys.argv:
            print("No saved session found with ID", file=sys.stderr)
            sys.exit(1)
    elif kind == "replay":
        with open(arg) as f:
            sys.stdout.write(f.read().replace("/tmp/repo", os.getcwd()))
    elif kind == "event":
        print(json.dumps(arg))
    elif kind == "write":
        os.makedirs(os.path.dirname(os.path.abspath(arg)), exist_ok=True)
        with open(arg, "w") as f:
            f.write(step[2])
    elif kind == "run":
        subprocess.run(arg, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif kind == "child":  # a program that ignores being asked to stop
        code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        child = subprocess.Popen([sys.executable, "-c", code])
        with open(os.path.join(folder, "child.pid"), "w") as f:
            f.write(str(child.pid))
    elif kind == "sleep":
        sys.stdout.flush()
        time.sleep(arg)
    elif kind == "exit":
        sys.exit(arg)
    sys.stdout.flush()
'''


def git(folder, *args):
    return subprocess.run(["git", "-C", folder] + list(args), check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8").stdout.strip()


def alive(pid):
    """Running, and not just waiting for its parent to notice that it ended."""
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE, encoding="utf-8").stdout.strip()
    return bool(out) and not out.startswith("Z")


class ChatGitCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.script("qwen", FAKE_QWEN % (sys.executable, self.tmp))

        self.origin, self.repo = os.path.join(self.tmp, "origin.git"), os.path.join(self.tmp, "repo")
        env = {"PATH": self.bin + os.pathsep + os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.path.join(self.tmp, "gitconfig")}
        with open(env["GIT_CONFIG_GLOBAL"], "w") as f:
            f.write("[user]\n\tname = Tester\n\temail = tester@example.com\n[init]\n\tdefaultBranch = main\n")
        for p in (mock.patch.dict(os.environ, env),
                  mock.patch.object(paths, "CHAT_DB", os.path.join(self.tmp, "state", "chat.db")),
                  mock.patch.object(paths, "CHAT_WORKTREES", os.path.join(self.tmp, "state", "chat-worktrees"))):
            p.start()
            self.addCleanup(p.stop)
        git(self.tmp, "init", "-q", "--bare", self.origin)
        git(self.tmp, "init", "-q", self.repo)
        self.write(os.path.join(self.repo, "a.txt"), "one\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "first")
        git(self.repo, "remote", "add", "origin", self.origin)
        git(self.repo, "push", "-q", "origin", "main")
        self.settings = {"chat_enabled": True, "chat_allow_full": False,
                         "chat_repos": {"demo": {"path": self.repo, "base": "main", "check": []}}}
        self.agent = chat_agents.QwenAgent(stop_grace=1.0)

    def script(self, name, text):
        path = os.path.join(self.bin, name)
        self.write(path, text)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def plan(self, *steps):
        self.write(os.path.join(self.tmp, "plan.json"), json.dumps(steps))

    def calls(self):
        try:
            with open(os.path.join(self.tmp, "calls.jsonl")) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def check(self, *command):
        self.settings["chat_repos"]["demo"]["check"] = list(command)

    def chat(self, mode="edit"):
        return chat_store.create_chat("qwen", "demo", mode)["id"]

    def worker(self):
        w = chat_worker.Worker(settings_fn=lambda: self.settings, agents_map={"qwen": self.agent}, poll_interval=0.05)
        self.addCleanup(w.stop, 15)
        return w

    def turn(self, cid, prompt="change it"):
        """Run one turn to its end, the way the queue does, and return it."""
        chat_store.add_turn(cid, prompt, chat_store.new_id())
        chat, turn = chat_store.claim_next_turn()
        self.worker()._run_one(chat, turn)
        return chat_store.get_turn(turn["id"])

    def events(self, cid, kind=None):
        return [e["text"] for e in chat_store.list_events(cid) if kind in (None, e["kind"])]

    def wait(self, what, timeout=15):
        deadline = time.time() + timeout
        while True:
            value = what()
            if value:
                return value
            self.assertLess(time.time(), deadline, "waited too long")
            time.sleep(0.05)

    def folder(self, cid):
        return chat_git.folder_of(cid)

    def on_branch(self, cid):
        """The subjects of the commits a chat made, oldest first."""
        out = git(self.repo, "log", "--reverse", "--format=%s", "origin/main..brumesse/" + cid)
        return out.splitlines()


def said(text):
    return ["event", {"type": "assistant", "session_id": "s-1", "message": {"content": [{"type": "text", "text": text}]}}]


def result(text="ok", **more):
    return ["event", dict({"type": "result", "session_id": "s-1", "is_error": False, "result": text}, **more)]
