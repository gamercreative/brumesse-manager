"""The manifest and its panels: what a machine tells the window to draw, and the guards on it."""
import os
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import modules, overview, registry, server, settings_form  # noqa: F401  (server registers everything)

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
CARD = {"key": "llama", "label": "llama.cpp", "icon": "chip", "running": True, "detail": "up", "busy": False}


def ids(m):
    return [p["id"] for p in m["pages"]]


class ManifestTest(unittest.TestCase):
    def test_shape(self):
        m = registry.manifest(False, "box", "2.5")
        self.assertEqual((m["api"], m["machine"], m["version"]), (1, "box", "2.5"))
        self.assertEqual(ids(m)[0], "overview")
        for p in m["pages"]:
            self.assertEqual(set(p), {"id", "title", "icon", "scope", "order", "custom", "panels"})
            for q in p["panels"]:
                self.assertIn(q["type"], registry.PANEL_TYPES)
                self.assertEqual(q["source"], "/api/panel?id=" + q["id"])

    def test_converted_pages_are_panels_and_the_big_ones_stay_custom(self):
        pages = {p["id"]: p for p in registry.manifest(False, "box", "2.5")["pages"]}
        self.assertFalse(pages["overview"]["custom"])
        self.assertFalse(pages["settings"]["custom"])
        for custom in ("llama", "models", "bench"):
            self.assertTrue(pages[custom]["custom"], custom)

    def test_remote_view_drops_local_pages_and_panels(self):
        m = registry.manifest(True, "box", "2.5")
        self.assertNotIn("devices", ids(m))
        self.assertNotIn("clients", ids(m))
        panels = {q["id"] for p in m["pages"] for q in p["panels"]}
        self.assertTrue({"engines", "memory", "settings"} <= panels)
        self.assertFalse({"processes", "awake", "startup", "login"} & panels)

    def test_unknown_panel_type_is_refused_at_registration(self):
        with self.assertRaises(ValueError):
            registry.panel("overview", "x", "html", "X", 1)

    def test_ids_are_checked_at_registration(self):
        for bad in ("Docker", 'x"><img', "", "a" * 33, "disk\n"):
            with self.assertRaises(ValueError):
                registry.page(bad, "X", "cube", 1)
            with self.assertRaises(ValueError):
                registry.panel("overview", bad, "table", "X", 1)

    def test_a_module_adds_a_table_page_without_javascript(self):
        modules.load_all()
        pages = {p["id"]: p for p in registry.manifest(True, "box", "2.5")["pages"]}
        self.assertEqual([q["type"] for q in pages["storage"]["panels"]], ["table"])
        found, data = registry.panel_data("disks", {"models_dir": "~/models"}, True)
        self.assertTrue(found)
        self.assertTrue(data["rows"])
        for root, _, files in os.walk(os.path.join(UI, "js")):
            for f in files:
                with open(os.path.join(root, f)) as fh:
                    text = fh.read()
                self.assertFalse('"storage"' in text or '"disks"' in text, "%s knows the storage page" % f)

    def test_a_failing_panel_says_which_and_why(self):
        registry.panel("overview", "boom", "stats", "Boom", 999)(lambda s, remote: 1 / 0)
        try:
            req = server.Request("GET", "/api/panel", {"id": ["boom"]}, {}, False, None)
            code, data = server.r_panel(req)
            self.assertEqual(code, 500)
            self.assertIn("Panel boom failed", data["error"])
        finally:
            registry.PANELS[:] = [p for p in registry.PANELS if p.id != "boom"]


class OverviewPanelTest(unittest.TestCase):
    def test_card_buttons_follow_state(self):
        with mock.patch.object(overview.status, "recent", return_value={"cards": [CARD, dict(CARD, key="ollama", running=False)]}):
            items = overview.engines({}, False)["items"]
        self.assertEqual([b["action"] for b in items[0]["buttons"]], ["restart:llama", "stop:llama"])
        self.assertEqual([b["action"] for b in items[1]["buttons"]], ["start:ollama"])

    def test_no_alerts_hides_the_panel(self):
        st = {"engine_conflict": None, "foreign_ollama": None, "drift": []}
        with mock.patch.object(overview.status, "recent", return_value=st):
            self.assertIsNone(overview.alerts({}, False))

    def test_process_buttons_use_pid_actions(self):
        self.assertTrue(registry.ACTIONS["proc:kill"].check_arg("4242"))
        for bad in ("0", "-1", "1 2", "x", ""):
            self.assertFalse(registry.ACTIONS["proc:kill"].check_arg(bad), bad)
        self.assertFalse(registry.allowed("proc:kill", remote=True))


class SettingsFormTest(unittest.TestCase):
    def save(self, values):
        saved = {}
        cur = {"keep_alive": "30m", "models_dir": "~/models", "runner_bind": "", "num_parallel": 1}
        with mock.patch.object(settings_form, "settings", return_value=cur), \
                mock.patch.object(settings_form, "save_settings", side_effect=saved.update), \
                mock.patch.object(settings_form, "machine_name", return_value="box"):
            settings_form.save(values)
        return saved

    def test_saves_known_fields_only(self):
        out = self.save({"num_parallel": 2, "runner_bind": "0.0.0.0", "watchdog": False})
        self.assertEqual((out["num_parallel"], out["watchdog"], out["runner_bind"]), (2, False, ""))

    def test_refuses_bad_values_with_the_field_name(self):
        for values in ({"num_parallel": 99}, {"context": 5}, {"watchdog": "yes"}, {"start_all": ["rm"]},
                       {"keep_alive": "a\nb"}):
            with self.assertRaises(ValueError) as e:
                self.save(values)
            self.assertIn(list(values)[0], str(e.exception))

    def test_an_unchanged_value_outside_the_choices_still_saves(self):
        saved = {}
        cur = {"keep_alive": "30m", "models_dir": "~/models", "context": 40960}
        with mock.patch.object(settings_form, "settings", return_value=cur), \
                mock.patch.object(settings_form, "save_settings", side_effect=saved.update), \
                mock.patch.object(settings_form, "machine_name", return_value="box"):
            settings_form.save({"context": 40960, "watchdog": True})
        self.assertEqual((saved["context"], saved["watchdog"]), (40960, True))

    def test_empty_text_falls_back(self):
        out = self.save({"keep_alive": "", "models_dir": ""})
        self.assertEqual((out["keep_alive"], out["models_dir"]), ("30m", "~/models"))


if __name__ == "__main__":
    unittest.main()
