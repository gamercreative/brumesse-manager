"""The local web server the window talks to, and (optionally) the runner listener for linked machines.

Local:  127.0.0.1 only, checks the Host header (no DNS rebinding) and a per-run token (other web
        pages can't drive it). Serves the window from ui/.
Runner: runner_bind:runner_port, only when enabled, over TLS, only for devices added here, and only
        the routes and actions marked remote (engine scope) that the device has the right to. See
        remote.py.
"""
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Importing these registers their cards, actions, pages and panels.
from . import (agents, bench, chat_agents, chat_git, chat_store, chat_worker, clients, comeback, fans, health, hermes, lifecycle,  # noqa: F401
               library, llama, logbook_page, modules, ollama, overview, paths, registry, remote, settings_form, system)
from . import VERSION
from .config import machine_name, save_settings, settings, settings_lock
from .jobs import JOB
from .platform import P
from .status import status

modules.load_all()  # drop-in modules/ packages register their cards, actions and panels too

registry.page("logs", "Logs", "logs", 90, custom=True)


def _sync_chat(s):
    """The Chat page and the queue exist only while chat_enabled is on. Called at startup, after
    saving settings and every few seconds, so `manager.py chat on` in a terminal works too."""
    if s.get("chat_enabled"):
        registry.page("chat", "Chat", "chat", 15, custom=True)
        chat_worker.start_worker()
    else:
        registry.PAGES.pop("chat", None)
        chat_worker.stop_worker(timeout=0)  # a turn that is running finishes, no new one starts


TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = set()
ROUTES = {}


class Request(object):
    def __init__(self, method, path, query, body, remote_call, client, may=remote.RIGHTS):
        self.method, self.path, self.query, self.body = method, path, query, body
        self.remote, self.client, self.may = remote_call, client, may

    def q(self, name, default=None):
        return self.query.get(name, [default])[0]


def _right_for(method, path):
    """The right a linked machine needs for a route. Worked out here, so a new route can't forget it."""
    if path == "/api/chat" or path.startswith("/api/chat/"):
        return "chat"
    return "view" if method == "GET" else "engine"


def route(method, path, remote_ok=False):
    """ROUTES holds (function, the right a linked machine needs, or None: this machine only)."""
    def wrap(fn):
        ROUTES[(method, path)] = (fn, _right_for(method, path) if remote_ok else None)
        return fn
    return wrap


REFUSED = {
    "view": "This machine may not look at that one.",
    "engine": "This machine may only look, not change anything there.",
    "chat": "This machine may not use the chat there.",
}


def _without_keys(data):
    """A copy for a machine that may only look: the models' API keys would let it use them."""
    if isinstance(data, dict):
        return {k: "" if k == "api_key" else _without_keys(v) for k, v in data.items()}
    return [_without_keys(v) for v in data] if isinstance(data, (list, tuple)) else data


def _start_job(name, fn, label=None):
    if not JOB.start(label or name, fn):
        return 409, {"error": "Another action is running (%s). Try again when it finishes." % JOB.name}
    return 200, {"started": name}


# ---------------------------------------------------------------- read

@route("GET", "/api/hello", remote_ok=True)
def r_hello(req):
    return {"machine": machine_name(), "version": VERSION, "mac": system.mac_info(), "remote": req.remote,
            "auth": "hmac-v2", "may": list(req.may)}


@route("GET", "/api/status", remote_ok=True)
def r_status(req):
    st = dict(status(remote_view=req.remote))
    if "chat" not in req.may:
        st.pop("chat_turns", None)  # chat titles, for notifications
    if "engine" not in req.may:
        st["caps"] = []  # no caps: the window disables the buttons
    return st


@route("GET", "/api/job", remote_ok=True)
def r_job(req):
    return JOB.snapshot()


@route("GET", "/api/models")
def r_models(req):
    s = settings()
    try:
        from .util import http_json
        names = sorted(m["name"] for m in http_json(s["ollama_api"] + "/api/tags").get("models", []))
    except Exception:
        names = []
    return {"models": names}


@route("GET", "/api/llama", remote_ok=True)
def r_llama(req):
    s = settings()
    name, p = llama.get_preset(s)
    try:
        cmd = llama.display_cmd(llama.argv(s, p)) if name else ""
    except RuntimeError as e:
        cmd = "# " + str(e)
    return {"status": llama.status(s), "presets": llama.presets(s), "active": name, "command": cmd,
            "defaults": llama.PRESET_DEFAULTS, "cache_types": llama.CACHE_TYPES,
            "bench": [r for r in bench.results() if r.get("engine") == "llama.cpp"][-8:], "binary": llama.binary(s),
            "addresses": system.addresses(), "ram_gb": system.total_ram_mb() // 1024}


@route("GET", "/api/library", remote_ok=True)
def r_library(req):
    return library.library()


@route("GET", "/api/logs", remote_ok=True)
def r_logs(req):
    name = req.q("name", "llama")
    try:
        lines = max(1, min(int(req.q("lines", "300")), 2000))
    except ValueError:
        return 400, {"error": "lines must be a number"}
    if name not in paths.LOGS:
        return 404, {"error": "unknown log"}
    if req.remote and name not in paths.REMOTE_LOGS:
        return 403, {"error": "That log can only be read on the machine itself."}
    return {"name": name, "path": paths.LOGS[name], "text": P.read_log(paths.LOGS[name], lines)}


@route("GET", "/api/manifest", remote_ok=True)
def r_manifest(req):
    _sync_chat(settings())  # so that reloading the window right after `manager.py chat on` shows the page
    m = registry.manifest(req.remote, machine_name(), VERSION)
    if "chat" not in req.may:
        m["pages"] = [p for p in m["pages"] if p["id"] != "chat"]
    if "engine" not in req.may:
        for p in m["pages"]:
            p["panels"] = [dict(q, actions=[]) for q in p["panels"]]
    return m


@route("GET", "/api/panel", remote_ok=True)
def r_panel(req):
    pid = req.q("id", "")
    try:
        found, data = registry.panel_data(pid, settings(), req.remote)
    except Exception as e:  # one broken panel must not break the page: say which and why
        return 500, {"error": "Panel %s failed: %s" % (pid, e)}
    if not found:
        return 404, {"error": "no panel %s here" % pid}
    return {"id": pid, "data": data}


@route("POST", "/api/form")
def r_form(req):
    values = req.body.get("values")
    if not isinstance(values, dict):
        return 400, {"error": "values must be an object"}
    try:
        return {"message": registry.save_form(str(req.body.get("panel", "")), values)}
    except LookupError as e:
        return 404, {"error": str(e)}
    except (TypeError, ValueError) as e:
        return 400, {"error": "Not saved: %s" % e}


@route("GET", "/api/endpoints", remote_ok=True)
def r_endpoints(req):
    found = clients.local_endpoints()
    if "engine" not in req.may:
        found = [dict(e, key="") for e in found]
    return {"machine": machine_name(), "endpoints": found}


@route("GET", "/api/clients")
def r_clients(req):
    s = settings()
    have = hermes.read_config()
    return {"endpoints": clients.endpoints(), "qwen": clients.qwen_read(),
            "hermes": {"installed": hermes.installed(), "backend": s.get("hermes_backend"),
                       "endpoint": s.get("hermes_endpoint"), "endpoint_model": s.get("hermes_endpoint_model"),
                       "endpoint_ctx": s.get("hermes_endpoint_ctx"), "ollama_model": s.get("model"),
                       "config": {k: have.get(k) for k in ("model.provider", "model.base_url", "model.default",
                                                           "model.context_length")}},
            "continue": os.path.isdir(os.path.join(paths.HOME, ".continue"))}


@route("GET", "/api/devices")
def r_devices(req):
    s = settings()
    return {"machine": machine_name(), "addresses": system.addresses(), "runner": remote.runner_state(),
            "runner_enabled": bool(s.get("runner_enabled")), "runner_port": int(s.get("runner_port") or 8766),
            "runner_bind": s.get("runner_bind") or "", "runner_bind_default": P.default_runner_bind(),
            "devices": remote.devices(), "links": remote.links(),
            "login": lifecycle.login_state(),
            "remote_actions": [{"name": a.name, "label": a.label} for a in registry.ACTIONS.values() if a.scope == "engine"],
            "local_actions": [{"name": a.name, "label": a.label} for a in registry.ACTIONS.values() if a.scope != "engine"]}


# ---------------------------------------------------------------- actions

@route("POST", "/api/action", remote_ok=True)
def r_action(req):
    name = req.body.get("name")
    if name not in registry.ACTIONS:
        return 400, {"error": "unknown action"}
    a = registry.ACTIONS[name]
    if not registry.allowed(name, req.remote):
        return 403, {"error": "%s can only be done on that machine itself." % a.label}
    if a.arg:
        return 400, {"error": "%s needs an argument" % name}
    label = "%s%s" % (a.label, " (from %s)" % req.client if req.remote else "")
    return _start_job(name, a.fn, label)


@route("POST", "/api/do", remote_ok=True)
def r_do(req):
    name, arg = req.body.get("name"), str(req.body.get("arg") or "").strip()
    a = registry.ACTIONS.get(name)
    if not a or not a.arg:
        return 400, {"error": "unknown action"}
    if not registry.allowed(name, req.remote):
        return 403, {"error": "%s can only be done on that machine itself." % a.label}
    if not a.check_arg(arg):
        return 400, {"error": "That doesn't look like a valid %s." % registry.ARG_NAMES.get(a.arg, a.arg)}
    if a.arg == "preset" and arg not in (settings().get("llama_presets") or {}):
        return 400, {"error": "No preset called %s" % arg}
    label = "%s %s%s" % (a.label, arg, " (from %s)" % req.client if req.remote else "")
    return _start_job(name, lambda log: a.fn(log, arg), label)


@route("POST", "/api/settings")
def r_settings(req):
    changes = req.body.get("settings") or {}
    if not isinstance(changes, dict):
        return 400, {"error": "settings must be an object"}
    if "runner_port" in changes:
        port = changes["runner_port"]
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            return 400, {"error": "The port must be a number from 1 to 65535."}
    with settings_lock():
        cur = settings()
        new = dict(cur)
        new.update(changes)
        # presets have their own endpoints; never let a stale form overwrite them
        new["llama_presets"], new["llama_preset"] = cur.get("llama_presets"), cur.get("llama_preset")
        s = save_settings(new)
    remote.sync_runner(RunnerHandler, s)
    _sync_chat(s)
    return {"settings": s}


# ---------------------------------------------------------------- llama.cpp presets

@route("POST", "/api/llama/preview", remote_ok=True)
def r_preview(req):
    s = settings()
    try:
        return {"command": llama.display_cmd(llama.argv(s, llama.clean_preset(req.body.get("preset") or {})))}
    except RuntimeError as e:
        return {"command": "# " + str(e), "error": str(e)}


@route("POST", "/api/llama/preset", remote_ok=True)
def r_preset_save(req):
    s = llama.save_preset(str(req.body.get("name") or "").strip(), req.body.get("preset") or {},
                          old_name=req.body.get("old_name"), make_active=bool(req.body.get("make_active")),
                          remote=req.remote)
    return {"active": s.get("llama_preset")}


@route("POST", "/api/llama/preset/delete", remote_ok=True)
def r_preset_delete(req):
    return {"active": llama.delete_preset(str(req.body.get("name") or "")).get("llama_preset")}


@route("POST", "/api/llama/preset/from", remote_ok=True)
def r_preset_from(req):
    return library.preset_from(req.body.get("kind"), req.body.get("ref"))


# ---------------------------------------------------------------- benchmarks

@route("GET", "/api/fans", remote_ok=True)
def r_fans(req):
    return fans.status()


@route("GET", "/api/bench", remote_ok=True)
def r_bench(req):
    s = settings()
    ll = llama.status(s)
    lib = ollama.library(s) if ollama.version(s) else {"models": []}
    presets = []
    for name, p in sorted((s.get("llama_presets") or {}).items()):
        p = llama.clean_preset(p)
        presets.append({"name": name, "file": os.path.basename(p["model"]), "ctx": p["ctx"],
                        "kv": "%s/%s" % (p["cache_k"], p["cache_v"]), "mtp": p["mtp_n"] if p["mtp"] else None,
                        "running": ll.get("running_preset") == name})
    return {"machine": machine_name(), "results": bench.results(), "progress": dict(bench.PROGRESS),
            "suites": bench.SUITES, "llama": {"running": ll["running"], "ready": ll.get("health") == "ready",
                                              "preset": ll.get("running_preset"), "installed": ll["installed"]},
            "presets": presets, "ollama_up": bool(ollama.version(s)),
            "ollama": [{"name": m["name"], "size_gb": m.get("size_gb"), "format": m.get("format"),
                        "loaded": bool(m.get("loaded"))} for m in lib["models"]]}


@route("POST", "/api/bench/run", remote_ok=True)
def r_bench_run(req):
    plan = bench.validate(req.body)
    n = len(plan["targets"])
    label = "Benchmark %s (%s)%s" % (plan["targets"][0].get("preset") or plan["targets"][0].get("model") or "llama.cpp"
                                    if n == 1 else "%d models" % n, plan["suite"],
                                    " from %s" % req.client if req.remote else "")
    return _start_job("bench", lambda log: bench.run(log, plan), label)


@route("POST", "/api/bench/cancel", remote_ok=True)
def r_bench_cancel(req):
    bench.cancel()
    return {"ok": True}


@route("POST", "/api/bench/delete", remote_ok=True)
def r_bench_delete(req):
    bench.delete([str(i) for i in (req.body.get("ids") or [])][:500])
    return {"ok": True}


@route("POST", "/api/bench/clear", remote_ok=True)
def r_bench_clear(req):
    bench.clear()
    return {"ok": True}


# ---------------------------------------------------------------- clients (this machine's apps)

@route("POST", "/api/clients/test")
def r_clients_test(req):
    return clients.test(str(req.body.get("url") or ""), str(req.body.get("key") or ""))


@route("POST", "/api/clients/qwen")
def r_clients_qwen(req):
    b = req.body
    if not b.get("url") or not b.get("model"):
        return 400, {"error": "Pick an endpoint and a model first."}
    return clients.qwen_add(b["url"], b["model"], b.get("ctx"), b.get("key", ""), b.get("label"), bool(b.get("default")))


@route("POST", "/api/clients/qwen/remove")
def r_clients_qwen_remove(req):
    return clients.qwen_remove(str(req.body.get("url") or ""), str(req.body.get("model") or ""))


@route("POST", "/api/clients/hermes")
def r_clients_hermes(req):
    b = req.body
    if b.get("mode") == "endpoint":
        if not b.get("url") or not b.get("model"):
            return 400, {"error": "Pick an endpoint and a model first."}
        clients.hermes_use_endpoint(b["url"], b["model"], b.get("ctx"))
    else:
        clients.hermes_use_ollama()
    return _start_job("apply", lifecycle.apply_all, "Point Hermes at %s" % (b.get("url") or "Ollama"))


# ---------------------------------------------------------------- devices (linking)

@route("POST", "/api/devices/add")
def r_device_add(req):
    """The only answer that ever holds a device's key: its pairing code, once."""
    device, code = remote.add_device(req.body.get("name"), req.body.get("may", remote.DEFAULT_RIGHTS))
    return {"device": device, "code": code}


@route("POST", "/api/devices/rights")
def r_device_rights(req):
    remote.set_rights(str(req.body.get("id") or ""), req.body.get("may"))
    return {"devices": remote.devices()}


@route("POST", "/api/devices/revoke")
def r_device_revoke(req):
    remote.revoke_device(str(req.body.get("id") or ""))
    return {"devices": remote.devices()}


@route("POST", "/api/devices/link")
def r_link(req):
    return remote.add_link(req.body.get("url"), str(req.body.get("code") or ""), req.body.get("name") or None)


@route("POST", "/api/devices/unlink")
def r_unlink(req):
    remote.remove_link(str(req.body.get("id") or ""))
    return {"links": remote.links()}


@route("POST", "/api/devices/test")
def r_link_test(req):
    try:
        return remote.test_link(str(req.body.get("id") or ""))
    except LookupError as e:
        return 404, {"error": str(e)}


# ---------------------------------------------------------------- chat

def _chat_guard(req):
    s = settings()
    if not s.get("chat_enabled"):
        return s, (403, {"error": "Chat is disabled on this machine."})
    if req.remote and not s.get("chat_remote"):
        return s, (403, {"error": "Remote chat is disabled on this machine."})
    return s, None


@route("GET", "/api/chat", remote_ok=True)
def r_chat(req):
    s, err = _chat_guard(req)
    if err:
        return err
    repos = [{"name": name, "base": (info or {}).get("base") or "main"}
             for name, info in sorted((s.get("chat_repos") or {}).items())]
    return {
        "agents": chat_agents.list_agents(s),
        "repos": repos,
        "chats": chat_store.list_chats(),
        "queue": chat_store.queue_snapshot(),
    }


@route("GET", "/api/chat/thread", remote_ok=True)
def r_chat_thread(req):
    _, err = _chat_guard(req)
    if err:
        return err
    cid = str(req.q("id", "") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    try:
        after, since = int(req.q("after") or 0), req.q("since")
        since = int(since) if since else None
    except ValueError:
        return 400, {"error": "after and since must be numbers"}
    chat = chat_store.get_chat(cid)
    if chat is None:
        return 404, {"error": "no such chat"}
    # Events first: the turn of every event sent here is then in `turns` too, or already known.
    events = chat_store.list_events(cid, after=after, limit=chat_store.MAX_EVENTS_PAGE)
    turns = chat_store.list_turns(cid, since=since)
    last = events[-1]["seq"] if events else max(0, after)
    more = len(events) == chat_store.MAX_EVENTS_PAGE and bool(chat_store.list_events(cid, after=last, limit=1))
    shown = dict(chat_store.public_chat(chat), git_busy=chat_git.is_busy(cid))
    return {"chat": shown, "turns": turns, "events": events, "last": last, "more": more,
            "rev": max([t["rev"] for t in turns] + [since or 0])}


@route("POST", "/api/chat/new", remote_ok=True)
def r_chat_new(req):
    s, err = _chat_guard(req)
    if err:
        return err
    b = req.body
    try:
        agent, repo, mode = chat_agents.validate_new_chat(s, b.get("agent"), b.get("repo"), b.get("mode"))
    except ValueError as e:
        return 400, {"error": str(e)}
    chat = chat_store.create_chat(agent, repo, mode)
    return {"id": chat["id"]}


@route("POST", "/api/chat/send", remote_ok=True)
def r_chat_send(req):
    _, err = _chat_guard(req)
    if err:
        return err
    b = req.body
    cid = str(b.get("id") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    try:
        turn = chat_store.add_turn(cid, b.get("text"), b.get("key"),
                                   client=req.client if req.remote else "local")
    except LookupError as e:
        return 404, {"error": str(e)}
    except ValueError as e:
        return 400, {"error": str(e)}
    if turn["status"] == "queued":
        chat_worker.wake_worker()
    return {"turn": turn}


@route("GET", "/api/chat/search", remote_ok=True)
def r_chat_search(req):
    _, err = _chat_guard(req)
    if err:
        return err
    try:
        return {"found": chat_store.search_chats(req.q("q"))}
    except ValueError as e:
        return 400, {"error": str(e)}


@route("POST", "/api/chat/rename", remote_ok=True)
def r_chat_rename(req):
    _, err = _chat_guard(req)
    if err:
        return err
    cid = str(req.body.get("id") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    try:
        return {"title": chat_store.rename_chat(cid, req.body.get("title"))}
    except LookupError as e:
        return 404, {"error": str(e)}
    except ValueError as e:
        return 400, {"error": str(e)}


@route("POST", "/api/chat/stop", remote_ok=True)
def r_chat_stop(req):
    _, err = _chat_guard(req)
    if err:
        return err
    tid = str(req.body.get("turn") or "").strip()
    if not tid:
        return 400, {"error": "missing turn"}
    try:
        chat_store.stop_turn(tid)
    except LookupError as e:
        return 404, {"error": str(e)}
    return {"ok": True}


@route("POST", "/api/chat/approve", remote_ok=True)
def r_chat_approve(req):
    _, err = _chat_guard(req)
    if err:
        return err
    b = req.body
    tid = str(b.get("turn") or "").strip()
    request_id = str(b.get("request_id") or "").strip()
    choice = str(b.get("choice") or "").strip()
    if not tid or not request_id or choice not in ("once", "deny"):
        return 400, {"error": "turn, request_id, and choice ('once' or 'deny') are required"}
    turn = chat_store.get_turn(tid)
    if turn is None:
        return 404, {"error": "no such turn"}
    if turn["status"] != "waiting_approval":
        return 409, {"error": "turn is not waiting for approval"}
    chat = chat_store.get_chat(turn["chat_id"])
    agent = chat_agents.get_agent(chat["agent"]) if chat else None
    if agent is None:
        return 400, {"error": "unknown agent"}
    try:
        agent.approve(turn, request_id, choice)
    except ValueError as e:
        return 400, {"error": str(e)}
    return {"ok": True}


def _clean_up_chats(s):
    for chat_id, why in chat_git.clean_up(s):
        print("Brumesse: couldn't remove everything of chat %s: %s" % (chat_id, why), file=sys.stderr, flush=True)


def _git_refusal(s, chat, e):
    """What went wrong in Git, without the folders of this machine."""
    path = ((s.get("chat_repos") or {}).get(chat["repo"]) or {}).get("path")
    return 400, {"error": chat_git.scrubber(path, chat["id"])(e)}


@route("GET", "/api/chat/diff", remote_ok=True)
def r_chat_diff(req):
    s, err = _chat_guard(req)
    if err:
        return err
    cid = str(req.q("id", "") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    chat = chat_store.get_chat(cid)
    if chat is None:
        return 404, {"error": "no such chat"}
    try:
        return chat_git.diff(s, chat, stat_only=req.q("stat") == "1")
    except chat_git.GitError as e:
        return _git_refusal(s, chat, e)


@route("POST", "/api/chat/pr", remote_ok=True)
def r_chat_pr(req):
    """Push the chat's branch and open a pull request, in the background. Brumesse never merges."""
    s, err = _chat_guard(req)
    if err:
        return err
    cid = str(req.body.get("id") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    chat = chat_store.get_chat(cid)
    if chat is None:
        return 404, {"error": "no such chat"}
    if chat_store.has_active_turn(cid):
        return 409, {"error": "Cannot open a PR while a turn is active."}
    if chat["state"] != "open":
        return 400, {"error": "chat is discarded"}
    try:
        chat_git.start_pr(s, chat)
    except chat_git.BusyError as e:
        return 409, {"error": str(e)}
    except chat_git.GitError as e:
        return _git_refusal(s, chat, e)
    return {"started": True}


@route("POST", "/api/chat/discard", remote_ok=True)
def r_chat_discard(req):
    s, err = _chat_guard(req)
    if err:
        return err
    cid = str(req.body.get("id") or "").strip()
    if not cid:
        return 400, {"error": "missing id"}
    try:
        chat_git.discard(cid)
    except LookupError as e:
        return 404, {"error": str(e)}
    except (RuntimeError, chat_git.BusyError) as e:
        return 409, {"error": str(e)}
    # A big folder takes a while to remove. What isn't done when Brumesse stops is done at its next start.
    threading.Thread(target=_clean_up_chats, args=(s,), daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- HTTP plumbing

# If a page ever put untrusted text into its HTML by mistake, the browser would still not run it.
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'")


class _Base(BaseHTTPRequestHandler):
    server_version = "Brumesse/" + VERSION
    remote_call = False

    def log_message(self, *a):
        pass

    # Here and not in send(): http.server answers some requests itself, a PUT for one, with its own page.
    def send_header(self, name, value):
        super().send_header(name, value)
        if name == "Content-Type" and value.startswith("text/html"):
            super().send_header("Content-Security-Policy", CSP)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        """Read the request body exactly once. A negative or non-numeric Content-Length is a 400,
        not a read-until-EOF that would block the handler."""
        try:
            n = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("bad content-length")
        if n < 0:
            raise ValueError("bad content-length")
        if n > 2_000_000:
            raise ValueError("request too large")
        return self.rfile.read(n) if n else b""

    def body_json(self, raw):
        return json.loads(raw or b"{}")

    def dispatch(self, method, client=None, raw=None, may=remote.RIGHTS):
        url = urllib.parse.urlparse(self.path)
        entry = ROUTES.get((method, url.path))
        if not entry:
            return self.send(404, {"error": "not found"})
        fn, right = entry
        if self.remote_call and right not in may:
            return self.send(403, {"error": REFUSED.get(right) or "That can only be done on the machine itself."})
        try:
            body = self.body_json(self.read_body() if raw is None else raw) if method == "POST" else {}
        except (ValueError, RecursionError):  # RecursionError: thousands of nested brackets
            return self.send(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self.send(400, {"error": "The request body must be a JSON object."})
        req = Request(method, url.path, urllib.parse.parse_qs(url.query), body, self.remote_call, client, may)
        try:
            res = fn(req)
        except RuntimeError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return self.send(500, {"error": "%s: %s" % (type(e).__name__, e)})
        code, payload = res if isinstance(res, tuple) else (200, res)
        if "engine" not in may:
            payload = _without_keys(payload)
        self.send(code, payload)


class LocalHandler(_Base):
    app_server = False  # started by Brumesse.app, which may stop it and must notice when it ends

    def end_headers(self):
        if self.app_server:  # so that an app opened after a crash knows the server it finds
            self.send_header("X-Brumesse-Pid", str(os.getpid()))
        super().end_headers()

    def _host_ok(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:  # blocks DNS rebinding
            self.send(403, {"error": "bad host"})
            return False
        return True

    def _token_ok(self):
        if self.headers.get("X-Token") != TOKEN:  # blocks other local pages
            self.send(403, {"error": "bad token"})
            return False
        return True

    def serve_ui(self, path):
        rel = "index.html" if path in ("/", "/index.html") else path[len("/ui/"):]
        full = os.path.realpath(os.path.join(paths.UI_DIR, rel))
        if not full.startswith(os.path.realpath(paths.UI_DIR) + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "not found"})
        with open(full, "rb") as f:
            data = f.read()
        if rel == "index.html":
            data = data.replace(b"__TOKEN__", TOKEN.encode())
        ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}.get(
            os.path.splitext(full)[1]) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        self.send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    def do_GET(self):
        if not self._host_ok():
            return
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html") or path.startswith("/ui/"):
            return self.serve_ui(path)
        if not self._token_ok():
            return
        if path.startswith("/api/link/"):
            return self.forward("GET")
        self.dispatch("GET")

    def do_POST(self):
        if not (self._host_ok() and self._token_ok()):
            return
        if urllib.parse.urlparse(self.path).path.startswith("/api/link/"):
            return self.forward("POST")
        self.dispatch("POST")

    def forward(self, method):
        m = re.match(r"^/api/link/([a-z0-9._-]+)(/api/.*)$", self.path)
        if not m:
            return self.send(404, {"error": "not found"})
        try:
            body = self.read_body() or None
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        code, data, ctype = remote.proxy(m.group(1), method, m.group(2), body)
        self.send(code, data, ctype)


class RunnerHandler(_Base):
    remote_call = True

    def _handle(self, method):
        try:
            raw = self.read_body()
        except ValueError:
            return self.send(400, {"error": "bad json"})
        url = urllib.parse.urlparse(self.path)
        if (method, url.path) == ("GET", "/api/link-proof"):
            return self._link_proof(urllib.parse.parse_qs(url.query).get("nonce", [""])[0])
        device, reason = remote.authenticate(method, self.path, raw, self.headers)
        if not device:
            time.sleep(0.4)  # slow down guessing
            self.send(401, {"error": reason, "auth": "hmac-v2"})
            return
        remote.note_client(device, self.client_address[0])
        self.dispatch(method, device["name"], raw, tuple(device["may"]))

    def _link_proof(self, nonce):
        """The one unsigned question: is this certificate yours? See remote.certificate_proof."""
        proof = remote.certificate_proof(nonce) if re.fullmatch(r"[0-9a-f]{64}", nonce) else None
        if proof is None:
            time.sleep(0.4)
            return self.send(401, {"error": "unknown device", "auth": "hmac-v2"})
        self.send(200, {"proof": proof})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


RUNNER_SYNC_EVERY = 15  # seconds: how soon `manager.py runner on|off` or Tailscale coming up takes effect
APPROVAL_CHECK_EVERY = 15  # seconds between two looks for requests that waited too long


def _keep_runner_in_sync():
    while True:
        time.sleep(RUNNER_SYNC_EVERY)
        try:
            remote.sync_runner(RunnerHandler, settings())
            _sync_chat(settings())  # read again: finding an address above can take seconds
        except Exception as e:  # a bad setting must not stop the loop; say what failed
            print("Brumesse: runner sync failed: %s" % e, file=sys.stderr, flush=True)


def _keep_denying_unanswered():
    """Also while chat is being turned off: a turn that still runs may be waiting."""
    while True:
        time.sleep(APPROVAL_CHECK_EVERY)
        try:
            chat_worker.deny_unanswered()
        except Exception as e:
            print("Brumesse: looking for unanswered requests failed: %s" % e, file=sys.stderr, flush=True)


def serve(port, open_browser=False, background=True, app_pid=None, again=False):
    """app_pid: the Brumesse.app that started this server. again: the server before it crashed."""
    ALLOWED_HOSTS.update({"127.0.0.1:%d" % port, "localhost:%d" % port})
    srv = ThreadingHTTPServer(("127.0.0.1", port), LocalHandler)
    url = "http://127.0.0.1:%d/" % port
    print("Brumesse %s on %s" % (VERSION, url), flush=True)
    s = settings()
    remote.sync_runner(RunnerHandler, s)
    _sync_chat(s)
    threading.Thread(target=_keep_runner_in_sync, daemon=True).start()
    threading.Thread(target=_keep_denying_unanswered, daemon=True).start()
    if again:
        comeback.note_return()
    if background:
        # After a crash, no Start all: it would also start what you had stopped. The watchdog knows
        # what was meant to run.
        lifecycle.start_background(on_launch=not again)
    if app_pid:
        LocalHandler.app_server = True
        comeback.watch_app(app_pid)
    if open_browser:
        P.open_url(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
