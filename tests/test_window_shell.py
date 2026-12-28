"""The window shell (ui/js/main.js) run in node with a small stand-in for the browser."""
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from tests.node_page import NODE, NodePageTest


@unittest.skipUnless(NODE, "node is not installed")
class WindowShellTest(NodePageTest):
    script = "shell.mjs"
    module = "main.js"

    def test_one_click_counts_once(self):
        self.scenario("one_click_counts_once")

    def test_benchmark_waits_for_its_data(self):
        self.scenario("benchmark_waits_for_its_data")

    def test_the_fastest_run_is_the_lit_one(self):
        self.scenario("the_fastest_run_is_the_lit_one")

    def test_a_failed_job_is_lit_until_you_close_it(self):
        self.scenario("a_failed_job_is_lit_until_you_close_it")

    def test_restart_is_lit_only_when_something_changed(self):
        self.scenario("restart_is_lit_only_when_something_changed")

    def test_enter_in_a_form_submits_nothing(self):
        self.scenario("enter_in_a_form_submits_nothing")

    def test_llama_never_shows_the_last_machine(self):
        self.scenario("llama_never_shows_the_last_machine")

    def test_a_click_during_a_switch_reaches_nobody(self):
        self.scenario("a_click_during_a_switch_reaches_nobody")

    def test_the_app_hears_what_waits(self):
        self.scenario("the_app_hears_what_waits")

    def test_copied_goes_back_to_copy(self):
        self.scenario("copied_goes_back_to_copy")
