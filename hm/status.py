"""Everything the window shows on every refresh, in one payload."""
import sqlite3
import sys
import threading
import time

from . import VERSION, alerts, chat_store, engines, hermes, lifecycle, llama, ollama, registry, remote, system
from .config import machine_name, settings
from .jobs import JOB
from .platform import P


def drift(s, version, model_loaded):
    out = list(hermes.drift(s))
    want_env = ollama.desired_env(s)
    have_env = ollama.configured_env(want_env.keys())
    for k, v in want_env.items():
        if have_env.get(k, "") != v:
            out.append({"where": "ollama env", "key": k, "want": v or "(unset)", "have": have_env.get(k) or "(unset)"})
    srv = ollama.server_env() if version else None
    for k, v, have in ollama.server_needs_restart(s, srv):
        out.append({"where": "ollama", "key": k, "want": v or "(default)", "have": have or "(default)"})
    eff = ollama.ctx(s)
    if model_loaded and model_loaded.get("context") and model_loaded["context"] != eff:
        out.append({"where": "model", "key": "loaded context", "want": str(eff), "have": str(model_loaded["context"])})
    want_gpu = system.wanted_gpu_mb(s)  # 0 where the machine has no GPU limit to set
    have_gpu = system.gpu_limit_mb() if want_gpu else None
    if want_gpu and have_gpu != want_gpu:
        out.append({"where": "gpu", "key": "iogpu.wired_limit_mb", "want": str(want_gpu),
                    "have": str(have_gpu or "macOS default")})
    return out


_RECENT = {}  # remote_view -> (when, payload)
_RECENT_LOCK = threading.Lock()


def recent(remote_view=False, max_age=3):
    """The last payload if it is fresh enough, else a new one. The window polls status every 2 s,
    so panels built from it (Overview) cost nothing extra."""
    with _RECENT_LOCK:
        when, payload = _RECENT.get(remote_view, (0, None))
    if payload is not None and time.time() - when <= max_age:
        return payload
    return status(remote_view)


def status(remote_view=False):
    out = _status(remote_view)
    with _RECENT_LOCK:
        _RECENT[remote_view] = (time.time(), out)
    return out


def _without_folders(s):
    """The settings for a linked machine: the names of the chat repos, not where they are."""
    return dict(s, chat_repos={name: {"base": (repo or {}).get("base") or "main"}
                               for name, repo in (s.get("chat_repos") or {}).items()})


def _status(remote_view=False):
    s = settings()
    version = ollama.version(s)
    loaded = ollama.loaded(s) if version else []
    model_loaded = next((m for m in loaded if m["name"] == s["model"]), None)
    mem = system.memory_info()
    ll = llama.status(s)
    foreign = ollama.foreign_server(s) if version else None
    srv = ollama.server_env() if version else None
    cards = []
    for c in registry.COMPONENTS:
        if remote_view and c.scope != "engine":
            continue
        try:
            info = c.status(s)
        except Exception as e:  # one broken card must not break the window
            info = {"running": False, "detail": "error: %s" % e}
        cards.append(dict(info, key=c.key, label=c.label, icon=c.icon, scope=c.scope))
    out = {
        "version": VERSION,
        "machine": machine_name(),
        "mac": system.mac_info(),
        "features": sorted(P.features),
        "remote": remote_view,
        "caps": registry.caps(remote_view),
        "settings": _without_folders(s) if remote_view else s,
        "cards": cards,
        "loaded": loaded,
        "memory": mem,
        "context": {"requested": int(s["context"]), "model_max": ollama.model_max_context(s, s["model"]),
                    "effective": ollama.ctx(s)},
        "foreign_ollama": dict(foreign, message=ollama.foreign_message(s, foreign)) if foreign else None,
        "network_exposed": bool(srv) and "0.0.0.0" in srv.get("OLLAMA_HOST", ""),
        "llama": ll,
        "engine_conflict": engines.conflict(loaded, ll, mem["total_mb"]),
        "alerts": alerts.active(remote_view),
        "job": JOB.snapshot(),
    }
    if s.get("chat_enabled") and (not remote_view or s.get("chat_remote")):  # the same guard as the chat routes
        try:
            out["chat_turns"] = chat_store.attention()
        except sqlite3.Error as e:  # a chat database in trouble must not break the window
            print("Brumesse: can't read the chats: %s" % e, file=sys.stderr, flush=True)
    if not remote_view:
        out.update({
            "drift": drift(s, version, model_loaded),
            "awake": system.awake_state(),
            "login": lifecycle.login_state(),
            "runner": remote.runner_state(),
            "links": remote.links(),
        })
    return out
