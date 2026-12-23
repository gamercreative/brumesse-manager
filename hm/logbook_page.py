"""The Logbook page: what keeps coming back in the logs, the reports about it, and your verdict on each."""
import re
import time

from . import agents, clients, logbook, reports
from . import logbook_store as store
from .config import settings_lock, update_settings
from .registry import ARG_NAMES, ARG_RULES, action, page, panel

ARG_RULES["report"] = re.compile(r"^[1-9][0-9]{0,9}$")
ARG_NAMES["report"] = "report"

page("logbook", "Logbook", "logs", 88)

SOURCE_NAMES = {"llama": "llama.cpp", "ollama": "Ollama", "gateway": "Hermes gateway", "gateway-errors": "Hermes gateway errors",
                "hermes-errors": "Hermes errors", "desktop": "Hermes desktop", "manager": "Brumesse", "all": "All logs"}
KINDS = {"new": "new", "repeat": "keeps coming back", "burst": "more than usual", "daily": "the day"}


def _when(t):
    return time.strftime("%b %d, %H:%M", time.localtime(t))


def _short(text, most=160):
    return text if len(text) <= most else text[:most - 1] + "…"


# ---------------------------------------------------------------- reports

def _mark(log, report_id, verdict):
    if store.mark(report_id, verdict) is None:
        raise RuntimeError("That report is gone, or has no explanation yet.")


@action("report:right", scope="engine", arg="report", label="This report is right")
def right(log, report_id):
    _mark(log, report_id, "right")
    log("Marked right. This cause is now known, so the same line isn't reported again.")


@action("report:wrong", scope="engine", arg="report", label="This report is wrong")
def wrong(log, report_id):
    _mark(log, report_id, "wrong")
    log("Marked wrong. The model sees that next time.")


def _report_row(r):
    if r["made_by"]:
        title = r["cause"]
        by = "plain code" if r["made_by"] == "rules" else "%s in %d s%s" % (
            r["model"], r["seconds"] or 0, ", %s sure" % {"low": "not very", "medium": "fairly", "high": "very"}[r["sure"]]
            if r["sure"] else "")
        sub = [reports.SUGGESTIONS.get(r["suggestion"], ""), _short(r["example"] or "", 240), "Written by %s." % by]
    else:
        title = _short(r["example"] or "")
        sub = ["No explanation yet." if r["tries"] < reports.TRIES else "The model couldn't explain this one."]
    tags = [{"text": KINDS[r["kind"]]}] + ([{"text": r["category"], "accent": True}] if r["category"] else [])
    if r["verdict"]:
        tags.append({"text": r["verdict"], "tone": "ok" if r["verdict"] == "right" else "warn"})
    buttons = [{"do": "report:" + v, "arg": str(r["id"]), "label": label} for v, label in (("right", "Right"), ("wrong", "Wrong"))
               if r["made_by"] and r["verdict"] != v]
    return {"cells": {"what": title, "log": SOURCE_NAMES.get(r["source"], r["source"]), "when": _when(r["created"])},
            "tags": tags, "sub": [r["why"]] + [x for x in sub if x], "buttons": buttons}


@panel("logbook", "reports", "table", "Reports", 10, refresh=10)
def report_table(s, remote):
    names = logbook.sources(remote) + ([] if remote else ["all"])  # a day's summary can quote every log
    return {"hint": "Mark each one right or wrong. A line whose cause you marked right isn't reported again.",
            "columns": [{"key": "what", "label": "What"}, {"key": "log", "label": "Log"}, {"key": "when", "label": "When"}],
            "empty": "Nothing to report yet. New, repeating and unusual errors show up here.",
            "rows": [_report_row(r) for r in store.reports(names)]}


@panel("overview", "logbook-new", "actions", "Logbook", 25, remote=False, refresh=30)
def waiting(s, remote):
    n = store.unmarked()
    return {"items": [{"title": "%d report%s to mark right or wrong" % (n, "" if n == 1 else "s"),
                       "buttons": [{"page": "logbook", "label": "Open the logbook"}]}]} if n else None


# ---------------------------------------------------------------- the trial, and what was read

def _share(score):
    n = score["right"] + score["wrong"]
    return "%d of %d right (%d%%)" % (score["right"], n, 100 * score["right"] // n) if n else "none marked yet"


def trial(score):
    """What the marked reports say about the model so far."""
    model = score["model"]
    n = model["right"] + model["wrong"]
    if n < reports.MIN_MARKED:
        return "%d of %d marked" % (n, reports.MIN_MARKED), ""
    if 100 * model["right"] < reports.BAR * n:
        return "below %d%%: better without it" % reports.BAR, "warn"
    return "passed", "ok"


@panel("logbook", "trial", "stats", "How good the reports are", 20, remote=False, refresh=10)
def trial_stats(s, remote):
    score = store.score()
    text, tone = trial(score)
    doing = (reports.LAST["text"] or "Starts within a minute.") if s.get("reports_enabled") else "Off. Switch it on below."
    return {"items": [{"label": "Trial of the model", "value": text, "tone": tone,
                       "hint": "It passes with %d%% right." % reports.BAR},
                      {"label": "Model", "value": _share(score["model"])},
                      {"label": "Plain code", "value": _share(score["rules"])},
                      {"label": "The model now", "value": doing}]}


@panel("logbook", "notable", "table", "Errors and warnings, last 7 days", 30, refresh=30)
def notable(s, remote):
    rows = []
    for p in store.notable(time.time() - 7 * store.DAY, logbook.sources(remote)):
        known = logbook.named(p["example"])
        category, cause = p["category"] or (known and known[0]), p["cause"] or (known and known[1])
        tags = [{"text": "error", "tone": "bad"} if p["level"] == "E" else {"text": "warning"}]
        if category:
            tags.append({"text": category})
        rows.append({"cells": {"what": _short(p["example"]), "log": SOURCE_NAMES.get(p["source"], p["source"]),
                               "n": str(p["n"]), "last": _when(p["last"])},
                     "tags": tags, "sub": [cause] if cause else []})
    return {"hint": "Lines that differ only in numbers, paths and addresses count as one.",
            "columns": [{"key": "what", "label": "Line"}, {"key": "log", "label": "Log"}, {"key": "n", "label": "Times"},
                        {"key": "last", "label": "Last"}],
            "empty": "No errors or warnings in the logs.", "rows": rows}


@panel("logbook", "logs-read", "stats", "Logs it reads", 40, refresh=30)
def logs_read(s, remote):
    if not s.get("logbook_enabled"):
        return {"items": [{"label": "Logbook", "value": "off"}]}
    found = store.totals(logbook.sources(remote))
    return {"items": [{"label": SOURCE_NAMES.get(n, n), "value": "{:,} lines, {} pattern{}".format(
                r["lines"], r["patterns"], "" if r["patterns"] == 1 else "s"), "hint": "last " + _when(r["last"])}
            for n, r in sorted(found.items())] or [{"label": "Logs", "value": "nothing read yet"}]}


# ---------------------------------------------------------------- categories

@panel("logbook", "categories", "stats", "Categories", 50, remote=False, refresh=30)
def category_list(s, remote):
    return {"items": [{"label": c["name"], "value": "%d report%s" % (c["reports"], "" if c["reports"] == 1 else "s"),
                       "hint": "added" if c["added"] else ""} for c in store.categories() if c["reports"] or c["added"]]
            or [{"label": "Categories", "value": "none used yet"}]}


def _save_category(values):
    old, new = values.get("old"), " ".join(str(values.get("new") or "").lower().split())
    if old not in [c["name"] for c in store.categories() if c["added"]]:
        raise ValueError("Pick one of the added categories")
    if not reports.NAME.fullmatch(new):
        raise ValueError("New name: 3 to 30 lowercase letters, digits, spaces or -")
    if new == old:
        return "Nothing changed."
    merged = new in [c["name"] for c in store.categories()]
    store.rename_category(old, new)
    return "Merged into %s." % new if merged else "Renamed."


@panel("logbook", "category-edit", "form", "", 55, remote=False, refresh=0, save=_save_category)
def category_form(s, remote):
    added = [c["name"] for c in store.categories() if c["added"]]
    if not added:
        return None
    return {"groups": [{"title": "Rename or merge a category", "fields": [
                {"key": "old", "label": "Category", "type": "select", "options": [{"value": n, "label": n} for n in added]},
                {"key": "new", "label": "New name", "type": "text", "hint": "the name of another category merges them"}]}],
            "values": {"old": added[0], "new": ""}, "buttons": [{"label": "Rename", "primary": True, "icon": "check"}]}


# ---------------------------------------------------------------- settings

def _endpoint_options():
    out = [{"value": "", "label": "The model that runs on this machine"}]
    for e in clients.endpoints():
        if e.get("reachable") and agents.is_ours(e.get("url") or ""):
            out.append({"value": e["id"], "label": "%s, %s" % (e["machine"], e["engine"])})
    return out


def _save_settings(values):
    new = {}
    for key, name in (("logbook_enabled", "Keep a logbook"), ("reports_enabled", "Let a model explain")):
        if key in values:
            if not isinstance(values[key], bool):
                raise ValueError("%s: expected on or off" % name)
            new[key] = values[key]
    if "reports_endpoint" in values:
        v = values["reports_endpoint"]
        if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,80}", v):
            raise ValueError("Model: pick one from the list")
        new["reports_endpoint"] = v
    with settings_lock():
        update_settings(**new)
    return "Saved."


@panel("logbook", "logbook-settings", "form", "", 60, remote=False, refresh=0, save=_save_settings)
def settings_form(s, remote):
    fields = [{"key": "logbook_enabled", "label": "Keep a logbook", "type": "toggle", "hint": "sorts new log lines every minute"},
              {"key": "reports_enabled", "label": "Let a model explain what plain code can't", "type": "toggle",
               "hint": "only when nothing else uses the model; it gets no tools"},
              {"key": "reports_endpoint", "label": "Model", "type": "select", "options": _endpoint_options(), "wide": True,
               "hint": "The log lines go to this model and nowhere else. Brumesse never loads one for this."}]
    return {"groups": [{"title": "Settings", "fields": fields}], "values": {f["key"]: s.get(f["key"]) for f in fields},
            "buttons": [{"label": "Save", "primary": True, "icon": "check"}]}
