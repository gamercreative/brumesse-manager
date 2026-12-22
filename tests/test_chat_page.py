"""The chat page (ui/js/pages/chat.js) run in node with a small stand-in for the browser."""
import os
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from tests.node_page import NODE, NodePageTest


@unittest.skipUnless(NODE, "node is not installed")
class ChatPageTest(NodePageTest):
    script = "chat_page.mjs"
    module = os.path.join("pages", "chat.js")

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

    def test_a_repo_chat_shows_its_changes(self):
        self.scenario("a_repo_chat_shows_its_changes")

    def test_the_message_box_has_a_name(self):
        self.scenario("the_message_box_has_a_name")
