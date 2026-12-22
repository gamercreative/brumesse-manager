"""History, alerts and rules, and the Health page made from them."""
import contextlib
import os
import tempfile
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import alerts, config, health, health_store, llama, ollama, paths, registry, rules, sensors, server  # noqa: F401
from hm.platform.base import Platform
from hm.platform.darwin import Darwin
from tests.fakes import patched_platform, temp_config
from tests.test_watchdog import NowJob

T0 = 1800000000
OK = {"cpu": 50, "gpu": 45, "temp": 50, "mem": 40, "swap": 0.0, "disk": 200.0}


class Notifying(Platform):
    features = frozenset({"notify"})

    def __init__(self, home):
        super().__init__(home)
        self.sent = []

    def notify(self, title, text):
        self.sent.append(title)


class HealthCase(unittest.TestCase):
    settings = {}

    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        d = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.p = Notifying(d)
        self.job = NowJob()
        for cm in (mock.patch.object(paths, "HEALTH_DB", os.path.join(d, "health.db")), patched_platform(self.p),
                   temp_config({"defaults": dict(self.settings), "machines": {}}),
                   mock.patch.object(rules, "JOB", self.job), mock.patch.object(rules, "_FOLLOW", {}),
                   mock.patch.object(health, "_HOT", alerts.Level()), mock.patch.object(health, "_DISK", alerts.Level())):
            self.stack.enter_context(cm)
        self.t = T0

    def ticks(self, seconds, **readings):
        with mock.patch.object(health, "readings", return_value=dict(OK, **readings)):
            for _ in range(0, seconds, 30):
                self.t += 30
                health.tick(self.t)

    def open(self):
        return [a["title"] for a in health_store.open_alerts()]


class LevelTest(unittest.TestCase):
    def run_values(self, values, every=30, **kw):
        level, out = alerts.Level(), []
        for i, v in enumerate(values):
            out.append(level.update(v, 95, 60, 5, T0 + i * every, **kw))
        return out

    def test_only_a_stay_past_the_limit_counts(self):
        self.assertEqual(self.run_values([96, 96, 94, 96, 96, 96]), [None, None, None, None, None, "high"])

    def test_stays_high_until_well_below(self):
        self.assertEqual(self.run_values([99, 99, 99, 93, 89, 93])[2:], ["high", "high", "normal", None])

    def test_unknown_is_neither(self):
        self.assertEqual(self.run_values([99, None, 99, 99]), [None] * 4)

    def test_sleep_does_not_count_as_time_past_the_limit(self):
        self.assertEqual(self.run_values([99, 99], every=3600), [None, None])

    def test_below(self):
        self.assertEqual(self.run_values([90, 90, 90, 101], above=False)[2:], ["high", "normal"])


class AlertTest(HealthCase):
    def test_hot_alerts_once_and_ends_by_itself(self):
        self.ticks(270, temp=99)
        self.assertEqual(self.open(), [])
        self.ticks(900, temp=99)
        self.assertEqual(self.open(), ["This machine is hot"])
        self.ticks(60, temp=92)
        self.assertEqual(self.open(), ["This machine is hot"])
        self.ticks(30, temp=70)
        self.assertEqual(self.open(), [])
        self.assertEqual(self.p.sent, ["This machine is hot"])

    def test_dismissed_stays_away_until_it_happens_again(self):
        self.ticks(30, disk=3.0)
        self.assertEqual(self.open(), ["The disk is nearly full"])
        a = alerts.active()[0]
        self.assertEqual(set(a), {"id", "level", "title", "text"})
        alerts.dismiss(lambda m: None, str(a["id"]))
        self.ticks(300, disk=3.0)
        self.assertEqual(self.open(), [])
        self.ticks(30, disk=50.0)
        self.ticks(30, disk=3.0)
        self.assertEqual(self.open(), ["The disk is nearly full"])
        self.assertEqual(len(self.p.sent), 2)

    def test_a_restart_of_brumesse_does_not_notify_again(self):
        self.ticks(600, temp=99)
        with mock.patch.object(health, "_HOT", alerts.Level()):
            self.ticks(600, temp=99)
        self.assertEqual((self.open(), len(self.p.sent)), (["This machine is hot"], 1))

    def test_the_switches(self):
        config.update_settings(alert_temp=0, alert_disk_gb=0)
        self.ticks(600, temp=110, disk=0.5)
        self.assertEqual(self.open(), [])
        config.update_settings(alert_disk_gb=10, notify=False)
        self.ticks(30, disk=0.5)
        self.assertEqual((len(self.open()), self.p.sent), (1, []))

    def test_a_failing_notification_keeps_the_alert(self):
        with mock.patch.object(self.p, "notify", side_effect=RuntimeError("not allowed")), \
                mock.patch("sys.stderr"):
            self.ticks(30, disk=1.0)
        self.assertEqual(len(self.open()), 1)

    def test_a_broken_file_does_not_break_the_status(self):
        with open(paths.HEALTH_DB, "w") as f:
            f.write("this is not a database, however long you look at it" * 100)
        with mock.patch("sys.stderr"):
            self.assertEqual(alerts.active(), [])

    def test_a_linked_machine_may_dismiss_but_not_change_rules(self):
        self.assertTrue(registry.allowed("alert:dismiss", True))
        for name in ("rule:toggle", "rule:remove"):
            self.assertFalse(registry.allowed(name, True))


class RuleTest(HealthCase):
    def setUp(self):
        super().setUp()
        self.stopped = []
        self.running = [{"pid": 1}]
        for cm in (mock.patch.object(llama, "procs", lambda: self.running),
                   mock.patch.object(llama, "stop", lambda log: self.stopped.append("llama")),
                   mock.patch.object(ollama, "server_pid", return_value=None)):
            self.stack.enter_context(cm)

    def add(self, **kw):
        return rules.add(dict({"when": "temp", "value": 90, "minutes": 5, "do": "stop_models"}, **kw))

    def test_stops_the_model_once_after_five_minutes(self):
        self.add()
        self.ticks(270, temp=92)
        self.assertEqual(self.stopped, [])
        self.ticks(1200, temp=92)
        self.assertEqual(self.stopped, ["llama"])
        self.assertIn("Your rule: the temperature is above 90 °C for 5 min", self.open())
        self.ticks(30, temp=60)
        self.assertEqual(self.open(), [])
        self.ticks(600, temp=92)
        self.assertEqual(self.stopped, ["llama", "llama"])

    def test_waits_for_something_to_stop(self):
        self.add()
        self.running = []
        self.ticks(600, temp=92)
        self.assertEqual((self.stopped, self.open()), ([], []))
        self.running = [{"pid": 1}]
        self.ticks(30, temp=92)
        self.assertEqual(self.stopped, ["llama"])

    def test_waits_for_a_running_action(self):
        self.add(minutes=0)
        self.job.running, self.job.name = True, "Pull model x"
        self.ticks(60, temp=92)
        self.assertEqual(self.stopped, [])
        self.assertIn("Pull model x", health_store.open_alerts()[0]["text"])
        self.job.running = False
        self.ticks(30, temp=92)
        self.assertEqual(self.stopped, ["llama"])

    def test_says_when_the_action_failed(self):
        self.add(minutes=0)
        with mock.patch.object(llama, "stop", side_effect=RuntimeError("no")):
            self.ticks(30, temp=92)
        self.assertIn("could not", health_store.open_alerts()[0]["text"])

    def test_off_and_removed_rules_do_nothing_and_close_their_alert(self):
        r = self.add(when="disk", value=20, minutes=0, do="notify")
        self.ticks(30, disk=15.0)
        self.assertEqual(self.open(), ["Your rule: free disk space is below 20 GB"])
        rules.toggle(lambda m: None, r["id"])
        self.ticks(30, disk=15.0)
        self.assertEqual(self.open(), [])
        rules.remove(lambda m: None, r["id"])
        self.assertEqual(rules.load(config.settings()), [])

    def test_only_the_fixed_list(self):
        for bad in ({"do": "rm -rf /"}, {"when": "moon"}, {"value": 500}, {"value": None}, {"value": True},
                    {"minutes": -1}, {"value": "90"}, {"value": float("nan")}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.add(**bad)
        self.assertEqual(rules.load({"rules": ["x", None, {"when": "temp"}]}), [])


class HistoryTest(HealthCase):
    def test_a_week_is_kept_and_peaks_survive(self):
        health_store.add_sample(50, None, 10, 0, T0 - 8 * 86400)
        for i, c in enumerate((50, 88, 51)):
            health_store.add_sample(c, None, 10, 1024, T0 + i * 30)
        rows = health_store.series(0, 300)
        self.assertEqual([(r["t"], r["cpu"], r["gpu"]) for r in rows], [(T0, 88, None)])

    def test_looking_creates_no_file(self):
        self.assertEqual((health_store.series(0, 300), health_store.alerts(), alerts.active()), ([], [], []))
        self.assertFalse(os.path.exists(paths.HEALTH_DB))

    def test_chart_data(self):
        with mock.patch.object(health.time, "time", return_value=T0 + 60), \
                mock.patch.object(sensors, "read", return_value={"groups": [], "error": None}):
            self.assertIsNone(health.temperature_day({}, False))
            health_store.add_sample(71.26, None, 10, 512, T0)
            d = health.temperature_day({"alert_temp": 95}, False)
            swap = health.swap_history({}, False)
        r = d["ranges"][0]
        self.assertEqual([(l["name"], l["values"]) for l in r["series"]], [("CPU", [71.3])])
        self.assertEqual((r["to"] - r["from"], r["times"], d["limit"]), (86400, [T0], 95))
        self.assertEqual(swap["ranges"][1]["series"][0]["values"], [0.5])


class PageTest(HealthCase):
    def test_every_panel_draws_on_a_machine_that_knows_nothing(self):
        for p in [p for p in registry.PANELS if p.page == "health"]:
            for remote in (False, True):
                found, data = registry.panel_data(p.id, config.settings(), remote)
                self.assertTrue(data is None or isinstance(data, dict), p.id)

    def test_forms_stay_on_the_machine(self):
        page = next(p for p in registry.manifest(True, "box", "1")["pages"] if p["id"] == "health")
        self.assertNotIn("form", {q["type"] for q in page["panels"]})

    def test_saving_the_alert_settings(self):
        registry.save_form("alert-settings", {"alert_temp": None, "alert_disk_gb": 25, "notify": False})
        s = config.settings()
        self.assertEqual((s["alert_temp"], s["alert_disk_gb"], s["notify"]), (0, 25, False))
        for bad in ({"alert_temp": 20}, {"alert_disk_gb": "x"}, {"notify": 1}):
            with self.assertRaises(ValueError):
                registry.save_form("alert-settings", bad)

    def test_adding_a_rule_from_the_form(self):
        d = health.rule_form(config.settings(), False)
        self.assertIn("Added", registry.save_form("rule-new", d["values"]))
        self.assertEqual(len(health.rules_table(config.settings(), False)["rows"]), 1)


class NotifyCommandTest(unittest.TestCase):
    def test_macos_gets_the_words_as_arguments(self):
        evil = '" & (do shell script "id") & "'
        with mock.patch("hm.platform.darwin.run", return_value=(0, "")) as run:
            Darwin().notify("Title", evil)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[-2:], ["Title", evil])
        self.assertFalse(any(evil in part for part in cmd[:-1]))


if __name__ == "__main__":
    unittest.main()
