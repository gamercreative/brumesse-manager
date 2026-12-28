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

    def test_two_messages_right_after_each_other(self):
        self.scenario("two_messages_right_after_each_other")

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

    def test_a_request_says_when_it_is_denied(self):
        self.scenario("a_request_says_when_it_is_denied")

    def test_a_waiting_chat_has_the_sign_that_needs_you(self):
        self.scenario("a_waiting_chat_has_the_sign_that_needs_you")

    def test_the_end_stays_in_sight(self):
        self.scenario("the_end_stays_in_sight")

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

    def test_each_queued_message_has_its_own_place(self):
        self.scenario("each_queued_message_has_its_own_place")

    def test_messages_and_code_can_be_copied(self):
        self.scenario("messages_and_code_can_be_copied")

    def test_renaming_survives_a_poll(self):
        self.scenario("renaming_survives_a_poll")

    def test_escape_or_another_chat_ends_renaming(self):
        self.scenario("escape_or_another_chat_ends_renaming")

    def test_search_shows_titles_at_once_and_messages_later(self):
        self.scenario("search_shows_titles_at_once_and_messages_later")

    def test_search_on_an_older_machine_uses_titles(self):
        self.scenario("search_on_an_older_machine_uses_titles")
