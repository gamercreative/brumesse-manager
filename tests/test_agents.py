"""The Agents panel, and the three alerts about agents: no model, a job that may be stuck, and what a
linked machine reports."""
import contextlib
import json
import os
import tempfile
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import agents, alerts, chat_store, config, health, health_store, llama, paths, registry, remote, server, supervise
from tests.fakes import patched_platform, temp_config
from tests.test_health import Notifying
from tests.test_links import LinkCase

T0 = 1800000000
PRO = "http://192.168.1.125:8080/v1"
HERE = "http://127.0.0.1:11434/v1"


class Stand(agents.Agent):
    icon = "chat"

    def __init__(self, name, label, url=PRO, running=None):
        self.name, self.label, self.url, self.up = name, label, url, running

    def installed(self):
        return True

    def model(self):
        return self.url, "qwen4"

    def running(self):
        return self.up


class AgentCase(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        d = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.p = Notifying(d)
        self.hermes, self.qwen = Stand("hermes", "Hermes", running=True), Stand("qwen", "Qwen Code")
        self.answer, self.asked, self.t = "ok", [], T0
        for name in ("HEALTH_DB", "CHAT_DB", "REMOTE_PATH", "SERVICES_STATE", "LLAMA_STATE"):
            self.stack.enter_context(mock.patch.object(paths, name, os.path.join(d, name.lower())))
        for cm in (patched_platform(self.p), temp_config({"defaults": {"chat_enabled": True}, "machines": {}}),
                   mock.patch.object(agents, "AGENTS", [self.hermes, self.qwen]),
                   mock.patch.object(agents, "ask", self.ask),
                   mock.patch.multiple(agents, _ANSWERS={}, _SILENCE={}, _WAITED={})):
            self.stack.enter_context(cm)

    def ask(self, url):
        self.asked.append(url)
        return self.answer

    def ticks(self, seconds):
        for _ in range(0, seconds, 30):
            self.t += 30
            agents.tick(self.t)

    def open(self):
        return [a["title"] for a in health_store.open_alerts()]

    def lines(self, remote_view=False):
        return {i["title"]: i for i in registry.panel_data("agents", config.settings(), remote_view)[1]["items"]}

    def job(self, agent="qwen", prompt="secret plan"):
        chat = chat_store.create_chat(agent, None, "")
        chat_store.add_turn(chat["id"], prompt, prompt + agent)
        with mock.patch("time.time", return_value=self.t):
            return chat_store.claim_next_turn()


class PanelTest(AgentCase):
    def test_shows_what_each_does_and_whether_its_model_answers(self):
        self.ticks(30)
        self.assertEqual(self.lines()["Hermes"]["detail"], "ready · qwen4 at 192.168.1.125:8080 answers")
        self.answer = "silent"
        self.ticks(30)
        line = self.lines()["Hermes"]
        self.assertEqual((line["on"], line["detail"]), (False, "ready · qwen4 at 192.168.1.125:8080 doesn't answer"))

    def test_a_job_that_waits_for_your_answer_needs_you(self):
        _, turn = self.job("hermes")
        self.assertEqual((self.lines()["Hermes"]["busy"], self.lines()["Hermes"]["needs"]), (True, False))
        chat_store.set_turn_approval(turn["id"], {"request_id": "r", "execution_generation": 1})
        line = self.lines()["Hermes"]
        self.assertIn("waits for your answer", line["detail"])
        self.assertEqual((line["needs"], self.lines()["Qwen Code"]["needs"]), (True, False))

    def test_no_chat_title_and_no_password_in_it(self):
        self.qwen.url = "http://me:hunter2@192.168.1.125:8080/v1"
        self.job()
        self.ticks(30)
        text = json.dumps(self.lines(remote_view=True))
        self.assertIn("working for", text)
        self.assertNotIn("secret plan", text)
        self.assertNotIn("hunter2", text)

    def test_only_this_network_is_asked(self):
        for url, ours in ((PRO, True), (HERE, True), ("http://pro.local:8080/v1", True), ("http://[::1]:1/v1", True),
                          ("https://api.example.com/v1", False), ("http://8.8.8.8/v1", False), ("", False), ("http://[x", False)):
            self.assertEqual(agents.is_ours(url), ours, url)
        self.hermes.url = self.qwen.url = "https://api.example.com/v1"
        self.answer = "silent"
        self.ticks(600)
        self.assertEqual((self.asked, self.open()), ([], []))
        self.assertIn("not checked", self.lines()["Hermes"]["detail"])

    def test_the_real_agents_read_their_own_settings(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, qwen = os.path.join(d, "config.yaml"), os.path.join(d, "settings.json")
            with open(cfg, "w") as f:
                f.write("model:\n  default: qwen4\n  base_url: %s\n" % PRO)
            with open(qwen, "w") as f:
                json.dump({"model": {"name": "small", "baseUrl": HERE}}, f)
            with mock.patch.object(paths, "HERMES_CFG", cfg), mock.patch.object(paths, "QWEN_SETTINGS", qwen):
                self.assertEqual(agents.Hermes().model(), (PRO, "qwen4"))
                self.assertEqual(agents.Qwen().model(), (HERE, "small"))
            with mock.patch.object(paths, "HERMES_CFG", cfg + "x"), mock.patch.object(paths, "QWEN_SETTINGS", qwen + "x"):
                self.assertEqual((agents.Hermes().model(), agents.Qwen().model()), (("", ""), ("", "")))


class NoModelTest(AgentCase):
    def test_one_alert_that_ends_by_itself(self):
        self.answer = "silent"
        self.ticks(150)
        self.assertEqual(self.open(), [])
        self.ticks(600)
        self.assertEqual(self.open(), ["Hermes has no model"])
        self.answer = "ok"
        self.ticks(30)
        self.assertEqual(self.open(), [])
        self.assertEqual(self.p.sent, ["Hermes has no model"])

    def test_loading_is_not_silence(self):
        self.answer = "loading"
        self.ticks(900)
        self.assertEqual(self.open(), [])

    def test_an_agent_that_rests_is_no_reason(self):
        self.hermes.up, self.answer = False, "silent"
        self.ticks(600)
        self.assertEqual(self.open(), [])
        self.job()  # now Qwen Code needs it
        self.ticks(60)
        self.assertEqual(self.open(), ["Qwen Code has no model"])

    def test_what_you_stopped_here_is_no_news(self):
        self.hermes.url, self.answer = HERE, "silent"
        supervise.save("ollama", want=False, stopped=T0)
        self.ticks(600)
        self.assertEqual(self.open(), [])
        supervise.save("ollama", want=True)
        self.ticks(60)
        self.assertEqual(self.open(), ["Hermes has no model"])

    def test_the_watchdog_already_said_it_gave_up(self):
        self.hermes.url, self.answer = "http://127.0.0.1:8080/v1", "silent"
        llama.save_state(want=False, gave_up=True)
        self.ticks(600)
        self.assertEqual(self.open(), [])

    def test_another_server_on_this_machine_is_not_an_engine_you_stopped(self):
        self.hermes.url, self.answer = "http://127.0.0.1:9/v1", "silent"
        llama.save_state(want=False, stopped=T0, preset="big")
        supervise.save("ollama", want=False, stopped=T0)
        self.ticks(600)
        self.assertEqual(self.open(), ["Hermes has no model"])
        config.update_settings(llama_presets={"big": {"port": 9}})
        self.ticks(30)
        self.assertEqual(self.open(), [])

    def test_a_restart_of_brumesse_keeps_the_open_alert(self):
        self.answer = "silent"
        self.ticks(300)
        with mock.patch.multiple(agents, _ANSWERS={}, _SILENCE={}):
            self.ticks(300)
        self.assertEqual((self.open(), len(self.p.sent)), (["Hermes has no model"], 1))


class StuckTest(AgentCase):
    def test_a_silent_job_alerts_once_and_a_sign_of_life_ends_it(self):
        chat, turn = self.job()
        chat_store.add_turn(chat["id"], "next", "next")
        self.ticks(19 * 60)
        self.assertEqual(self.open(), [])
        self.ticks(120)
        self.assertEqual(self.open(), ["A Qwen Code job may be stuck"])
        text = health_store.open_alerts()[0]["text"]
        self.assertIn("1 more waits behind it", text)
        self.assertNotIn("secret plan", text)
        with mock.patch("time.time", return_value=self.t):
            chat_store.add_event(chat["id"], turn["id"], "text", "still here")
        self.ticks(30)
        self.assertEqual((self.open(), len(self.p.sent)), ([], 1))
        self.assertEqual(chat_store.get_turn(turn["id"])["status"], "running")  # she only tells

    def test_waiting_for_you_is_not_stuck(self):
        _, turn = self.job("hermes")
        chat_store.set_turn_approval(turn["id"], {"request_id": "r", "execution_generation": 1})
        self.ticks(50 * 60)
        self.assertEqual(self.open(), [])
        chat_store.set_turn_approval(turn["id"], None)  # answered: the time starts now
        self.ticks(15 * 60)
        self.assertEqual(self.open(), [])
        self.ticks(10 * 60)
        self.assertEqual(self.open(), ["A Hermes job may be stuck"])

    def test_ends_with_the_job_and_can_be_switched_off(self):
        _, turn = self.job()
        self.ticks(30 * 60)
        self.assertEqual(len(self.open()), 1)
        chat_store.finish_turn(turn["id"], "stopped")
        self.ticks(30)
        self.assertEqual(self.open(), [])
        self.job(prompt="another")
        registry.save_form("alert-settings", {"alert_job_minutes": 0})
        self.ticks(60 * 60)
        self.assertEqual(self.open(), [])

    def test_no_chat_no_file(self):
        self.ticks(60)
        self.assertFalse(os.path.exists(paths.CHAT_DB))


class LinkedAlertTest(AgentCase):
    def setUp(self):
        super().setUp()
        self.their, self.code = [{"id": 7, "level": "bad", "title": "llama.cpp needs you", "text": "Restarted 3 times"}], 200
        self.stack.enter_context(mock.patch.object(remote, "links", lambda: self.links))
        self.stack.enter_context(mock.patch.object(remote, "proxy", self.proxy))
        self.links = [{"id": "pro", "name": "Pro"}]

    def proxy(self, link_id, method, path, body=None, timeout=20):
        return self.code, json.dumps({"alerts": self.their}).encode(), "application/json"

    def test_reaches_you_here_once_and_ends_there(self):
        self.ticks(120)
        self.assertEqual((self.open(), self.p.sent), (["Pro: llama.cpp needs you"], ["Pro: llama.cpp needs you"]))
        self.code = 502  # asleep: nothing is known, so nothing changes
        self.ticks(120)
        self.assertEqual(len(self.open()), 1)
        self.code, self.their = 200, []
        self.ticks(30)
        self.assertEqual(self.open(), [])

    def test_unlinking_ends_it(self):
        self.ticks(30)
        self.links = []
        self.ticks(30)
        self.assertEqual(self.open(), [])

    def test_is_not_sent_on_to_a_linked_machine(self):
        self.ticks(30)
        alerts.begin("hot", "This machine is hot", "Now")
        self.assertEqual([a["title"] for a in alerts.active(remote=True)], ["This machine is hot"])
        self.assertEqual([i["title"] for i in health.alert_items(True)], ["This machine is hot"])
        self.assertEqual(len(alerts.active()), 2)

    def test_strange_answers_change_nothing(self):
        self.ticks(30)
        for their in ("x", None, {"id": 7}):
            self.their = their
            self.ticks(30)
            self.assertEqual(len(self.open()), 1, their)
        self.their = [None, {"id": "7"}, {"id": 7, "title": None, "text": 5}]
        self.ticks(30)
        self.assertEqual(len(self.open()), 1)


class RealLinkTest(LinkCase):
    """Over a real encrypted link: the alert of one machine as another one reads it."""

    def test_the_status_of_a_linked_machine_carries_its_alerts(self):
        link = self.pair("Pro", ("view",))
        self.save(links=[link], devices=remote._load()["devices"])
        found = {"alerts": [{"id": 3, "level": "warn", "title": "Hot", "text": "x"}], "chat_turns": [], "caps": []}
        with mock.patch.object(server, "status", return_value=found):
            self.assertEqual(agents._their_alerts(link), found["alerts"])


class LoopTest(AgentCase):
    def test_one_failing_look_does_not_hold_up_the_others(self):
        self.job()
        with mock.patch.object(agents, "check_models", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                agents.tick(T0 + 3600)
        self.assertEqual(self.open(), ["A Qwen Code job may be stuck"])


if __name__ == "__main__":
    unittest.main()
