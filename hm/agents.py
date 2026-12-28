"""The agents Brumesse looks after: what each is doing, which model it uses, and whether that model
answers. Behind it runs a loop that alerts you when an agent has no model, when a chat job may be stuck,
and when a linked machine has an alert.

It only looks. Restarting is the watchdog's work, and ending a job is yours: a slow local model can be
silent for a long time."""
import ipaddress
import json
import shutil
import sqlite3
import sys
import threading
import time
import urllib.parse

from . import alerts, chat_store, clients, hermes, llama, remote, supervise, watchdog
from . import health_store as store
from .config import settings
from .registry import panel

LOOK_EVERY = 30
NO_MODEL_SECONDS = 180  # silent for this long is an alert: a model being swapped or a short network gap isn't
LINK_TIMEOUT = 8
MODEL_KEY, STUCK_KEY = "agent-model:", "stuck:"


class Agent(object):
    """One agent. A new one is a subclass here and, to chat with it, one in chat_agents."""
    name = label = icon = None

    def installed(self):
        raise NotImplementedError

    def model(self):
        """(base URL, model name) from the agent's own settings; "" for what they don't say."""
        raise NotImplementedError

    def running(self):
        """True or False for an agent that runs in the background, None for one that starts per job."""
        return None


class Hermes(Agent):
    name, label, icon = "hermes", "Hermes", "gateway"

    def installed(self):
        return hermes.installed()

    def model(self):
        c = hermes.read_config()
        return c.get("model.base_url") or "", c.get("model.default") or ""

    def running(self):
        return bool(hermes.gateway_state()["running"])


class Qwen(Agent):
    name, label, icon = "qwen", "Qwen Code", "chat"

    def installed(self):
        return bool(shutil.which("qwen"))

    def model(self):
        d = clients.qwen_read().get("default") or {}
        return d.get("baseUrl") or "", d.get("name") or ""


AGENTS = [Hermes(), Qwen()]


# ---------------------------------------------------------------- does its model answer?

_ANSWERS = {}  # base URL -> "ok", "loading" or "silent", from the last look


def _host(url):
    """(host, port) of a base URL, or (None, None) for something that isn't one."""
    try:
        p = urllib.parse.urlparse(url)
        return p.hostname, p.port or (443 if p.scheme == "https" else 80)
    except ValueError:
        return None, None


def place(url):
    """host:port for the window: never the whole URL, which can hold a password."""
    host, port = _host(url)
    return "%s:%d" % (host, port) if host else ""


def is_ours(url):
    """Only a model on this machine or the local network is asked. A company's API is not."""
    host = _host(url)[0]
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")  # Tailscale
    except (ValueError, TypeError):
        return host == "localhost" or host.endswith(".local") or "." not in host


def ask(url):
    code = watchdog.http_status(url.rstrip("/") + "/models")
    return "silent" if code is None else "loading" if code == 503 else "ok"


def _you_stopped_it(url, s):
    """This machine's own engine, off because you stopped it here or because the watchdog gave up and
    already said so. An alert would only repeat what you know."""
    host, port = _host(url)
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    st = llama.load_state()
    if port == _host(s["ollama_api"])[1]:
        st = supervise.load("ollama")
    elif port != int(((s.get("llama_presets") or {}).get(st.get("preset")) or {}).get("port") or 8080):
        return False  # some other server, which Brumesse doesn't run
    return not st.get("want") and bool(st.get("stopped") or st.get("gave_up"))


# ---------------------------------------------------------------- what is each one doing?

def jobs(s):
    """The active chat jobs, or [] while chat is off."""
    return chat_store.active_turns() if s.get("chat_enabled") else []


def _minutes(seconds):
    return "%d min" % (seconds // 60) if seconds >= 60 else "less than a minute"


def look(s, now=None, fresh=False):
    """[{name, label, icon, running, doing, busy, waits, active, url, model, answer}] of the installed agents.
    `answer` is from the loop's last look; fresh=True asks the models now."""
    now, out, active = now or time.time(), [], jobs(s)
    for a in AGENTS:
        if not a.installed():
            continue
        mine = [t for t in active if t["agent"] == a.name]
        job = next((t for t in mine if t["status"] != "queued"), None)
        running, (url, model) = a.running(), a.model()
        if running is False:
            doing = "not running"
        elif job and job["status"] == "waiting_approval":
            doing = "waits for your answer"
        elif job:
            doing = "working for " + _minutes(now - (job["started"] or now))
        elif mine:
            doing = "%d waiting in the queue" % len(mine)
        else:
            doing = "ready"
        if fresh and is_ours(url):
            _ANSWERS[url] = ask(url)
        answer = _ANSWERS.get(url) if is_ours(url) else "elsewhere" if url else None
        out.append({"name": a.name, "label": a.label, "icon": a.icon, "running": running, "doing": doing,
                    "busy": bool(job), "waits": bool(job) and job["status"] == "waiting_approval",
                    "active": bool(mine), "url": url, "model": model, "answer": answer})
    return out


ANSWER_TEXT = {"ok": "answers", "loading": "is loading", "silent": "doesn't answer", "elsewhere": "not checked",
               None: "not checked yet"}


def text(a):
    """One line about an agent. No chat titles: a linked machine without the chat right sees it too."""
    if not a["url"]:
        return "%s · no local model set" % a["doing"]
    return "%s · %s at %s %s" % (a["doing"], a["model"] or "model", place(a["url"]), ANSWER_TEXT[a["answer"]])


@panel("overview", "agents", "cards", "Agents", 5, refresh=5)
def agents_panel(s, remote_view):
    items = [{"title": a["label"], "icon": a["icon"], "on": a["running"] is not False and a["answer"] != "silent",
              "busy": a["busy"], "needs": a["waits"], "detail": text(a), "buttons": []} for a in look(s)]
    return {"items": items} if items else None


# ---------------------------------------------------------------- telling you

_SILENCE = {}  # base URL -> alerts.Level
_WAITED = {}   # turn id -> when it last waited for your answer


def _end_others(prefix, keep):
    for a in store.open_alerts(dismissed=True):
        if a["key"].startswith(prefix) and a["key"] not in keep:
            alerts.end(a["key"])


def check_models(s, now):
    """Alert when an agent that is up, or has a job, has had no model for a while."""
    seen, need, keep = look(s, now), {}, set()
    for a in seen:
        if is_ours(a["url"]):
            need.setdefault(a["url"], [])
            if a["running"] or a["active"]:
                need[a["url"]].append(a["label"])
    for gone in [u for u in list(_ANSWERS) if u not in need]:
        _ANSWERS.pop(gone, None)
        _SILENCE.pop(gone, None)
    for url, names in need.items():
        answer = _ANSWERS[url] = ask(url)
        level = _SILENCE.setdefault(url, alerts.Level())
        state = level.update(1 if answer == "silent" else 0, 1, NO_MODEL_SECONDS, 0.5, now)
        key = MODEL_KEY + url
        if not names or _you_stopped_it(url, s):
            continue
        if state != "normal":
            keep.add(key)  # not sure yet: an open alert stays open, also after a restart of Brumesse
        if state == "high":
            alerts.begin(key, "%s has no model" % " and ".join(names),
                         "%s doesn't answer. Is that machine awake, and is its model started?" % place(url))
    _end_others(MODEL_KEY, keep)


def check_jobs(s, now):
    """Alert when a running chat job has shown no sign of life for alert_job_minutes."""
    limit, active, keep = s.get("alert_job_minutes"), jobs(s), set()
    labels = {a.name: a.label for a in AGENTS}
    for gone in set(_WAITED) - {t["id"] for t in active}:
        del _WAITED[gone]
    for t in active:
        if t["status"] == "waiting_approval":
            _WAITED[t["id"]] = now
        if t["status"] != "running" or not limit:
            continue
        last = max(t["started"] or 0, t["last_event"] or 0, _WAITED.get(t["id"], 0))
        if now - last < limit * 60:
            continue
        key, behind = STUCK_KEY + t["id"], len([x for x in active if x["status"] == "queued"])
        keep.add(key)
        alerts.begin(key, "A %s job may be stuck" % labels.get(t["agent"], t["agent"]),
                     "No sign of life for %s%s. Look at it on the Chat page; Stop ends it and lets the next one start."
                     % (_minutes(now - last), ", and %d more wait%s behind it" % (behind, "s" if behind == 1 else "")
                        if behind else ""))
    _end_others(STUCK_KEY, keep)


def _their_alerts(link):
    """The open alerts of a linked machine, or None when it can't say. What it sends is only shown."""
    code, body, _ = remote.proxy(link["id"], "GET", "/api/status", timeout=LINK_TIMEOUT)
    if code != 200:
        return None
    try:
        found = json.loads(body).get("alerts")
    except (ValueError, AttributeError):
        return None
    if not isinstance(found, list):
        return None
    return [a for a in found if isinstance(a, dict) and isinstance(a.get("id"), int)][:20]


def check_links():
    """Repeat the alerts of linked machines here, so that they reach you on the machine you use. While
    one is off its alerts stay as they were."""
    links = remote.links()
    prefixes = tuple(alerts.LINKED + l["id"] + ":" for l in links)
    for a in store.open_alerts(dismissed=True):
        if a["key"].startswith(alerts.LINKED) and not a["key"].startswith(prefixes):
            alerts.end(a["key"])  # that machine is no longer linked
    for l, prefix in zip(links, prefixes):
        found = _their_alerts(l)
        if found is None:
            continue
        for a in found:
            alerts.begin("%s%d" % (prefix, a["id"]), "%s: %s" % (l["name"], str(a.get("title") or "alert")[:120]),
                         str(a.get("text") or "")[:500], level="bad" if a.get("level") == "bad" else "warn")
        _end_others(prefix, {"%s%d" % (prefix, a["id"]) for a in found})


def tick(now=None):
    """One failing look must not leave the others out. Raises the first failure at the end."""
    now, s, failed = now or time.time(), settings(), None
    for check in (lambda: check_models(s, now), lambda: check_jobs(s, now), check_links):
        try:
            check()
        except (OSError, RuntimeError, ValueError, LookupError, TypeError, sqlite3.Error) as e:
            failed = failed or e
    if failed:
        raise failed


def start_background():
    def loop():
        said = None
        while True:
            try:
                tick()
                said = None
            except Exception as e:  # keep going, and say it once
                if str(e) != said:
                    said = str(e)
                    print("Brumesse: looking after the agents failed: %s" % e, file=sys.stderr, flush=True)
            time.sleep(LOOK_EVERY)
    threading.Thread(target=loop, daemon=True).start()
