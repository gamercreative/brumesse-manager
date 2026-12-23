"""Settings: built-in defaults < config.json "defaults" < config.json "machines.<this machine>".

config.json lives outside the repo (paths.CONFIG_PATH), so git never touches it. It keeps the
shared "defaults" + "machines.<name>" layout, so one file can still be copied between machines:
only values that differ from the defaults are written under this machine's name.
Anything secret (pairing keys) lives in the state folder instead, never in this file.
"""
import contextlib
import fcntl
import json
import os
import sys
import threading

from . import paths
from .platform import P
from .util import Cached, run, write_json

DEFAULTS = {
    # Ollama + Hermes
    "model": "qwen3.5:9b",
    "context": 32768,
    "compression_threshold": 0.75,
    "flash_attention": True,
    "kv_cache_type": "q8_0",
    "keep_alive": "30m",
    "num_parallel": 1,
    "max_loaded_models": 1,
    "gpu_percent": 0,
    "ollama_api": "http://127.0.0.1:11434",
    # Hermes: "ollama" = the Ollama model above; "endpoint" = any OpenAI-compatible URL
    # (for example the Pro's llama.cpp, used from the Air)
    "hermes_backend": "ollama",
    "hermes_endpoint": "",
    "hermes_endpoint_model": "",
    "hermes_endpoint_ctx": 32768,
    # llama.cpp
    "llama_server": "",
    "models_dir": "~/models",
    "llama_preset": "",
    "llama_presets": {},
    "exclusive_engines": True,
    # start / stop / keep alive
    "start_all": ["ollama", "model", "gateway"],
    "start_all_on_launch": False,
    "watchdog": True,
    # health: alert when hotter than this (°C) for 5 minutes, or with less free disk (GB); 0: no alert
    "alert_temp": 95,
    "alert_disk_gb": 10,
    "alert_job_minutes": 20,  # a chat job without a sign of life for this long; 0: no alert
    "notify": True,  # also as a notification of the OS, where it has them
    "rules": [],     # "when this, do that": see rules.py
    # logbook: sort the logs into patterns, and let a local model explain what plain code can't name
    "logbook_enabled": True,
    "reports_enabled": False,
    "reports_endpoint": "",  # an id from clients.endpoints(); empty: a model that already runs on this machine
    # linking machines: this one answers a configurator (the Air) on runner_bind:runner_port when enabled
    "runner_enabled": False,
    "runner_port": 8766,
    "runner_bind": "",  # an address, "lan" or "tailscale"; empty: the platform's default (see remote.py)
    # chat
    "chat_enabled": False,
    "chat_remote": False,
    "chat_allow_full": False,
    "chat_repos": {},
}


machine_name = Cached(lambda: P.machine_name(), 300)  # LocalHostName on macOS, the hostname elsewhere

_LOCK = threading.RLock()
_HELD = {"depth": 0, "fd": None}


@contextlib.contextmanager
def settings_lock():
    """Hold this around the whole "read the settings, change them, save them".

    Without it two saves at the same moment start from the same file, and the second undoes the
    first. Keeps out other threads (RLock) and other processes, such as manager.py in a terminal
    (flock on <config.json>.lock). Re-entrant."""
    with _LOCK:
        if _HELD["depth"] == 0:
            os.makedirs(os.path.dirname(paths.CONFIG_PATH), exist_ok=True)
            fd = os.open(paths.CONFIG_PATH + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except BaseException:
                os.close(fd)
                raise
            _HELD["fd"] = fd
        _HELD["depth"] += 1
        try:
            yield
        finally:
            _HELD["depth"] -= 1
            if _HELD["depth"] == 0:
                os.close(_HELD["fd"])  # closing the file lets go of the flock
                _HELD["fd"] = None


_NOT_IN_GIT = set()  # (folder, machine) already looked up: settings are read every few seconds


def _from_git():
    """config.json as last committed, for a checkout where git deleted it when it was untracked.
    Only when this machine is in it: anywhere else it would bring back someone else's settings."""
    machine = machine_name()
    if (paths.PROJECT_DIR, machine) in _NOT_IN_GIT:
        return None
    code, rev = run(["git", "-C", paths.PROJECT_DIR, "log", "-1", "--format=%H", "--", "config.json"], timeout=10)
    if code == 124:
        return None  # git timed out: ask again next time
    for ref in (rev, rev + "^") if code == 0 and rev else ():  # the last commit changed the file or removed it
        code, text = run(["git", "-C", paths.PROJECT_DIR, "show", "%s:config.json" % ref], timeout=10)
        if code == 0:
            try:
                data = json.loads(text)
            except ValueError:
                break
            if isinstance(data, dict) and machine in (data.get("machines") or {}):
                return data
            break
    _NOT_IN_GIT.add((paths.PROJECT_DIR, machine))
    return None


def migrate_config():
    """Move settings out of the repo, once. Never overwrites: the new file wins if it exists.
    Returns where the settings came from, or None."""
    if os.path.exists(paths.CONFIG_PATH):
        return None
    legacy = os.path.exists(paths.LEGACY_CONFIG_PATH)
    data = None if legacy else _from_git()
    if not legacy and data is None:
        return None  # nothing to move, and only reading settings must not create files
    with settings_lock():
        if os.path.exists(paths.CONFIG_PATH):
            return None  # another thread or process was faster
        if legacy:
            with open(paths.LEGACY_CONFIG_PATH) as f:
                data = json.load(f)
        write_json(paths.CONFIG_PATH, data)
        if legacy:
            os.replace(paths.LEGACY_CONFIG_PATH, paths.LEGACY_CONFIG_PATH + ".moved")
    source = paths.LEGACY_CONFIG_PATH if legacy else "git history"
    print("Brumesse: settings moved from %s to %s" % (source, paths.CONFIG_PATH), file=sys.stderr)
    return source


def load_config():
    if not os.path.exists(paths.CONFIG_PATH):
        migrate_config()
    try:
        with open(paths.CONFIG_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"defaults": {}, "machines": {}}


def base_settings(cfg=None):
    cfg = cfg or load_config()
    eff = dict(DEFAULTS)
    eff.update(cfg.get("defaults", {}))
    return eff


def settings():
    cfg = load_config()
    eff = base_settings(cfg)
    eff.update(cfg.get("machines", {}).get(machine_name(), {}))
    return eff


def save_settings(new_effective):
    """Store only the values that differ from the defaults, under this machine's name."""
    with settings_lock():
        cfg = load_config()
        base = base_settings(cfg)
        overrides = {k: v for k, v in new_effective.items() if k in base and base.get(k) != v}
        cfg.setdefault("machines", {})[machine_name()] = overrides
        cfg.setdefault("_help", "Brumesse settings. Per-machine changes live under machines.<name>; "
                                "the manager writes there when you press Save.")
        write_json(paths.CONFIG_PATH, cfg)
        return settings()


def update_settings(**changes):
    with settings_lock():
        return save_settings(dict(settings(), **changes))
