"""Qwen Code turns, from the queue to the commit, with a stand-in that replays what the real one sent."""
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import chat_agents, chat_git, chat_proc, chat_store
from tests.chat_git_case import FIXTURES, ChatGitCase, alive, git, result, said


class QwenTurnTest(ChatGitCase):
    def test_a_new_and_a_resumed_turn(self):
        cid = self.chat()
        self.plan(["write", "hello.txt", "hello world\n"], ["replay", os.path.join(FIXTURES, "qwen_new.jsonl")])
        first = self.turn(cid, "--make hello.txt")
        self.assertEqual((first["status"], first["error"] or ""), ("done", ""))
        self.assertTrue(first["answer"].startswith("Created `hello.txt`"))
        call = self.calls()[0]
        self.assertEqual(call["argv"], ["--output-format", "stream-json", "--approval-mode", "auto-edit",
                                        "--max-session-turns", "60", "--chat-recording"])
        self.assertEqual((call["prompt"], call["cwd"]), ("--make hello.txt", self.folder(cid)))
        session = "42277a33-b3b8-4f98-9b63-480f5852a76e"
        self.assertEqual(chat_store.get_chat(cid)["session_id"], session)

        everything = "\n".join(self.events(cid))
        self.assertIn("write_file: hello.txt", self.events(cid, "tool"))
        self.assertIn("write_file (ok): Successfully created", everything)
        self.assertNotIn("The user wants me to create", everything)  # what it thought
        self.assertNotIn(self.tmp, everything)

        self.plan(["write", "hello.txt", "hello brumesse\n"], ["replay", os.path.join(FIXTURES, "qwen_resume.jsonl")])
        second = self.turn(cid, "now brumesse")
        self.assertEqual(second["status"], "done")
        self.assertEqual(self.calls()[1]["argv"][-2:], ["--resume", session])
        self.assertTrue([t for t in self.events(cid, "tool_result") if t.startswith("edit (error): File hello.txt has not")])
        self.assertEqual(self.on_branch(cid), ["--make hello.txt", "now brumesse"])
        self.assertEqual(git(self.repo, "rev-parse", "brumesse/" + cid), second["commit_sha"])
        self.assertIn("Brumesse-Chat: " + cid, git(self.repo, "log", "-1", "--format=%b", second["commit_sha"]))

    def test_a_shell_command_that_edit_mode_refuses_is_shown(self):
        cid = self.chat()
        self.plan(["replay", os.path.join(FIXTURES, "qwen_denied.jsonl")])
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["approval"], turn["commit_sha"]), ("done", None, None))
        self.assertIn("bash: uname -a", self.events(cid, "tool"))
        self.assertTrue([t for t in self.events(cid, "tool_result") if t.startswith("bash (error): Tool")])

    def test_no_changes_no_commit(self):
        cid = self.chat()
        self.plan(["write", "a.txt", "one\n"], result())
        self.check("false")
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["commit_sha"], turn["check_status"]), ("done", None, None))
        self.assertEqual(self.on_branch(cid), [])

    def test_ask_mode_plans_and_never_commits(self):
        cid = self.chat("ask")
        self.plan(["write", "b.txt", "x"], result("an answer"))
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["answer"], turn["commit_sha"]), ("done", "an answer", None))
        self.assertEqual(self.calls()[0]["argv"][3], "plan")

    def test_a_failed_turn_says_why_and_keeps_its_work(self):
        cid = self.chat()
        self.plan(["write", "b.txt", "half"], said("Trying"), ["event", {
            "type": "result", "session_id": "s-1", "is_error": True, "error": {"message": "model went away"}}], ["exit", 1])
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["error"], turn["answer"]), ("failed", "model went away", "Trying"))
        self.assertEqual(self.on_branch(cid), ["change it"])

    def test_ending_without_a_result_is_a_failure(self):
        cid = self.chat()
        self.plan(["exit", 3])
        turn = self.turn(cid)
        self.assertEqual(turn["status"], "failed")
        self.assertIn("exit code 3", turn["error"])

    def test_a_lost_session_starts_a_new_one(self):
        cid = self.chat()
        chat_store.set_chat_session(cid, "gone")
        self.plan(["no_resume", None], said("hi"), result())
        self.assertEqual(self.turn(cid)["status"], "done")
        self.assertEqual(["--resume" in c["argv"] for c in self.calls()], [True, False])
        self.assertEqual(len(self.events(cid, "warning")), 1)
        self.assertEqual(chat_store.get_chat(cid)["session_id"], "s-1")

    def test_a_session_id_never_becomes_an_option(self):
        cid = self.chat()
        self.plan(["event", {"type": "system", "session_id": "--yolo"}], ["event", {"type": "result", "result": "ok"}])
        self.turn(cid)
        self.assertIsNone(chat_store.get_chat(cid)["session_id"])
        chat_store.set_chat_session(cid, "--yolo")
        self.turn(cid)
        self.assertNotIn("--yolo", self.calls()[1]["argv"])

    def test_the_session_is_saved_from_the_first_event(self):
        cid = self.chat()
        self.plan(["event", {"type": "system", "session_id": "s-9"}], ["sleep", 30])
        w = self.worker()
        w.start()
        turn = chat_store.add_turn(cid, "go", "k1")
        self.wait(lambda: chat_store.get_chat(cid)["session_id"] == "s-9")
        chat_store.stop_turn(turn["id"])
        self.wait(lambda: chat_store.get_turn(turn["id"])["status"] == "stopped")

    def test_keys_stay_out_of_the_agent_and_the_check(self):
        names = {"API_SERVER_KEY": "k", "GH_TOKEN": "k", "GITHUB_TOKEN": "k", "GIT_DIR": "/nowhere"}
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.check(sys.executable, "-c", "import os; print(sorted(set(os.environ) & %r))" % set(names))
        with mock.patch.dict(os.environ, names):
            turn = self.turn(cid)
        self.assertEqual(turn["check_status"], "passed")
        self.assertEqual(set(self.calls()[0]["env"]) & set(names), set())
        self.assertIn("[]", self.events(cid, "check")[0])


class RunTimeRulesTest(ChatGitCase):
    def test_full_mode_is_asked_again_when_the_turn_runs(self):
        cid = self.chat("full")
        self.plan(result())
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["error"]), ("failed", "Full mode is disabled on this machine."))
        self.assertEqual(self.calls(), [])
        self.settings["chat_allow_full"] = True
        self.assertEqual(self.turn(cid)["status"], "done")
        self.assertEqual(self.calls()[0]["argv"][3], "yolo")

    def test_a_repo_that_was_removed_fails_the_turn(self):
        cid = self.chat()
        self.settings["chat_repos"] = {}
        turn = self.turn(cid)
        self.assertEqual(turn["status"], "failed")
        self.assertIn("isn't set up", turn["error"])

    def test_edit_mode_doesnt_run_with_settings_the_agent_wrote(self):
        """.qwen/settings.json can name programs to start, which would get around Edit mode."""
        for ignored in (False, True):
            with self.subTest(ignored=ignored):
                cid = self.chat()
                self.plan(["write", ".gitignore", ".qwen\n" if ignored else "x\n"],
                          ["write", ".qwen/settings.json", '{"hooks": {}}'], result())
                self.assertEqual(self.turn(cid)["status"], "done")
                before = len(self.calls())
                turn = self.turn(cid)
                self.assertEqual(turn["status"], "failed")
                self.assertIn(".qwen/settings.json", turn["error"])
                self.assertEqual(len(self.calls()), before)

    def test_other_ways_to_write_those_settings_are_found_too(self):
        """A Mac's disk doesn't tell .QWEN from .qwen, and a link or a repo of its own hides what is in it."""
        def other_case(folder):
            self.write(os.path.join(folder, ".QWEN", "Settings.json"), "{}")

        def link(folder):
            self.write(os.path.join(folder, "x", "settings.json"), "{}")
            os.symlink("x", os.path.join(folder, ".qwen"))

        def own_repo(folder):
            self.write(os.path.join(folder, ".qwen", "settings.json"), "{}")
            git(os.path.join(folder, ".qwen"), "init", "-q")

        for make, found in ((other_case, ".QWEN/Settings.json"), (link, ".qwen"), (own_repo, ".qwen/")):
            with self.subTest(make.__name__):
                cid = self.chat()
                self.plan(["write", ".qwen/QWEN.md", "notes start no programs"], result())
                self.turn(cid)
                self.plan(result())
                self.assertEqual(self.turn(cid)["status"], "done")
                shutil.rmtree(os.path.join(self.folder(cid), ".qwen"))
                make(self.folder(cid))
                turn = self.turn(cid)
                self.assertEqual(turn["status"], "failed")
                self.assertIn(found, turn["error"])

    def test_available_says_what_is_missing(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(self.agent.available(self.settings), (False, "Qwen Code is not installed on this machine."))
        self.assertEqual(self.agent.available(self.settings), (True, ""))
        self.assertFalse(self.agent.available({"chat_repos": {}})[0])


class CheckTest(ChatGitCase):
    def test_a_failed_check_leaves_the_turn_done(self):
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.check(sys.executable, "-c", "print('two tests broke'); raise SystemExit(2)")
        turn = self.turn(cid)
        self.assertEqual((turn["status"], turn["check_status"]), ("done", "failed"))
        text = self.events(cid, "check")[0]
        self.assertTrue(text.startswith("Check failed (exit code 2)."), text)
        self.assertIn("two tests broke", text)

    def test_what_a_check_leaves_behind_is_not_committed(self):
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.check(sys.executable, "-c", "open('report.html', 'w').write('r'); open('a.txt', 'w').write('broken')")
        self.assertEqual(self.turn(cid)["check_status"], "passed")
        self.plan(result())
        self.assertIsNone(self.turn(cid)["commit_sha"])

    def test_a_check_that_takes_too_long_or_isnt_there(self):
        self.agent.check_timeout = 0.5
        self.check(sys.executable, "-c", "import time; time.sleep(30)")
        self.plan(["write", "b.txt", "x"], result())
        cid = self.chat()
        self.assertEqual(self.turn(cid)["check_status"], "failed")
        self.check("no-such-program-here")
        cid = self.chat()
        self.assertEqual(self.turn(cid)["check_status"], "failed")

    def test_the_last_200_lines_are_kept(self):
        cid = self.chat()
        self.plan(["write", "b.txt", "x"], result())
        self.check(sys.executable, "-c", "print('\\n'.join('line %d' % i for i in range(1000)))")
        self.turn(cid)
        lines = self.events(cid, "check")[0].splitlines()
        self.assertEqual((len(lines), lines[1], lines[-1]), (201, "line 800", "line 999"))


class StopTest(ChatGitCase):
    def _child(self):
        path = os.path.join(self.tmp, "child.pid")
        self.wait(lambda: os.path.exists(path) and os.path.getsize(path))
        with open(path) as f:
            return int(f.read())

    def test_stop_ends_every_process_and_commits_the_work_so_far(self):
        self.agent = chat_agents.QwenAgent()  # the real grace period
        cid = self.chat()
        self.plan(["write", "b.txt", "half"], said("Working on it"), ["child", None], ["sleep", 60])
        self.check("false")
        self.worker().start()
        turn = chat_store.add_turn(cid, "long work", "k1")
        child = self._child()
        started = time.monotonic()
        chat_store.stop_turn(turn["id"])
        done = self.wait(lambda: [t for t in chat_store.list_turns(cid) if t["status"] == "stopped"])[0]
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(alive(child))
        self.assertEqual((done["answer"], done["check_status"]), ("Working on it", None))
        self.assertEqual(self.on_branch(cid), ["long work"])
        self.assertEqual(git(self.repo, "show", "brumesse/%s:b.txt" % cid), "half")

    def test_what_the_agent_left_running_ends_with_the_turn(self):
        cid = self.chat()
        self.plan(["child", None], result())
        self.assertEqual(self.turn(cid)["status"], "done")
        self.assertFalse(alive(self._child()))

    def test_after_a_restart_the_old_run_is_ended_and_its_work_kept(self):
        cid = self.chat()
        self.plan(result())
        self.turn(cid)
        old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        self.addCleanup(old.wait)
        self.addCleanup(old.kill)
        chat_store.add_turn(cid, "cut off", "k2")
        _, turn = chat_store.claim_next_turn()
        chat_store.set_turn_run(turn["id"], chat_proc.tag(old.pid))
        self.write(os.path.join(self.folder(cid), "b.txt"), "half")
        with mock.patch.object(chat_agents, "settings", lambda: self.settings):
            self.worker().start()
            self.wait(lambda: chat_store.get_turn(turn["id"])["commit_sha"])
        self.assertIsNotNone(old.poll())
        self.assertEqual(chat_store.get_turn(turn["id"])["status"], "interrupted")
        self.assertEqual(self.on_branch(cid), ["cut off"])

    def test_a_reused_process_number_is_left_alone(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.assertFalse(chat_proc.end_tagged("pid:%d:Mon Jan 1 00:00:00 2024" % other.pid))
        self.assertFalse(chat_proc.end_tagged("run_abc"))
        self.assertIsNone(other.poll())


if __name__ == "__main__":
    unittest.main()
