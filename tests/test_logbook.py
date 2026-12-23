"""The logbook: reading logs into patterns, what gets a report, and the page. The llama.cpp lines are real."""
import contextlib
import os
import stat
import tempfile
import time
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import logbook, logbook_page, logbook_store as store, paths, registry, reports, server  # noqa: F401
from tests.fakes import fixture, temp_config

T0 = 1800000000.0 - 1800000000 % 3600  # a full hour
HOUR, DAY = 3600, 86400


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


class LogCase(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.dir = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.logs = {n: os.path.join(self.dir, n + ".log") for n in ("llama", "ollama", "gateway", "manager")}
        for cm in (mock.patch.object(paths, "LOGBOOK_DB", os.path.join(self.dir, "logbook.db")),
                   mock.patch.object(paths, "LOGS", dict(self.logs, journal="journal:ollama")),
                   mock.patch.object(logbook, "_MINERS", {}), mock.patch.object(logbook, "_CLEANED", {"t": T0 + 99 * DAY}),
                   temp_config({"defaults": {}, "machines": {}})):
            self.stack.enter_context(cm)

    def write(self, name, text, t, mode="a"):
        with open(self.logs[name], mode) as f:
            f.write(text)
        os.utime(self.logs[name], (t, t))

    def look(self, t):
        return logbook.tick(t)

    def patterns(self, source="llama", level="EW"):
        return {p["template"]: p for p in store.source_patterns(source) if p["level"] in level}

    def reports(self):
        return store.reports(["llama", "ollama", "gateway", "manager", "all"])


class RealLinesTest(LogCase):
    def read_all(self):
        self.look(T0 - 9 * HOUR)  # no log yet, so everything that comes is new
        self.write("llama", "=== started %s · preset qwen4\n=== llama-server --api-key hunter22 -m x.gguf\n%s\n" % (
            stamp(T0 - 146 * 60 - 10), fixture("llama_server.log")), T0)
        self.look(T0)

    def test_thirty_lines_become_a_few_patterns(self):
        self.read_all()
        found = self.patterns()
        self.assertEqual(sorted(p["total"] for p in found.values()), [2, 2, 2, 6])
        self.assertIn("srv send_error: task id = <n>, error: request (<n> tokens) exceeds the available context size "
                      "(<n> tokens), try increasing it", found)

    def test_only_the_two_real_problems_get_a_report_and_plain_code_names_them(self):
        self.read_all()
        self.assertEqual(sorted((r["kind"], r["made_by"], r["category"]) for r in self.reports()),
                         [("new", "rules", "agent settings"), ("new", "rules", "request limits")])

    def test_times_come_from_when_the_server_started(self):
        self.read_all()
        p = next(p for t, p in self.patterns().items() if "reasoning_effort" in t)
        start = T0 - 146 * 60 - 10
        self.assertAlmostEqual(p["first"], start + 138 * 60 + 5.3, delta=1)
        self.assertAlmostEqual(p["last"], start + 146 * 60 + 3.2, delta=1)

    def test_the_servers_clock_stands_still_while_a_mac_sleeps(self):
        self.write("llama", "=== started %s · preset a\n0.01.000.000 I slot a\n" % stamp(T0), T0 + 1)
        self.look(T0 + 2)
        self.write("llama", "0.02.000.000 E srv boom\n", T0 + 8 * HOUR)  # one second later by its own clock
        self.look(T0 + 8 * HOUR + 5)
        self.assertEqual([p["last"] for p in self.patterns().values()], [T0 + 8 * HOUR])

    def test_a_key_never_reaches_the_file(self):
        self.read_all()
        with open(paths.LOGBOOK_DB, "rb") as f:
            self.assertNotIn(b"hunter22", f.read())

    def test_the_file_is_private_and_reading_an_empty_logbook_doesnt_make_it(self):
        for p in [p for p in registry.PANELS if p.page == "logbook" and p.id != "logbook-settings"]:
            registry.panel_data(p.id, {"logbook_enabled": True}, False)
        self.assertFalse(os.path.exists(paths.LOGBOOK_DB))
        self.read_all()
        self.assertEqual(stat.S_IMODE(os.stat(paths.LOGBOOK_DB).st_mode), 0o600)


class HideTest(unittest.TestCase):
    def test_secrets_are_replaced(self):
        for text, secret in (
                ("Authorization: Bearer abcdef0123456789", "abcdef0123456789"), ("OPENAI_API_KEY=sk-proj-abcdefghijk123", "abcdefghijk"),
                ('{"api_key": "topsecret1"}', "topsecret1"), ("GET http://me:pass1234@host/x", "pass1234"),
                ("GET https://host/x?token=abc&b=2 200", "abc"), ("bot123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQr", "AAbbCC"),
                ("password: hunter22", "hunter22"), ("x" * 20 + "1" * 30, "1" * 30), ("access_token=q1w2e3r4t5", "q1w2e3")):
            self.assertNotIn(secret, logbook.hide(text), text)

    def test_the_home_folder_loses_its_name(self):
        self.assertEqual(logbook.hide("open %s/models/a.gguf" % paths.HOME), "open ~/models/a.gguf")

    def test_ordinary_lines_stay_as_they_are(self):
        for text in ("n_tokens = 49151, truncated = 0", "token: 151643", "request (52355 tokens) exceeds the size (49152 tokens)",
                     "loading Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"):
            self.assertEqual(logbook.hide(text), text)


class FormatTest(LogCase):
    def test_every_log_has_its_own_way_to_write_time_and_level(self):
        for raw, style, level, t in (
                ("2026-12-13 10:00:00,123 - gateway - ERROR - no", "python", "E", "2026-12-13 10:00:00"),
                ("2026-12-13 10:00:00,123 WARNING x: error count 0", "python", "W", "2026-12-13 10:00:00"),
                ('time=2026-12-13T10:00:00.5 level=WARN msg="x"', "go", "W", "2026-12-13 10:00:00"),
                ('[GIN] 2026/12/13 - 10:00:00 | 500 |  1.2ms | 127.0.0.1 | POST "/v1/chat/completions"', "gin", "E", "2026-12-13 10:00:00"),
                ('[GIN] 2026/12/13 - 10:00:00 | 200 |  1.2ms | 127.0.0.1 | GET "/api/ps"', "gin", "I", "2026-12-13 10:00:00")):
            x = logbook.Line(raw)
            self.assertEqual((x.style, x.level, stamp(x.t)), (style, level, t), raw)
        zone = logbook.Line("time=2026-12-13T10:00:00.123+02:00 level=INFO msg=x")
        self.assertEqual(zone.t, 1797148800)

    def test_a_traceback_is_one_error(self):
        self.look(T0)
        self.write("gateway", "%s,001 - gw - ERROR - job failed\nTraceback (most recent call last):\n  File \"a.py\", line 3\n"
                   "ValueError: bad\n%s,002 - gw - INFO - fine\n" % (stamp(T0), stamp(T0 + 1)), T0 + 1)
        self.look(T0 + 2)
        (p,) = self.patterns("gateway").values()
        self.assertEqual(p["total"], 1)
        self.assertIn("ValueError: bad", store.events(p["id"])[0]["text"])

    def test_a_crash_without_a_time_isnt_swallowed_by_the_line_before_it(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 I slot a\nggml.c:12: GGML_ASSERT(x) failed\n", T0 + 1)
        self.look(T0 + 2)
        self.assertEqual(len(self.patterns()), 1)

    def test_a_log_without_times_gets_the_time_of_the_file(self):
        self.look(T0)
        self.write("manager", "Brumesse: health check failed: a\n", T0 + 10)
        self.look(T0 + 20)
        self.write("manager", "Brumesse: health check failed: b\n", T0 + 500)
        self.look(T0 + 510)
        (p,) = self.patterns("manager").values()
        self.assertEqual((p["first"], p["last"], p["total"]), (T0 + 10, T0 + 500, 2))


class ReadingTest(LogCase):
    def test_nothing_is_counted_twice_or_lost(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n0.02.000.000 E srv bo", T0 + 2)
        self.look(T0 + 3)
        self.look(T0 + 4)
        self.write("llama", "om 2\n", T0 + 5)
        logbook._MINERS.clear()  # Brumesse restarted
        self.look(T0 + 6)
        self.assertEqual({t: p["total"] for t, p in self.patterns().items()}, {"srv boom <n>": 2})

    def test_a_failed_save_is_read_again(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n", T0 + 2)
        with mock.patch.object(store, "save", side_effect=OSError("disk full")), self.assertRaises(RuntimeError):
            self.look(T0 + 3)
        self.look(T0 + 4)
        self.assertEqual([p["total"] for p in self.patterns().values()], [1])

    def test_one_log_that_cant_be_read_doesnt_stop_the_others(self):
        self.look(T0)
        os.mkdir(self.logs["llama"])
        self.write("manager", "it failed\n", T0)
        with self.assertRaises(RuntimeError):
            self.look(T0 + 1)
        self.assertEqual(len(self.patterns("manager")), 1)

    def test_a_replaced_or_emptied_log_is_read_from_its_start(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n" * 3, T0)
        self.look(T0 + 1)
        self.write("llama", "0.01.000.000 E srv boom 1\n", T0 + 2, mode="w")
        self.look(T0 + 3)
        other = self.logs["llama"] + ".new"
        with open(other, "w") as f:
            f.write("0.01.000.000 E srv boom 1\n" * 9)
        os.replace(other, self.logs["llama"])
        self.look(T0 + 5)
        self.assertEqual([p["total"] for p in self.patterns().values()], [13])

    def test_a_backlog_is_read_in_parts(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n" * 100, T0)
        with mock.patch.object(logbook, "CHUNK", 1000):
            self.assertTrue(self.look(T0))
            for _ in range(5):
                more = self.look(T0)
        self.assertFalse(more)
        self.assertEqual([p["total"] for p in self.patterns().values()], [100])

    def test_a_big_llama_log_is_moved_away_and_reading_goes_on(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n" * 100, T0)
        with mock.patch.object(logbook, "MAX_LOG", 1000):
            self.look(T0)
        self.assertEqual(os.path.getsize(self.logs["llama"]), 0)
        self.assertEqual(os.path.getsize(self.logs["llama"] + ".1"), 2600)
        self.write("llama", "0.02.000.000 E srv boom 1\n", T0 + 1)
        self.look(T0 + 2)
        self.assertEqual([p["total"] for p in self.patterns().values()], [101])

    def test_the_lines_kept_are_limited_but_not_the_counts(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom 1\n" * 400, T0)
        self.look(T0)
        (p,) = self.patterns().values()
        self.assertEqual((store.count_since(p["id"], T0 - HOUR), len(store.events(p["id"], 999))), (400, store.EVENTS_PER_HOUR))

    def test_endless_different_lines_share_one_pattern(self):
        with mock.patch.object(logbook, "MAX_PATTERNS", 5):
            miner = logbook.Miner()
            names = ["".join(chr(97 + (i // 26 ** k) % 26) for k in range(3)) for i in range(50)]
            for n in names:
                miner.find("E", "%s %s %s" % (n, n[::-1], n * 2))
        self.assertEqual(sum(len(b) for b in miner.buckets.values()), 6)

    def test_old_history_goes_but_a_known_cause_stays(self):
        self.look(T0)
        self.write("llama", "0.01.000.000 E srv boom\n0.01.000.000 E other thing went down here\n", T0)
        self.look(T0)
        for r in self.reports():
            store.explain(r["id"], "model", "engine", "because")
        store.mark(self.reports()[0]["id"], "right")
        with store._db() as conn:
            conn.execute("DELETE FROM reports")
        store.forget_old(T0 + 91 * DAY)
        self.assertEqual([p["cause"] for p in self.patterns().values()], ["because"])
        self.assertEqual(store.events(1) + store.events(2), [])


class CheckTest(LogCase):
    def errors(self, t, n=1, text="E srv boom", source="llama"):
        self.write(source, ("0.01.000.000 %s\n" % text) * n, t)
        self.look(t)

    def kinds(self):
        return [r["kind"] for r in self.reports()][::-1]

    def test_what_a_log_already_held_is_not_news(self):
        self.errors(T0, 2)
        self.assertEqual(self.kinds(), [])
        self.errors(T0 + 60, 1)  # the third in 24 hours, though, keeps coming back
        self.assertEqual(self.kinds(), ["repeat"])

    def test_a_new_error_gets_one_report_however_often_it_comes(self):
        self.look(T0)
        for i in range(6):
            self.errors(T0 + i * 600)
        self.assertEqual(self.kinds(), ["new"])

    def test_an_ordinary_line_or_a_harmless_warning_gets_none(self):
        self.look(T0)
        self.errors(T0, 50, "I slot whatever")
        self.errors(T0, 50, "W srv stop: cancel task, id_task = 3")
        self.assertEqual(self.kinds(), [])

    def test_a_burst_is_measured_against_what_is_usual(self):
        self.errors(T0, 1, "W srv slow")
        for h in range(1, 40):
            self.errors(T0 + h * HOUR, 1, "W srv slow")
        self.errors(T0 + 40 * HOUR, 4, "W srv slow")
        self.assertEqual(self.kinds(), [])
        self.errors(T0 + 40 * HOUR + 60, 4, "W srv slow")
        self.assertEqual(self.kinds(), ["burst"])
        self.assertIn("8 times this hour", self.reports()[0]["why"])

    def test_right_ends_it_and_wrong_lets_it_come_back(self):
        self.look(T0)
        self.errors(T0, 3)
        (r,) = self.reports()
        store.explain(r["id"], "model", "engine", "It ran into a wall.")
        store.mark(r["id"], "right")
        self.errors(T0 + 2 * DAY, 5)
        self.assertEqual(len(self.reports()), 1)
        store.mark(r["id"], "wrong")
        self.assertIsNone(store.pattern(r["pattern"])["cause"])
        self.errors(T0 + 4 * DAY, 5)
        self.assertEqual(self.kinds(), ["new", "repeat"])

    def test_when_plain_code_was_wrong_the_model_may_try(self):
        self.look(T0)
        self.errors(T0, 3, "E connection refused")
        (r,) = self.reports()
        self.assertEqual(r["made_by"], "rules")
        store.mark(r["id"], "wrong")
        self.errors(T0 + 2 * DAY, 3, "E connection refused")
        self.assertEqual(self.reports()[0]["made_by"], "")

    def test_a_flood_of_new_errors_stops_at_a_limit(self):
        self.look(T0)
        words = ["%s%s" % (a, b) for a in "abcdefgh" for b in "abcdefgh"]
        self.write("llama", "".join("0.01.000.000 E %s went %s\n" % (w, w * 2) for w in words), T0)
        self.look(T0)
        self.assertEqual(len(store.reports(["llama"], 999)), logbook.REPORTS_A_DAY)

    def test_the_chance_is_poissons(self):
        self.assertAlmostEqual(logbook.chance(5, 1.0), 0.00366, places=5)
        self.assertEqual(logbook.chance(0, 1.0), 1.0)
        self.assertEqual(logbook.chance(3, 5000.0), 1.0)


class PageTest(LogCase):
    def setUp(self):
        super().setUp()
        self.look(T0)
        now = time.time()
        self.write("llama", "0.01.000.000 E <img src=x> boom\n", now)
        self.write("gateway", "private thing failed\n", now)
        self.look(now)
        self.ids = {r["source"]: r["id"] for r in self.reports()}

    def panel(self, name, remote=False):
        return registry.panel_data(name, {"logbook_enabled": True}, remote)[1]

    def test_every_panel_answers(self):
        with mock.patch.object(logbook_page.clients, "endpoints", return_value=[]):
            for p in [p for p in registry.PANELS if p.page == "logbook"]:
                registry.panel_data(p.id, {"logbook_enabled": True}, False)

    def test_a_linked_machine_sees_only_the_logs_it_may_read(self):
        for name in ("reports", "notable", "logs-read"):
            self.assertIn("ivate thing" if name != "logs-read" else "Hermes gateway", str(self.panel(name)))
            self.assertNotIn("ivate thing" if name != "logs-read" else "Hermes gateway", str(self.panel(name, True)))
        page = next(p for p in registry.manifest(True, "box", "1")["pages"] if p["id"] == "logbook")
        self.assertEqual([p["id"] for p in page["panels"]], ["reports", "notable", "logs-read"])

    def test_marking(self):
        log, rid = [], str(self.ids["llama"])
        with self.assertRaises(RuntimeError):  # nothing to judge yet
            logbook_page.right(log.append, rid)
        self.assertEqual(self.panel("reports")["rows"][0]["buttons"], [])
        store.explain(int(rid), "model", "engine", "A wall.", "watch", "low", [1], "qwen", 9)
        self.assertEqual(self.panel("logbook-new")["items"][0]["title"], "1 report to mark right or wrong")
        logbook_page.right(log.append, rid)
        self.assertIsNone(self.panel("logbook-new"))
        row = next(r for r in self.panel("reports")["rows"] if r["cells"]["what"] == "A wall.")
        self.assertEqual([b["do"] for b in row["buttons"]], ["report:wrong"])
        for bad in ("0", "x", "1\n", ""):
            self.assertFalse(registry.ACTIONS["report:right"].check_arg(bad))

    def test_the_trial_needs_enough_marked_reports_and_enough_right_ones(self):
        for right, wrong, says in ((5, 0, "5 of 20 marked"), (16, 4, "passed"), (15, 5, "below 80%")):
            self.assertIn(says, logbook_page.trial({"model": {"right": right, "wrong": wrong}, "rules": {}})[0])

    def test_categories_can_be_renamed_and_merged_but_not_the_fixed_ones(self):
        store.add_category("odd things")
        store.explain(self.ids["llama"], "model", "odd things", "x")
        self.assertIn("Renamed", logbook_page._save_category({"old": "odd things", "new": "Strange  Things"}))
        self.assertIn("Merged", logbook_page._save_category({"old": "strange things", "new": "engine"}))
        self.assertEqual(store.report(self.ids["llama"])["category"], "engine")
        self.assertEqual([c for c in store.categories() if c["added"]], [])
        for bad in ({"old": "engine", "new": "x y z"}, {"old": None, "new": "abc"}):
            with self.assertRaises(ValueError):
                logbook_page._save_category(bad)

    def test_the_settings_form_checks_its_values(self):
        for bad in ({"reports_enabled": "yes"}, {"reports_endpoint": "http://x"}, {"reports_endpoint": 3}):
            with self.assertRaises(ValueError):
                logbook_page._save_settings(bad)
        logbook_page._save_settings({"reports_enabled": True, "reports_endpoint": "local-llamacpp", "other": 1})
        s = logbook.settings()
        self.assertEqual((s["reports_enabled"], s["reports_endpoint"]), (True, "local-llamacpp"))


if __name__ == "__main__":
    unittest.main()
