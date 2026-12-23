"""The Health page, and the loop behind it: every SAMPLE_EVERY seconds read the temperatures, memory
and disk, keep them for a week, and let the alerts and the rules look at them."""
import os
import shutil
import sys
import threading
import time

from . import alerts, paths, rules, sensors, watchdog
from . import health_store as store
from .config import settings, settings_lock, update_settings
from .platform import P
from .registry import page, panel

SAMPLE_EVERY = 30
HOT_SECONDS = 300  # hotter than alert_temp for this long is an alert
HOT_MARGIN, DISK_MARGIN = 5, 2
DAY, WEEK = 86400, 7 * 86400

page("health", "Health", "thermo", 55)

_HOT, _DISK = alerts.Level(), alerts.Level()


def disk_free_gb(s):
    """Free space on the fullest disk that holds models or Brumesse's own files."""
    free = []
    for path in (os.path.expanduser(s.get("models_dir") or "~/models"), paths.OLLAMA_MODELS, paths.STATE_DIR):
        while path and not os.path.exists(path):  # not made yet: the disk it would be on
            parent = os.path.dirname(path)
            path = parent if parent != path else ""
        try:
            free.append(shutil.disk_usage(path).free / 1024.0 ** 3)
        except (OSError, ValueError):
            continue
    return min(free) if free else None


def readings(s):
    """What the machine says now; None for what it can't tell. swap and disk in GB."""
    t, m = sensors.read(), P.memory()
    cpu, gpu = sensors.hottest(t, "CPU"), sensors.hottest(t, "GPU")
    known = [c for c in (cpu, gpu) if c is not None]
    return {"cpu": cpu, "gpu": gpu, "temp": max(known) if known else None,
            "mem": None if m["free_percent"] is None else 100 - m["free_percent"],
            "swap": None if m["swap_used_mb"] is None else m["swap_used_mb"] / 1024.0,
            "disk": disk_free_gb(s)}


def tick(now=None):
    now = now or time.time()
    s = settings()
    r = readings(s)
    store.add_sample(r["cpu"], r["gpu"], r["mem"], None if r["swap"] is None else r["swap"] * 1024, now)
    _built_in(s, r, now)
    rules.tick(s, r, now)


def _built_in(s, r, now):
    limit = s.get("alert_temp")
    state = _HOT.update(r["temp"], limit, HOT_SECONDS, HOT_MARGIN, now) if limit else "normal"
    if state == "high":
        alerts.begin("hot", "This machine is hot", "Above %d °C for %d minutes, now %s. Give it air, or stop a model." % (
            limit, HOT_SECONDS // 60, "%d °C" % r["temp"] if r["temp"] is not None else "unknown"))
    elif state == "normal":
        alerts.end("hot")
    limit = s.get("alert_disk_gb")
    state = _DISK.update(r["disk"], limit, 0, DISK_MARGIN, now, above=False) if limit else "normal"
    if state == "high" and r["disk"] is not None:
        alerts.begin("disk", "The disk is nearly full", "%.1f GB left. Models page: delete one you don't use." % r["disk"])
    elif state == "normal":
        alerts.end("disk")


def start_background():
    def loop():
        failed = None
        while True:
            try:
                tick()
                failed = None
            except Exception as e:  # keep going, and say it once, not every 30 s
                if str(e) != failed:
                    failed = str(e)
                    print("Brumesse: health check failed: %s" % e, file=sys.stderr, flush=True)
            time.sleep(SAMPLE_EVERY)
    threading.Thread(target=loop, daemon=True).start()


# ---------------------------------------------------------------- the page

def alert_items(remote=False):
    return [{"title": a["title"], "text": a["text"], "tone": a["level"],
             "buttons": [{"do": "alert:dismiss", "arg": str(a["id"]), "label": "Dismiss"}]} for a in alerts.active(remote)]


@panel("health", "health-alerts", "actions", "", 10, refresh=5)
def open_alerts(s, remote):
    items = alert_items(remote)
    return {"items": items} if items else None


@panel("health", "watched", "table", "Watched services", 20, refresh=5)
def watched(s, remote):
    return {"hint": "Restarted when they crash or stop answering, once you started them from Brumesse.",
            "columns": [{"key": "name", "label": "Service"}, {"key": "restarts", "label": "Restarts, last 24 h"}],
            "rows": [{"cells": {"name": w["label"], "restarts": str(w["restarts"])},
                      "tags": [{"text": w["state"], "tone": w["tone"]}]} for w in watchdog.status(s)]}


def _chart(hours_list, columns, unit, **more):
    """Data for the chart panel (ui/js/panels/chart.js). columns: [(column, name, scale)]."""
    ranges = []
    for label, span, step in hours_list:
        end = (int(time.time()) // step + 1) * step
        rows = store.series(end - span, step)
        lines = [{"name": name, "values": [None if r[col] is None else round(r[col] * scale, 1) for r in rows]}
                 for col, name, scale in columns]
        ranges.append({"label": label, "from": end - span, "to": end, "step": step, "times": [r["t"] for r in rows],
                       "series": [l for l in lines if any(v is not None for v in l["values"])]})
    return dict({"unit": unit, "ranges": ranges, "empty": "The first readings arrive within a minute."}, **more)


LAST_DAY = [("24 hours", DAY, 300)]
BOTH = LAST_DAY + [("7 days", WEEK, 1800)]
TEMPS = [("cpu", "CPU", 1), ("gpu", "GPU", 1)]


def _temperature(ranges, s):
    error = sensors.read()["error"]
    if error and not any(r["cpu"] or r["gpu"] for r in store.series(time.time() - WEEK, WEEK)):
        return dict(_chart(ranges, TEMPS, "°C"), empty=error)
    return _chart(ranges, TEMPS, "°C", limit=s.get("alert_temp") or None, hint="Hottest sensor of each group.")


@panel("health", "temperature", "chart", "Temperature", 30, refresh=60)
def temperature(s, remote):
    return _temperature(BOTH, s)


@panel("overview", "temperature-day", "chart", "Temperature, last 24 hours", 35, refresh=60)
def temperature_day(s, remote):
    data = _temperature(LAST_DAY, s)
    return data if data["ranges"][0]["series"] else None  # nothing to show yet, or no sensors


@panel("health", "memory-history", "chart", "Memory in use", 40, refresh=60)
def memory_history(s, remote):
    return _chart(BOTH, [("mem", "Memory", 1)], "%", min=0, max=100)


@panel("health", "swap-history", "chart", "Swap", 50, refresh=60)
def swap_history(s, remote):
    return _chart(BOTH, [("swap", "Swap", 1 / 1024.0)], "GB", min=0,
                  hint="Memory that had to move to the disk. Models get slow when it grows.")


@panel("health", "sensors", "stats", "Sensors now", 55, refresh=5)
def sensors_now(s, remote):
    groups = sensors.read()["groups"]
    return {"items": [{"label": g["name"], "value": "%.0f °C" % g["max"],
                       "hint": "average %.0f °C, %d sensor%s" % (g["avg"], g["count"], "" if g["count"] == 1 else "s")}
                      for g in groups]} if groups else None


@panel("health", "rules", "table", "Rules", 60, refresh=5)
def rules_table(s, remote):
    return {"hint": "Each acts once, and again after the reading was back to normal.",
            "columns": [{"key": "rule", "label": "Rule"}], "empty": "No rules yet.",
            "rows": [{"cells": {"rule": rules.text(r)}, "tags": [] if r["on"] else [{"text": "off"}],
                      "buttons": [{"do": "rule:toggle", "arg": r["id"], "label": "Turn off" if r["on"] else "Turn on"},
                                  {"do": "rule:remove", "arg": r["id"], "label": "Remove", "confirm": "Confirm remove"}]}
                     for r in rules.load(s)]}


def _save_rule(values):
    return "Added. %s." % rules.text(rules.add(values))


@panel("health", "rule-new", "form", "", 65, remote=False, refresh=0, save=_save_rule)
def rule_form(s, remote):
    fields = [
        {"key": "when", "label": "When", "type": "select",
         "options": [{"value": k, "label": "%s (%s)" % (w.label.replace("the ", "").replace(" is ", " "), w.unit)} for k, w in rules.WHEN.items()]},
        {"key": "value", "label": "Limit", "type": "number", "min": 1},
        {"key": "minutes", "label": "For how many minutes", "type": "number", "min": 0, "max": 1440},
        {"key": "do", "label": "Do this", "type": "select",
         "options": [{"value": k, "label": d[0]} for k, d in rules.DO.items()],
         "hint": "Every rule also alerts you. Hermes loads an unloaded Ollama model again at its next message."}]
    return {"groups": [{"title": "Add a rule", "fields": fields}],
            "values": {"when": "temp", "value": 95, "minutes": 5, "do": "stop_models"},
            "buttons": [{"label": "Add rule", "primary": True, "icon": "plus"}]}


def _save_alerts(values):
    new = {}
    for key, name, lo, hi in (("alert_temp", "Temperature", 60, 120), ("alert_disk_gb", "Free disk space", 1, 1000),
                              ("alert_job_minutes", "Minutes without a sign of life", 5, 1440)):
        if key not in values:
            continue
        v = values[key]
        if v is None or v == 0:
            new[key] = 0  # off
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError("%s: expected a number from %d to %d, or 0 for off" % (name, lo, hi))
        else:
            new[key] = int(v)
    if "notify" in values:
        if not isinstance(values["notify"], bool):
            raise ValueError("Notifications: expected on or off")
        new["notify"] = values["notify"]
    with settings_lock():
        update_settings(**new)
    return "Saved."


@panel("health", "alert-settings", "form", "", 70, remote=False, refresh=0, save=_save_alerts)
def alert_form(s, remote):
    fields = [{"key": "alert_temp", "label": "Hotter than (°C) for 5 minutes", "type": "number", "min": 0, "max": 120,
               "hint": "CPU or GPU; 0 = no alert"},
              {"key": "alert_disk_gb", "label": "Free disk space below (GB)", "type": "number", "min": 0, "max": 1000,
               "hint": "0 = no alert"},
              {"key": "alert_job_minutes", "label": "Chat job silent for (minutes)", "type": "number", "min": 0, "max": 1440,
               "hint": "0 = no alert; a slow model needs more"}]
    if "notify" in P.features:
        fields.append({"key": "notify", "label": "Notifications", "type": "toggle",
                       "hint": "off: alerts show only in this window"})
    return {"groups": [{"title": "Alerts", "fields": fields}], "values": {f["key"]: s.get(f["key"]) for f in fields},
            "buttons": [{"label": "Save", "primary": True, "icon": "check"}]}


@panel("health", "notify-test", "actions", "", 75, remote=False, refresh=0, needs="notify")
def notify_test(s, remote):
    return {"items": [{"title": "Check that notifications reach you",
                       "buttons": [{"action": "notify:test", "label": "Send a test notification"}]}]}


def _when(t):
    return time.strftime("%b %d, %H:%M", time.localtime(t))


@panel("health", "alert-list", "table", "What happened", 80, refresh=10)
def alert_list(s, remote):
    def state(a):
        if a["level"] == "info":
            return []
        return [{"text": "over"}] if a["ended"] else [{"text": "open", "tone": a["level"]}]
    return {"columns": [{"key": "title", "label": "What"}, {"key": "when", "label": "When"}],
            "empty": "Nothing yet. Alerts and restarts are listed here.",
            "rows": [{"cells": {"title": a["title"], "when": _when(a["created"])}, "tags": state(a), "sub": [a["text"]]}
                     for a in store.alerts()]}
