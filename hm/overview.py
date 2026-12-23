"""The Overview page as panels: engine cards, alerts, memory, stay awake, startup and processes.

Everything here is data for the generic renderers (ui/js/panels/); the same page works for a
linked machine, which simply doesn't send the panels marked remote=False.
"""
from . import health, lifecycle, processes, status, watchdog
from .platform import P
from .registry import action, page, panel

page("overview", "Overview", "grid", 10)

action("proc:stop", scope="system", arg="pid", label="Stop process")(
    lambda log, pid: processes.stop_unit(log, int(pid), force=False))
action("proc:kill", scope="system", arg="pid", label="Force kill process")(
    lambda log, pid: processes.stop_unit(log, int(pid), force=True))


def _gb(mb):
    return "%.1f GB" % (mb / 1024.0)


@panel("overview", "engines", "cards", "", 10, refresh=2)
def engines(s, remote):
    items = []
    for c in status.recent(remote)["cards"]:
        labels = dict({"start": "Start", "stop": "Stop"}, **(c.get("action_labels") or {}))
        if c.get("missing"):
            buttons = [{"page": "settings", "label": "Set path"}] if c["key"] == "llama" else []
        elif c["running"]:
            buttons = [{"action": "restart:" + c["key"], "label": "Restart", "icon": "restart"},
                       {"action": "stop:" + c["key"], "label": labels["stop"], "icon": "stop"}]
        else:
            buttons = [{"action": "start:" + c["key"], "label": labels["start"], "icon": "play", "primary": True}]
        items.append({"title": c["label"], "icon": c["icon"], "on": bool(c["running"]), "busy": bool(c.get("busy")),
                      "detail": c.get("detail") or "", "buttons": buttons})
    return {"items": items}


@panel("overview", "alerts", "actions", "", 20, refresh=2)
def alerts(s, remote):
    st, items = status.recent(remote), health.alert_items(remote)
    if st["engine_conflict"]:
        items.append({"title": "Two engines hold a model", "text": st["engine_conflict"], "tone": "warn",
                      "buttons": [{"action": "stop:llama", "label": "Stop llama.cpp"},
                                  {"action": "stop:model", "label": "Unload Ollama models"}]})
    f = st["foreign_ollama"]
    if f:
        items.append({"title": "Another Ollama server is in the way", "tone": "warn",
                      "text": f["message"] if f["takes_api"] else
                      "Another Ollama server (pid %s) also listens on %s. Hermes still reaches the managed one."
                      % (f["pid"], f["address"])})
    if st.get("drift"):
        buttons = [{"action": "apply", "label": "Apply settings", "primary": True}]
        if any(d["where"] == "gpu" for d in st["drift"]):
            buttons.append({"action": "gpu", "label": "Set GPU limit (asks for password)"})
        items.append({"title": "Not in sync with your settings", "tone": "warn", "buttons": buttons,
                      "lines": ["%s is %s, settings say %s (%s)" % (d["key"], d["have"] or "unset", d["want"], d["where"])
                                for d in st["drift"]]})
    return {"items": items} if items else None


@panel("overview", "memory", "meter", "Memory", 30, refresh=2)
def memory(s, remote):
    st = status.recent(remote)
    m = st["memory"]
    used = None if m["free_percent"] is None else 100 - m["free_percent"]
    stats = [{"label": "RAM", "value": _gb(m["total_mb"])},
             {"label": "Swap", "value": "–" if m["swap_used_mb"] is None else _gb(m["swap_used_mb"])}]
    if "gpu_limit" in st.get("features", []):
        stats.append({"label": "GPU limit", "value": _gb(m["gpu_limit_mb"]) if m.get("gpu_limit_mb") else "default"})
    tags = [{"text": "%s · %s" % (x["name"], _gb(x["size_mb"]))} for x in st["loaded"]]
    if st["llama"]["running"]:
        tags.append({"text": st["llama"].get("alias") or st["llama"].get("model_file") or "llama-server",
                     "icon": "chip", "accent": True})
    return {"value": used, "label": "" if used is None else "%d%% in use" % used, "hot": bool(used and used > 85),
            "stats": stats, "tags": tags, "empty": "No model in memory",
            "note": "Ollama listens on all network interfaces, so devices on your network can use it."
            if st["network_exposed"] else ""}


@panel("overview", "awake", "actions", "Stay awake", 40, remote=False, refresh=5, needs="stay_awake")
def awake(s, remote):
    a = P.awake_state()
    power = "on AC power" if a["ac_power"] else "on battery (%s%%)" % a["battery"] if a.get("battery") is not None else "on battery"
    if a["on"]:
        text = "The screen still turns off. Stays on after a restart until you turn it off. Currently %s.%s" % (
            power, "" if a["ac_power"] else " Plug it in.")
    else:
        text = "Keeps the models and Hermes reachable with the lid closed. Asks for your password. Currently %s." % power
    return {"items": [{"title": "On: keeps running with the lid closed" if a["on"] else "Off: normal sleep",
                       "on": a["on"], "text": text,
                       "buttons": [{"action": "awake:off" if a["on"] else "awake:on", "icon": "sun",
                                    "label": "Turn off" if a["on"] else "Turn on", "primary": not a["on"]}]}]}


@panel("overview", "startup", "stats", "Startup and watchdog", 50, remote=False, refresh=5)
def startup(s, remote):
    login = lifecycle.login_state()
    if login.get("supported") is False:
        at_login = {"value": "not available here"}
    else:
        at_login = {"value": "on" if login["enabled"] else "off", "tone": "ok" if login["enabled"] else ""}
    watched = [w for w in watchdog.status(s) if w["tone"]]
    trouble = [w for w in watched if w["tone"] != "ok"]
    if not s.get("watchdog"):
        dog = {"value": "off"}
    elif trouble:
        dog = {"value": "%s: %s" % (trouble[0]["label"], trouble[0]["state"]), "tone": trouble[0]["tone"]}
    elif watched:
        dog = {"value": "watching " + ", ".join(w["label"] for w in watched), "tone": "ok"}
    else:
        dog = {"value": "on, nothing to watch yet"}
    restarts = sum(w["restarts"] for w in watched)
    if restarts:
        dog["hint"] = "%d restart%s in the last 24 hours" % (restarts, "s" if restarts > 1 else "")
    return {"items": [dict(at_login, label="Open at login"),
                      {"label": "At launch", "value": "runs Start all (%s)" % ", ".join(s.get("start_all") or [])
                       if s.get("start_all_on_launch") else "nothing"},
                      dict(dog, label="Watchdog")],
            "link": {"page": "settings", "label": "Change"}}


@panel("overview", "processes", "table", "Processes", 60, remote=False, refresh=3)
def process_table(s, remote):
    rows = []
    for u in processes.list_units(s):
        tags = ([{"text": "Hermes uses this", "accent": True}] if u["serves_hermes"] else []) + \
               ([{"text": "this app"}] if u["protected"] else [])
        sub = ["└ %d %s" % (m["pid"], m["label"]) for m in u["members"][1:]] + ([" · ".join(u["notes"])] if u["notes"] else [])
        buttons = [] if u["protected"] else [
            {"do": "proc:stop", "arg": str(u["id"]), "label": "Stop", "confirm": "Confirm stop"},
            {"do": "proc:kill", "arg": str(u["id"]), "label": "Force kill", "confirm": "Confirm force kill", "danger": True}]
        rows.append({"cells": {"name": u["title"], "pid": str(u["id"]), "up": u["uptime"], "mem": "%d MB" % u["mem_mb"],
                               "ports": ", ".join(u["ports"]) or "–"},
                     "tags": tags, "sub": sub, "buttons": buttons})
    return {"hint": "Everything related to Ollama, llama.cpp and Hermes. Stop and Force kill ask you to click twice.",
            "columns": [{"key": "name", "label": "Process"}, {"key": "pid", "label": "pid", "mono": True},
                        {"key": "up", "label": "Up"}, {"key": "mem", "label": "Memory"},
                        {"key": "ports", "label": "Ports", "mono": True}],
            "rows": rows, "empty": "Nothing related is running."}
