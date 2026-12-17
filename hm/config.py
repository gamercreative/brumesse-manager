"""Settings: built-in defaults < config.json "defaults" < config.json "machines.<this machine>".

config.json lives outside the repo (paths.CONFIG_PATH), so git never touches it. It keeps the
shared "defaults" + "machines.<name>" layout, so one file can still be copied between machines:
only values that differ from the defaults are written under this machine's name.
Anything secret (pairing keys) lives in the state folder instead, never in this file.
"""
import json
import os
import sys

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
    # linking machines: this one answers a configurator (the Air) on runner_bind:runner_port when enabled
    "runner_enabled": False,
    "runner_port": 8766,
    "runner_bind": "",  # an address, or "tailscale"; empty: the platform's default (see remote.py)
    # chat
    "chat_enabled": False,
    "chat_remote": False,
    "chat_allow_full": False,
    "chat_repos": {},
}


machine_name = Cached(lambda: P.machine_name(), 300)  # LocalHostName on macOS, the hostname elsewhere


def _from_git():
    """config.json as last committed, for a checkout where git deleted it when it was untracked."""
    code, rev = run(["git", "-C", paths.PROJECT_DIR, "log", "-1", "--format=%H", "--", "config.json"], timeout=10)
    if code != 0 or not rev:
        return None
    for ref in (rev, rev + "^"):  # the last commit either changed the file or removed it
        code, text = run(["git", "-C", paths.PROJECT_DIR, "show", "%s:config.json" % ref], timeout=10)
        if code == 0:
            try:
                return json.loads(text)
            except ValueError:
                return None
    return None


def migrate_config():
    """Move settings out of the repo, once. Never overwrites: the new file wins if it exists.
    Returns where the settings came from, or None."""
    if os.path.exists(paths.CONFIG_PATH):
        return None
    if os.path.exists(paths.LEGACY_CONFIG_PATH):
        with open(paths.LEGACY_CONFIG_PATH) as f:
            data = json.load(f)
        write_json(paths.CONFIG_PATH, data)
        os.replace(paths.LEGACY_CONFIG_PATH, paths.LEGACY_CONFIG_PATH + ".moved")
        source = paths.LEGACY_CONFIG_PATH
    else:
        data = _from_git()
        if data is None:
            return None
        write_json(paths.CONFIG_PATH, data)
        source = "git history"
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
    cfg = load_config()
    base = base_settings(cfg)
    overrides = {k: v for k, v in new_effective.items() if k in base and base.get(k) != v}
    cfg.setdefault("machines", {})[machine_name()] = overrides
    cfg.setdefault("_help", "Brumesse settings. Per-machine changes live under machines.<name>; "
                            "the manager writes there when you press Save.")
    write_json(paths.CONFIG_PATH, cfg)
    return settings()


def update_settings(**changes):
    return save_settings(dict(settings(), **changes))
