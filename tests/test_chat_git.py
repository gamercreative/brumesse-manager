"""Branches, worktrees, pull requests and discarding, on throwaway repos."""
import hashlib
import io
import json
import os
import shutil
import sys
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_git, chat_store, chat_worker, cli, config, server
from tests.chat_git_case import ChatGitCase, git, result
from tests.fakes import temp_config

FAKE_GH = r'''#!%s
import json, os, sys
folder = %r
with open(os.path.join(folder, "gh.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "body": sys.stdin.read()}) + "\n")
while os.path.exists(os.path.join(folder, "gh.wait")):
    pass
with open(os.path.join(folder, "gh.answer")) as f:
    code, _, text = f.read().partition(" ")
print(text)
sys.exit(int(code))
'''


def snapshot(repo):
    """Everything in the user's own checkout: HEAD, index, status and the content of every file."""
    out = {"head": git(repo, "rev-parse", "HEAD"), "branch": git(repo, "symbolic-ref", "HEAD")}
    for name in ("index", "config", "HEAD"):
        with open(os.path.join(repo, ".git", name), "rb") as f:
            out[name] = hashlib.sha256(f.read()).hexdigest()
    for base, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            with open(os.path.join(base, f), "rb") as h:
                out[os.path.join(base, f)] = h.read()
    return out


class BranchTest(ChatGitCase):
    def test_the_users_own_checkout_stays_identical(self):
        self.write(os.path.join(self.repo, "a.txt"), "my own edit\n")
        self.write(os.path.join(self.repo, "staged.txt"), "staged\n")
        git(self.repo, "add", "staged.txt")
        self.write(os.path.join(self.repo, "untracked.txt"), "untracked\n")
        before = snapshot(self.repo)
        cid = self.chat()
        self.plan(["write", "a.txt", "agent\n"], ["write", "-rf", "x"], result())
        self.check(sys.executable, "-c", "open('left', 'w').close()")
        self.assertEqual(self.turn(cid)["check_status"], "passed")
        self.turn(cid)
        chat_git.diff(self.settings, chat_store.get_chat(cid))
        self.assertEqual(snapshot(self.repo), before)
        self.assertEqual(git(self.repo, "ls-tree", "--name-only", "brumesse/" + cid).splitlines(), ["-rf", "a.txt"])
        chat_git.discard(cid)
        self.assertEqual(chat_git.clean_up(self.settings), [])
        self.assertEqual(snapshot(self.repo), before)

    def test_it_starts_from_the_newest_base_on_origin(self):
        other = os.path.join(self.tmp, "other")
        git(self.tmp, "clone", "-q", self.origin, other)
        self.write(os.path.join(other, "new.txt"), "new")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "second")
        git(other, "push", "-q", "origin", "main")
        cid = self.chat()
        self.plan(result())
        self.turn(cid)
        self.assertTrue(os.path.exists(os.path.join(self.folder(cid), "new.txt")))
        self.assertEqual(self.events(cid, "warning"), [])

    def test_without_origin_it_uses_the_local_base_and_says_so(self):
        shutil.rmtree(self.origin)
        self.write(os.path.join(self.repo, "local.txt"), "x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "only here")
        cid = self.chat()
        self.plan(result())
        self.assertEqual(self.turn(cid)["status"], "done")
        self.assertTrue(os.path.exists(os.path.join(self.folder(cid), "local.txt")))
        warnings = self.events(cid, "warning")
        self.assertEqual(len(warnings), 1)
        self.assertNotIn(self.tmp, warnings[0].replace(self.origin, ""))

    def test_full_mode_cant_leave_the_branch_or_add_commits(self):
        self.settings["chat_allow_full"] = True
        cid = self.chat("full")
        run = ["git", "-c", "user.name=x", "-c", "user.email=x@x"]
        self.plan(["write", "one", "1"], ["run", ["git", "add", "-A"]], ["run", run + ["commit", "-m", "mine"]],
                  ["run", ["git", "checkout", "-b", "elsewhere"]], ["write", "two", "2"], result())
        turn = self.turn(cid, "work")
        self.assertEqual(self.on_branch(cid), ["work"])
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=", turn["commit_sha"]).splitlines(), ["one", "two"])
        self.assertEqual(git(self.folder(cid), "symbolic-ref", "HEAD"), "refs/heads/brumesse/" + cid)

    def test_the_git_file_in_the_folder_is_not_believed(self):
        """An agent can write it, and a repository can name programs to run."""
        evil = os.path.join(self.tmp, "evil")
        git(self.tmp, "init", "-q", evil)
        git(evil, "config", "core.fsmonitor", "touch %s/ran; false" % self.tmp)
        cid = self.chat()
        self.plan(["write", ".git", "gitdir: %s/.git\n" % evil], ["write", "b.txt", "x"], result())
        self.assertIsNotNone(self.turn(cid)["commit_sha"])
        self.assertEqual(self.on_branch(cid), ["change it"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "ran")))

    def test_hooks_dont_run(self):
        for name in ("post-checkout", "pre-commit", "post-commit", "reference-transaction", "pre-push"):
            path = os.path.join(self.repo, ".git", "hooks", name)
            self.write(path, "#!/bin/sh\ntouch %s/hook-ran\n" % self.tmp)
            os.chmod(path, 0o755)
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.assertIsNotNone(self.turn(cid)["commit_sha"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "hook-ran")))

    def test_a_folder_that_was_deleted_by_hand_comes_back(self):
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.turn(cid)
        shutil.rmtree(self.folder(cid))
        self.plan(["write", "c.txt", "x"], result())
        self.assertEqual(self.turn(cid, "again")["status"], "done")
        self.assertEqual(self.on_branch(cid), ["change it", "again"])
        self.assertTrue(os.path.exists(os.path.join(self.folder(cid), "b.txt")))

    def test_a_checkout_that_never_finished_is_made_again(self):
        cid = self.chat()
        self.plan(result())
        self.turn(cid)
        os.unlink(os.path.join(self.repo, ".git", "worktrees", cid, "index"))
        os.unlink(os.path.join(self.folder(cid), "a.txt"))
        self.assertIsNone(self.turn(cid)["commit_sha"])  # not a commit that deletes a.txt
        self.assertTrue(os.path.exists(os.path.join(self.folder(cid), "a.txt")))

    def test_names_that_start_with_a_dash_never_become_options(self):
        for bad in ("-x", "--upload-pack=touch x", "", "a b", "a..b", "x\0y", None):
            self.assertFalse(chat_git.valid_branch(bad), bad)
        self.assertTrue(chat_git.valid_branch("release/1.0"))
        self.settings["chat_repos"]["demo"]["base"] = "--upload-pack=touch x"
        cid = self.chat()
        turn = self.turn(cid)
        self.assertEqual(turn["status"], "failed")
        self.assertIn("invalid name", turn["error"])
        with temp_config({}), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.chat_cmd(["chat", "repo", "add", "x", self.repo, "--base", "-x"]), 2)
        self.assertIn("Invalid base branch", err.getvalue())
        for bad in ("../../etc", "-rf", "abc"):
            with self.assertRaises(chat_git.GitError):
                chat_git.folder_of(bad)


class DiscardTest(ChatGitCase):
    def setUp(self):
        super().setUp()
        self.cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.turn(self.cid)

    def _branches(self):
        return git(self.repo, "branch", "--format=%(refname:short)").splitlines()

    def test_it_removes_the_folder_and_the_branch(self):
        cache = os.path.join(self.folder(self.cid), "cache", "deep")
        self.write(os.path.join(cache, "f"), "x")
        os.chmod(cache, 0o500)  # as Go's module cache does
        chat_git.discard(self.cid)
        self.assertEqual(chat_git.clean_up(self.settings), [])
        self.assertFalse(os.path.exists(self.folder(self.cid)))
        self.assertEqual(self._branches(), ["main"])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        self.assertEqual(chat_store.get_chat(self.cid)["state"], "discarded")  # the record stays

    def test_a_branch_the_user_has_checked_out_stays(self):
        mine = os.path.join(self.tmp, "mine")
        git(self.repo, "worktree", "add", "-q", "--force", mine, "brumesse/" + self.cid)
        chat_git.discard(self.cid)
        self.assertEqual(len(chat_git.clean_up(self.settings)), 1)
        self.assertFalse(os.path.exists(self.folder(self.cid)))
        self.assertIn("brumesse/" + self.cid, self._branches())
        self.assertTrue(os.path.exists(os.path.join(mine, "b.txt")))

    def test_a_link_in_place_of_the_folder_is_not_followed(self):
        precious = os.path.join(self.tmp, "precious")
        shutil.move(self.folder(self.cid), precious)
        os.symlink(precious, self.folder(self.cid))
        chat_git.discard(self.cid)
        chat_git.clean_up(self.settings)
        self.assertFalse(os.path.lexists(self.folder(self.cid)))
        self.assertTrue(os.path.exists(os.path.join(precious, "b.txt")))

    def test_the_folder_goes_even_when_the_repo_left_the_settings(self):
        chat_git.discard(self.cid)
        self.assertEqual(len(chat_git.clean_up({"chat_repos": {}})), 1)
        self.assertFalse(os.path.exists(self.folder(self.cid)))
        self.assertEqual(chat_git.clean_up({"chat_repos": {}}), [])

    def test_a_start_finishes_what_was_left(self):
        chat_store.discard_chat(self.cid)
        self.worker().start()
        self.wait(lambda: not os.path.exists(self.folder(self.cid)))

    def test_worktrees_lists_the_rest_with_sizes(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.chat_cmd(["chat", "worktrees"]), 0)
        self.assertIn(self.cid, out.getvalue())
        self.assertIn(" MB", out.getvalue())
        chat_git.discard(self.cid)
        chat_git.clean_up(self.settings)
        with redirect_stdout(io.StringIO()) as out:
            cli.chat_cmd(["chat", "worktrees"])
        self.assertEqual(out.getvalue(), "No chat folders.\n")


class GitRoutesTest(ChatGitCase):
    def setUp(self):
        super().setUp()
        self.script("gh", FAKE_GH % (sys.executable, self.tmp))
        self.gh("0 https://github.com/me/demo/pull/7")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.LocalHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        host = "127.0.0.1:%d" % srv.server_address[1]
        server.ALLOWED_HOSTS.add(host)
        self.addCleanup(server.ALLOWED_HOSTS.discard, host)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = "http://" + host
        cfg = temp_config({"defaults": self.settings})
        cfg.__enter__()
        self.addCleanup(cfg.__exit__, None, None, None)
        self.cid = self.chat()
        self.check(sys.executable, "-c", "print('fine')")
        self.plan(["write", "b.txt", "new line\n"], result())

    def gh(self, answer):
        self.write(os.path.join(self.tmp, "gh.answer"), answer)

    def gh_calls(self):
        with open(os.path.join(self.tmp, "gh.jsonl")) as f:
            return [json.loads(line) for line in f]

    def ask(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method, headers={"X-Token": server.TOKEN})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                code, raw = r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read().decode()
        self.assertNotIn(self.tmp, raw)  # no route returns a path
        return code, json.loads(raw)

    def pr(self):
        code, body = self.ask("POST", "/api/chat/pr", {"id": self.cid})
        if code == 200:
            self.wait(lambda: not chat_git.is_busy(self.cid))
        return code, body

    def test_diff(self):
        self.assertEqual(self.ask("GET", "/api/chat/diff?id=" + self.cid), (200, {"stat": "", "diff": "", "cut": False}))
        self.turn(self.cid)
        code, d = self.ask("GET", "/api/chat/diff?id=" + self.cid)
        self.assertEqual((code, d["cut"]), (200, False))
        self.assertIn("1 file changed", d["stat"])
        self.assertIn("+new line", d["diff"])
        self.assertEqual(self.ask("GET", "/api/chat/diff?stat=1&id=" + self.cid)[1]["diff"], "")
        with mock.patch.object(chat_git, "DIFF_MAX", 20):
            d = self.ask("GET", "/api/chat/diff?id=" + self.cid)[1]
        self.assertEqual((len(d["diff"]), d["cut"]), (20, True))
        self.ask("GET", "/api/chat/thread?id=" + self.cid)

    def test_pull_request(self):
        self.assertEqual(self.pr()[0], 400)  # nothing changed yet
        self.turn(self.cid, "--title x")
        self.assertEqual(self.pr(), (200, {"started": True}))
        call = self.gh_calls()[0]
        self.assertEqual(call["argv"], ["pr", "create", "--base=main", "--head=brumesse/" + self.cid,
                                        "--title=--title x", "--body-file=-"])
        self.assertIn("> --title x", call["body"])
        self.assertIn("**Check:** passed", call["body"])
        self.assertEqual(chat_store.get_chat(self.cid)["pr_url"], "https://github.com/me/demo/pull/7")
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "brumesse/" + self.cid), "--title x")

        self.plan(["write", "c.txt", "x"], result())
        second = self.turn(self.cid, "more")
        self.assertEqual(self.pr()[0], 200)
        self.assertEqual(len(self.gh_calls()), 1)  # there is one already: only push
        self.assertEqual(git(self.origin, "rev-parse", "brumesse/" + self.cid), second["commit_sha"])
        self.assertEqual(git(self.origin, "log", "--format=%s", "main"), "first")  # nothing was merged

    def test_a_pull_request_that_exists_is_taken_over_and_a_failure_is_told(self):
        self.turn(self.cid)
        self.gh("1 no login for github.com in %s" % self.repo)
        self.pr()
        self.assertIsNone(chat_store.get_chat(self.cid)["pr_url"])
        self.assertIn("no login for github.com in <repo>", self.events(self.cid, "warning")[-1])
        self.gh("1 a pull request already exists: https://github.com/me/demo/pull/9")
        self.pr()
        self.assertEqual(chat_store.get_chat(self.cid)["pr_url"], "https://github.com/me/demo/pull/9")

    def test_pr_and_discard_during_a_turn_are_a_409(self):
        self.turn(self.cid)
        with mock.patch.object(chat_worker, "wake_worker"):
            self.ask("POST", "/api/chat/send", {"id": self.cid, "text": "more", "key": "k9"})
            for claim in (False, True):
                if claim:
                    chat_store.claim_next_turn()
                for path in ("/api/chat/pr", "/api/chat/discard"):
                    self.assertEqual(self.ask("POST", path, {"id": self.cid})[0], 409, (path, claim))
        self.assertTrue(os.path.isdir(self.folder(self.cid)))

    def test_discard_and_a_second_pr_wait_for_a_running_one(self):
        self.turn(self.cid)
        wait = os.path.join(self.tmp, "gh.wait")
        self.write(wait, "")
        self.assertEqual(self.ask("POST", "/api/chat/pr", {"id": self.cid})[0], 200)
        self.assertTrue(self.ask("GET", "/api/chat/thread?id=" + self.cid)[1]["chat"]["git_busy"])
        for path in ("/api/chat/pr", "/api/chat/discard"):
            self.assertEqual(self.ask("POST", path, {"id": self.cid})[0], 409, path)
        os.unlink(wait)
        self.wait(lambda: not chat_git.is_busy(self.cid))
        with mock.patch.object(server, "settings", lambda: dict(config.settings(), **self.settings)):
            self.assertEqual(self.ask("POST", "/api/chat/discard", {"id": self.cid})[0], 200)
        self.wait(lambda: not os.path.exists(self.folder(self.cid)))
        self.assertIn("brumesse/" + self.cid, git(self.origin, "branch"))  # the one on GitHub stays

    def test_no_way_to_merge(self):
        self.assertEqual([r for r in server.ROUTES if "merge" in r[1]], [])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(cli.chat_cmd(["chat", "merge", self.cid]), 2)


if __name__ == "__main__":
    unittest.main()
