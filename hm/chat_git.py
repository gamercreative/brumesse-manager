"""Git for chats: every chat that needs a repo works in its own worktree on its own branch.

Brumesse never touches the user's own checkout and never merges. The files in a worktree are
written by an agent, and that includes the `.git` file in it. So every command here names the
repository itself (found through the user's settings) and never asks the worktree which one it is.
"""
import contextlib
import os
import re
import shutil
import stat
import subprocess
import threading

from . import chat_store, paths
from .chat_proc import clean_env, run_group

BRANCH_PREFIX = "brumesse/"
DIFF_MAX = 400000
FETCH_TIMEOUT = 60
SLOW_TIMEOUT = 300
SETTINGS_FILES = (".qwen/settings.json", ".qwen/settings.local.json", ".qwen/hooks", ".qwen/extensions", ".mcp.json")
SETTINGS_TOPS = {f.split("/")[0] for f in SETTINGS_FILES}

_CHAT_ID = re.compile(r"[0-9a-f]{12}")
_SHA = re.compile(r"[0-9a-f]{40,64}")
_PR_URL = re.compile(r"https://[^\s\"'<>]+/pull/\d+")
# Nothing in a repo may run a program through us, and nothing may wait for a person.
_OPTIONS = ("core.hooksPath=/dev/null", "core.fsmonitor=false", "commit.gpgSign=false", "gc.auto=0",
            "maintenance.auto=false", "color.ui=false", "core.quotePath=false")


class GitError(RuntimeError):
    pass


class Stopped(Exception):
    """The turn was stopped while Git was still getting its folder ready."""


def _env():
    return clean_env(drop=("API_SERVER_KEY",), GIT_TERMINAL_PROMPT="0", GIT_SSH_COMMAND="ssh -o BatchMode=yes",
                     GIT_OPTIONAL_LOCKS="0", LC_ALL="C")


def _argv(where, args):
    out = ["git"]
    for o in _OPTIONS:
        out += ["-c", o]
    return out + list(where) + list(args)


def _starts_programs(path):
    """Is this one of SETTINGS_FILES, something in them, or a link in place of the .qwen folder?"""
    path = path.casefold().rstrip("/")  # a folder that is a repo of its own is listed as "name/"
    return path in SETTINGS_TOPS or any(path == f or path.startswith(f + "/") for f in SETTINGS_FILES)


def _git(where, *args, **kw):
    """Run Git and return its output. `where`: the options that say which repository."""
    text, timeout, ok_codes = kw.pop("text", None), kw.pop("timeout", 60), kw.pop("ok_codes", (0,))
    try:
        p = subprocess.run(_argv(where, args), input=text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=None if text is not None else subprocess.DEVNULL, timeout=timeout, env=_env(),
                           encoding="utf-8", errors="replace", **kw)
    except subprocess.TimeoutExpired:
        raise GitError("git %s took longer than %d seconds." % (args[0], timeout))
    except OSError as e:
        raise GitError("Couldn't run git: %s" % e)
    if p.returncode not in ok_codes:
        raise GitError("git %s failed: %s" % (args[0], (p.stderr or p.stdout).strip()[-600:] or p.returncode))
    return p.stdout.strip()


def _slow_git(where, args, stopped=None, timeout=SLOW_TIMEOUT):
    """The same for commands that may take long: Stop ends them."""
    out = run_group(_argv(where, args), env=_env(), stopped=stopped, timeout=timeout)
    if out.stopped:
        raise Stopped()
    if not out.ok:
        why = "it took longer than %d seconds" % timeout if out.timed_out else "\n".join(out.tail)[-600:]
        raise GitError("git %s failed: %s" % (args[0], why))


def branch_of(chat_id):
    if not _CHAT_ID.fullmatch(str(chat_id)):
        raise GitError("not a chat id")
    return BRANCH_PREFIX + chat_id


def folder_of(chat_id):
    branch_of(chat_id)
    return os.path.join(paths.CHAT_WORKTREES, chat_id)


def valid_branch(name):
    """Can this be the name of a base branch? One that starts with - could be read as an option."""
    if not isinstance(name, str) or not name or name.startswith("-"):
        return False
    try:
        _git((), "check-ref-format", "refs/heads/" + name, timeout=10)
        return True
    except (GitError, ValueError):  # ValueError: a zero byte
        return False


def repo_info(s, name):
    """{"path", "base", "check"} of a repo in the settings. Asked again for every turn: it may have
    been removed or changed since the chat began."""
    info = (s.get("chat_repos") or {}).get(name)
    if not isinstance(info, dict) or not info.get("path"):
        raise GitError("The repo %s isn't set up on this machine any more." % name)
    base = info.get("base") or "main"
    if not valid_branch(base):
        raise GitError("The repo %s has a base branch with an invalid name." % name)
    if not os.path.isdir(info["path"]):
        raise GitError("The folder of the repo %s is gone." % name)
    return {"path": os.path.abspath(info["path"]), "base": base, "check": list(info.get("check") or [])}


def scrubber(repo_path, chat_id):
    """A function that takes this machine's folders out of a text, before it is stored or shown."""
    pairs = []
    for path, name in ((folder_of(chat_id), "."), (repo_path, "<repo>"), (paths.HOME, "~")):
        for p in {path, os.path.realpath(path)} if path else ():
            if len(p) > 1:
                pairs.append((p, name))
    pairs.sort(key=lambda x: -len(x[0]))

    def scrub(text):
        text = str(text or "")
        for p, name in pairs:
            if name == ".":
                text = text.replace(p + "/", "")
            text = re.sub(re.escape(p) + r"(?![\w.-])", lambda m: name, text)
        return text
    return scrub


class Workspace(object):
    """The worktree and branch of one chat."""

    def __init__(self, repo, chat_id):
        self.repo, self.chat_id = repo, chat_id
        self.branch, self.folder = branch_of(chat_id), folder_of(chat_id)
        self.ref = "refs/heads/" + self.branch
        self.where = ("-C", repo["path"])
        common = _git(self.where, "rev-parse", "--git-common-dir")
        self.common = os.path.realpath(os.path.join(repo["path"], common))
        self.admin = os.path.join(self.common, "worktrees", chat_id)
        # The repository by name: whatever the agent wrote into <folder>/.git is never read.
        self.inside = ("--git-dir=" + self.admin, "--work-tree=" + self.folder)

    def _resolve(self, ref):
        """The commit a ref points to, or "" when there is no such ref."""
        out = _git(self.where, "rev-parse", "--verify", "--quiet", ref + "^{commit}", ok_codes=(0, 1))
        return out if _SHA.fullmatch(out) else ""

    def tip(self):
        return self._resolve(self.ref)

    def _registered(self):
        """Is the folder there and is it this repository's worktree?"""
        try:
            with open(os.path.join(self.admin, "gitdir")) as f:
                link = f.read().strip()
        except OSError:
            return False
        return os.path.realpath(os.path.dirname(link)) == os.path.realpath(self.folder)

    def ready(self):
        # Git writes the index last: without it the checkout never finished.
        return (os.path.isdir(self.folder) and not os.path.islink(self.folder) and self._registered()
                and os.path.exists(os.path.join(self.admin, "index")))

    def start_point(self, warn, stopped=None):
        """Bring the base branch up to date and return its newest commit."""
        base = self.repo["base"]
        remote_ref = "refs/remotes/origin/" + base
        try:
            _slow_git(self.where, ["fetch", "--no-tags", "--no-recurse-submodules", "origin",
                                   "+refs/heads/%s:%s" % (base, remote_ref)], stopped, FETCH_TIMEOUT)
            sha = self._resolve(remote_ref)
        except GitError as e:
            warn("Couldn't get the newest %s from origin, so this starts from the copy on this machine. %s" % (base, e))
            sha = self._resolve("refs/heads/" + base)
        if not sha:
            raise GitError("The repo has no branch called %s." % base)
        return sha

    def prepare(self, base_sha, stopped=None):
        """Make sure the folder is there, with the chat's branch checked out."""
        if self.ready():
            return
        os.makedirs(paths.CHAT_WORKTREES, mode=0o700, exist_ok=True)
        if os.path.lexists(self.folder) or os.path.isdir(self.admin):
            self._remove_folder()  # half made, or its folder was deleted by hand
        new = [] if self.tip() else ["--no-track", "-b", self.branch]
        _slow_git(self.where, ["worktree", "add"] + new + [self.folder, base_sha if new else self.branch], stopped)

    def _remove_folder(self):
        if os.path.islink(self.folder):
            os.unlink(self.folder)
        elif os.path.isdir(self.folder):
            _rmtree(self.folder)
        if self._registered():
            _git(self.where, "worktree", "remove", "--force", "--force", self.folder)

    def commit(self, start, message):
        """Everything the turn changed since the commit `start`, as one commit on the chat's branch.
        Returns its id, or None when nothing changed. The commit is put together by hand, so it
        doesn't matter whether an agent in Full mode committed, or switched to another branch."""
        lock = os.path.join(self.admin, "index.lock")
        if os.path.exists(lock):
            os.unlink(lock)  # a git of this turn was stopped halfway; none is running any more
        _git(self.inside, "add", "--all", cwd=self.folder, timeout=SLOW_TIMEOUT)
        tree = _git(self.inside, "write-tree")
        sha = None
        if tree != _git(self.where, "rev-parse", "--verify", start + "^{tree}"):
            who = []  # a machine where Git doesn't know its user yet
            for key, value in (("user.name", "Brumesse"), ("user.email", "brumesse@localhost")):
                if not _git(self.where, "config", key, ok_codes=(0, 1)):
                    who += ["-c", "%s=%s" % (key, value)]
            sha = _git(list(self.inside) + who, "commit-tree", tree, "-p", start, text=message)
        _git(self.where, "update-ref", self.ref, sha or start)
        _git(self.inside, "symbolic-ref", "HEAD", self.ref)
        return sha

    def restore(self):
        """Put the folder back to the last commit, so that what a check left behind (a cache, a
        report) doesn't end up in the next commit. Ignored files stay."""
        _git(self.inside, "symbolic-ref", "HEAD", self.ref)
        _git(self.inside, "reset", "--hard", "--quiet", cwd=self.folder, timeout=SLOW_TIMEOUT)
        _git(self.inside, "clean", "-f", "-d", "--quiet", cwd=self.folder, timeout=SLOW_TIMEOUT)

    def changed_settings(self, base_sha):
        """Files that tell Qwen Code which programs to start, when they differ from the base."""
        # On a Mac's disk .QWEN/Settings.json is the same file, so compare without upper and lower case.
        tops = SETTINGS_TOPS | {n for n in os.listdir(self.folder) if n.casefold() in SETTINGS_TOPS}
        where = ["--"] + [":(literal)" + n for n in sorted(tops)]
        changed = _git(self.inside, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base_sha, *where, cwd=self.folder)
        new = _git(self.inside, "ls-files", "--others", "-z", *where, cwd=self.folder)
        return sorted({f for f in changed.split("\0") + new.split("\0") if _starts_programs(f)})

    def discard(self):
        """Remove the folder and the local branch. A branch on GitHub stays."""
        self._remove_folder()
        if self.tip():
            _git(self.where, "branch", "-D", self.branch)  # refuses when it's checked out elsewhere


def _rmtree(folder):
    os.chmod(folder, stat.S_IRWXU)
    for base, dirs, _ in os.walk(folder):
        for d in dirs:  # some tools make their caches read-only
            full = os.path.join(base, d)
            if not os.path.islink(full):
                with contextlib.suppress(OSError):
                    os.chmod(full, stat.S_IRWXU)
    shutil.rmtree(folder)


def commit_message(prompt, chat_id):
    subject = " ".join(prompt.split())[:60].strip() or "Change by an agent"
    return "%s\n\nBrumesse-Chat: %s\n" % (subject, chat_id)


# ---------------------------------------------------------------- what the window asks for

def _read_limited(argv, limit, timeout=15):
    """The first `limit` characters of a command's output, and whether there was more."""
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_env())
    timer = threading.Timer(timeout, p.kill)
    timer.start()
    try:
        with p.stdout:
            raw = p.stdout.read(limit * 4 + 4)  # a character is at most 4 bytes
    finally:
        timer.cancel()
        p.kill()
        p.wait()
    text = raw.decode("utf-8", "replace")
    return text[:limit], len(text) > limit


def diff(s, chat, stat_only=False):
    """{"stat", "diff", "cut"}: what the chat changed since it began."""
    empty = {"stat": "", "diff": "", "cut": False}
    if not chat.get("base_sha") or not chat.get("branch"):
        return empty
    ws = Workspace(repo_info(s, chat["repo"]), chat["id"])
    tip = ws.tip()
    if not tip or tip == chat["base_sha"]:
        return empty
    span = ["--no-ext-diff", "--no-textconv", "%s..%s" % (chat["base_sha"], tip), "--"]
    out = dict(empty)
    out["stat"], _ = _read_limited(_argv(ws.where, ["diff", "--stat=100", "--stat-count=200"] + span), 40000)
    if not stat_only:
        out["diff"], out["cut"] = _read_limited(_argv(ws.where, ["diff"] + span), DIFF_MAX)
    return out


_BUSY = set()  # chats with a pull request on its way, or being discarded
_BUSY_LOCK = threading.Lock()


def is_busy(chat_id):
    with _BUSY_LOCK:
        return chat_id in _BUSY


def _claim(chat_id):
    with _BUSY_LOCK:
        if chat_id in _BUSY:
            raise BusyError("Brumesse is still working on this chat's branch. Try again in a moment.")
        _BUSY.add(chat_id)


def _release(chat_id):
    with _BUSY_LOCK:
        _BUSY.discard(chat_id)


class BusyError(Exception):
    pass


def _pr_body(chat, turns):
    out = ["Made by an agent in Brumesse.", "", "**What was asked**", ""]
    for t in turns:
        if t.get("commit_sha"):
            out += ["> " + line for line in t["prompt"].strip().splitlines()] + [""]
    checks = [t["check_status"] for t in turns if t.get("commit_sha")]
    out += ["**Check:** %s" % ((checks[-1] if checks else None) or "none ran"), "", "Brumesse-Chat: " + chat["id"]]
    return "\n".join(out)[:60000]


def start_pr(s, chat):
    """Push the branch and open a pull request, in the background. Never merges."""
    if not chat.get("base_sha") or not chat.get("branch"):
        raise GitError("This chat has no changes to open a pull request for.")
    if not shutil.which("gh"):
        raise GitError("Opening a pull request needs the GitHub command line tool (gh) on this machine.")
    repo = repo_info(s, chat["repo"])
    ws = Workspace(repo, chat["id"])
    tip = ws.tip()
    if not tip or tip == chat["base_sha"]:
        raise GitError("This chat has no changes to open a pull request for.")
    _claim(chat["id"])
    try:
        t = threading.Thread(target=_pr, args=(ws, chat, tip), name="brumesse-chat-pr", daemon=True)
        t.start()
    except BaseException:
        _release(chat["id"])
        raise
    return t


def _pr(ws, chat, tip):
    scrub, turns = scrubber(ws.repo["path"], chat["id"]), chat_store.list_turns(chat["id"])

    def say(kind, text):
        chat_store.add_event(chat["id"], turns[-1]["id"], kind, scrub(text))
    try:
        _slow_git(ws.where, ["push", "--no-follow-tags", "--recurse-submodules=no", "origin", "%s:%s" % (tip, ws.ref)])
        if chat.get("pr_url"):
            say("status", "Sent the newest changes to the pull request.")
            return
        p = subprocess.run(["gh", "pr", "create", "--base=" + ws.repo["base"], "--head=" + ws.branch,
                            "--title=" + (scrub(chat.get("title")) or "Changes from Brumesse"), "--body-file=-"],
                           input=scrub(_pr_body(chat, turns)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           cwd=ws.repo["path"], timeout=120, encoding="utf-8", errors="replace",
                           env=dict(_env(), GH_PROMPT_DISABLED="1", NO_COLOR="1"))
        url = _PR_URL.search(p.stdout)
        if url and (p.returncode == 0 or "already exists" in p.stdout):
            chat_store.set_chat_pr(chat["id"], url.group(0))
            say("status", "Pull request: " + url.group(0))
        else:
            say("warning", "The branch is on GitHub, but the pull request couldn't be opened. " + p.stdout.strip()[-600:])
    except subprocess.TimeoutExpired:
        say("warning", "The branch is on GitHub, but opening the pull request took too long. Try again.")
    except Exception as e:
        say("warning", "Couldn't open the pull request. %s" % e)
    finally:
        _release(chat["id"])


def discard(chat_id):
    """Close the chat for good. Raises LookupError, or RuntimeError while a turn is active."""
    _claim(chat_id)
    try:
        chat_store.discard_chat(chat_id)
    finally:
        _release(chat_id)


def clean_up(s, db_path=None):
    """Remove the folders and branches of discarded chats. Returns [(chat id, what went wrong)]."""
    problems = []
    for chat in chat_store.discarded_with_worktree(db_path=db_path):
        try:
            _claim(chat["id"])
        except BusyError:
            continue
        try:
            try:
                Workspace(repo_info(s, chat["repo"]), chat["id"]).discard()
            except GitError as e:
                problems.append((chat["id"], str(e)))
                folder = folder_of(chat["id"])
                if os.path.isdir(folder) and not os.path.islink(folder):
                    _rmtree(folder)  # the repo is gone from the settings: only the branch stays behind
            chat_store.set_chat_git(chat["id"], chat["branch"], None, chat["base_sha"], db_path=db_path)
        except OSError as e:
            problems.append((chat["id"], str(e)))
        finally:
            _release(chat["id"])
    return problems


def folder_sizes():
    """[(chat id, bytes)] of every chat folder on this machine."""
    out = []
    try:
        names = sorted(os.listdir(paths.CHAT_WORKTREES))
    except OSError:
        return out
    for name in names:
        full, total = os.path.join(paths.CHAT_WORKTREES, name), 0
        if not _CHAT_ID.fullmatch(name) or not os.path.isdir(full):
            continue
        for base, _, files in os.walk(full):
            for f in files:
                with contextlib.suppress(OSError):
                    total += os.lstat(os.path.join(base, f)).st_blocks * 512
        out.append((name, total))
    return out
