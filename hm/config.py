"""Settings: built-in defaults < config.json "defaults" < config.json "machines.<this Mac>".

config.json is shared by all your Macs (git, iCloud Drive). Only values that differ from the
defaults are written under this Mac's name, so a setting changed on the Air never moves the Pro.
Anything secret (pairing keys) lives in the per-Mac state folder instead, never in this file.
"""
import json
import os
import shutil

from . import paths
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
    # linking Macs: this Mac answers a configurator (the Air) on runner_port when enabled
    "runner_enabled": False,
    "runner_port": 8766,
}


def _machine_name():
    code, out = run(["scutil", "--get", "LocalHostName"], timeout=5)
    return out if code == 0 and out else os.uname().nodename.split(".")[0]


machine_name = Cached(_machine_name, 300)


def load_config():
    try:
        with open(paths.CONFIG_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        if os.path.exists(paths.CONFIG_EXAMPLE_PATH):
            shutil.copyfile(paths.CONFIG_EXAMPLE_PATH, paths.CONFIG_PATH)
            with open(paths.CONFIG_PATH) as f:
                return json.load(f)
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
    """Store only the values that differ from the defaults, under this Mac's name."""
    cfg = load_config()
    base = base_settings(cfg)
    overrides = {k: v for k, v in new_effective.items() if k in base and base.get(k) != v}
    cfg.setdefault("machines", {})[machine_name()] = overrides
    cfg.setdefault("_help", "Shared settings for every Mac. Per-Mac changes live under "
                            "machines.<LocalHostName>; the manager writes there when you press Save.")
    write_json(paths.CONFIG_PATH, cfg)
    return settings()


def update_settings(**changes):
    return save_settings(dict(settings(), **changes))
