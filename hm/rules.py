"""Simple rules: when a reading stays past a limit for some minutes, do one thing from a fixed list.

A rule is data in the settings, never a command: {id, when, value, minutes, do, on}. It acts once,
and again only after the reading was back to normal."""
import re
import secrets

from . import alerts, health_store, llama, ollama
from .config import settings, settings_lock, update_settings
from .jobs import JOB
from .registry import ARG_NAMES, ARG_RULES, action

ARG_RULES["rule"] = re.compile(r"^[0-9a-f]{6}$")
ARG_NAMES["rule"] = "rule"
MAX_RULES = 20


class When(object):
    def __init__(self, label, unit, lo, hi, margin, above=True):
        self.label, self.unit, self.lo, self.hi, self.margin, self.above = label, unit, lo, hi, margin, above


WHEN = {
    "temp": When("the temperature is above", "°C", 40, 120, 3),
    "mem": When("memory in use is above", "%", 10, 100, 5),
    "swap": When("swap is above", "GB", 1, 512, 1),
    "disk": When("free disk space is below", "GB", 1, 10000, 2, above=False),
}


def _ollama_holds_a_model(s):
    return bool(ollama.server_pid() and ollama.loaded(s))


def _stop_models(log):
    if llama.procs():
        llama.stop(log)
    if ollama.server_pid():
        ollama.unload_models(log)


# do -> (label, is there anything to do now?, what to run)
DO = {
    "notify": ("only tell me", None, None),
    "stop_models": ("stop every running model", lambda s: bool(llama.procs()) or _ollama_holds_a_model(s), _stop_models),
    "stop_llama": ("stop llama.cpp", lambda s: bool(llama.procs()), lambda log: llama.stop(log)),
    "unload_ollama": ("unload Ollama's models", _ollama_holds_a_model, lambda log: ollama.unload_models(log)),
}


def clean(r):
    """A rule with checked values, or ValueError."""
    if not isinstance(r, dict) or r.get("when") not in WHEN or r.get("do") not in DO:
        raise ValueError("pick a condition and an action from the lists")
    w, out = WHEN[r["when"]], {"when": r["when"], "do": r["do"], "on": bool(r.get("on", True))}
    for k, name, lo, hi in (("value", "Limit", w.lo, w.hi), ("minutes", "Minutes", 0, 1440)):
        v = r.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError("%s: expected a number from %d to %d" % (name, lo, hi))
        out[k] = int(v)
    out["id"] = r["id"] if ARG_RULES["rule"].fullmatch(str(r.get("id") or "")) else secrets.token_hex(3)
    return out


def load(s):
    """The rules in the settings. One that someone edited by hand into nonsense is left out."""
    out = []
    for r in s.get("rules") or []:
        try:
            out.append(clean(r))
        except ValueError:
            continue
    return out


def condition(r):
    w = WHEN[r["when"]]
    return "%s %d %s%s" % (w.label, r["value"], w.unit, " for %d min" % r["minutes"] if r["minutes"] else "")


def text(r):
    return "When %s: %s" % (condition(r), DO[r["do"]][0])


# ---------------------------------------------------------------- changing them

def add(values):
    r = clean(dict(values, id=None, on=True))
    with settings_lock():
        rules = load(settings())
        if len(rules) >= MAX_RULES:
            raise ValueError("%d rules is the most; remove one first" % MAX_RULES)
        update_settings(rules=rules + [r])
    return r


def _change(rule_id, fn):
    with settings_lock():
        rules = load(settings())
        r = next((r for r in rules if r["id"] == rule_id), None)
        if not r:
            raise RuntimeError("That rule is gone.")
        update_settings(rules=fn(rules, r))
    return r


@action("rule:toggle", scope="system", arg="rule", label="Turn rule on or off")
def toggle(log, rule_id):
    r = _change(rule_id, lambda rules, r: [dict(x, on=not x["on"]) if x is r else x for x in rules])
    log("%s. Now %s." % (text(r), "off" if r["on"] else "on"))


@action("rule:remove", scope="system", arg="rule", label="Remove rule")
def remove(log, rule_id):
    log("Removed: %s." % text(_change(rule_id, lambda rules, r: [x for x in rules if x is not r])))


# ---------------------------------------------------------------- following them

_FOLLOW = {}  # rule id -> {"rule", "level", "done"}


def tick(s, readings, now):
    """readings: {"temp", "mem", "swap", "disk"}, None for what this machine can't tell."""
    rules = [r for r in load(s) if r["on"]]
    ids = {r["id"] for r in rules}
    for gone in [i for i in _FOLLOW if i not in ids]:
        del _FOLLOW[gone]
    for a in health_store.open_alerts(dismissed=True):
        if a["key"].startswith("rule:") and a["key"][5:] not in ids:
            alerts.end(a["key"])
    for r in rules:
        f = _FOLLOW.setdefault(r["id"], {"level": alerts.Level(), "done": False})
        w = WHEN[r["when"]]
        state = f["level"].update(readings.get(r["when"]), r["value"], r["minutes"] * 60, w.margin, now, w.above)
        if state == "normal":
            f["done"] = False
            alerts.end("rule:" + r["id"])
        elif state == "high" and not f["done"]:
            f["done"] = _act(r, s)


def _act(r, s):
    """True when the rule has done its part. Not while there is nothing to stop yet, or while
    another action runs: then the next look tries again."""
    key, title = "rule:" + r["id"], "Your rule: " + condition(r)
    label, needed, fn = DO[r["do"]]
    if fn is None:
        alerts.begin(key, title, "You asked to be told.")
        return True
    if not needed(s):
        return False

    def run(log):
        log(text(r) + ".")
        try:
            fn(log)
        except Exception as e:
            alerts.begin(key, title, "Brumesse could not %s: %s" % (label, e), level="bad")
            raise
        alerts.begin(key, title, "Done: %s. Start them again when you're ready." % label)
    if JOB.start("rule: %s" % label, run):
        return True
    alerts.begin(key, title, "Next: %s, as soon as this finishes: %s." % (label, JOB.name))
    return False
