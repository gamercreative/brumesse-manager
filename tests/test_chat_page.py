"""The chat page (ui/js/pages/chat.js) run in node with a small stand-in for the browser."""
import os
import shutil
import subprocess
import tempfile
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)

NODE = shutil.which("node")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(NODE, "node is not installed")
class ChatPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        shutil.copytree(os.path.join(REPO, "ui", "js"), os.path.join(cls.tmp.name, "ui", "js"))
        shutil.copytree(os.path.join(REPO, "tests", "js"), os.path.join(cls.tmp.name, "tests", "js"))
        with open(os.path.join(cls.tmp.name, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"type": "module"}')
        cls.runner = os.path.join(cls.tmp.name, "tests", "js", "chat_page.mjs")
        cls.page = os.path.join(cls.tmp.name, "ui", "js", "pages", "chat.js")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def scenario(self, name):
        result = subprocess.run([NODE, self.runner, self.page, name], capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            self.fail(f"scenario {name} exited with {result.returncode}:\n{result.stderr}")

    def test_typing_while_sending(self):
        self.scenario("typing_while_sending")

    def test_switching_during_a_poll(self):
        self.scenario("switching_during_a_poll")

    def test_a_refresh_during_a_poll_is_not_lost(self):
        self.scenario("a_refresh_during_a_poll_is_not_lost")

    def test_only_changes_are_fetched(self):
        self.scenario("only_changes_are_fetched")

    def test_a_rev_of_zero_counts(self):
        self.scenario("a_rev_of_zero_counts")

    def test_long_threads_load_at_once(self):
        self.scenario("long_threads_load_at_once")

    def test_no_mode_picker_without_modes(self):
        self.scenario("no_mode_picker_without_modes")

    def test_mode_picker_with_modes(self):
        self.scenario("mode_picker_with_modes")

    def test_mode_pill(self):
        self.scenario("mode_pill")

    def test_interrupted_says_why(self):
        self.scenario("interrupted_says_why")

    def test_a_failed_send_stays_with_its_chat(self):
        self.scenario("a_failed_send_stays_with_its_chat")

    def test_the_message_box_has_a_name(self):
        self.scenario("the_message_box_has_a_name")
