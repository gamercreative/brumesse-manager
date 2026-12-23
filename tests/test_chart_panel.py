"""The chart panel (ui/js/panels/chart.js) run in node."""
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from tests.node_page import NODE, NodePageTest


@unittest.skipUnless(NODE, "node is not installed")
class ChartPanelTest(NodePageTest):
    script = "chart_panel.mjs"
    module = "panels/chart.js"

    def test_gaps_are_not_drawn_over(self):
        self.scenario("gaps_are_not_drawn_over")

    def test_axes_are_round(self):
        self.scenario("axes_are_round")

    def test_names_are_text(self):
        self.scenario("names_are_text")

    def test_empty_and_broken_data(self):
        self.scenario("empty_and_broken_data")
