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

    def test_enter_in_a_form_submits_nothing(self):
        self.scenario("enter_in_a_form_submits_nothing")
