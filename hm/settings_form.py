"""The Settings page as a form panel. Read-only for a linked machine: its settings can only be
changed on that machine itself (the form says so and the save route isn't reachable remotely)."""
from . import lifecycle, llama, ollama, status
from .config import machine_name, save_settings, settings, settings_lock
from .platform import P
from .registry import page, panel
from .util import http_json

page("settings", "Settings", "sliders", 80)

CONTEXTS = [(8192, "8k"), (16384, "16k"), (32768, "32k"), (49152, "48k"), (65536, "64k"), (98304, "96k"), (131072, "128k")]
COMPACT = [(0.5, "50% of context"), (0.6, "60%"), (0.7, "70%"), (0.75, "75%"), (0.8, "80%")]
KV = [("f16", "f16 (most memory)"), ("q8_0", "q8_0 (half)"), ("q4_0", "q4_0 (least)")]
START_ALL = [("ollama", "Ollama"), ("model", "Ollama model"), ("llama", "llama.cpp"), ("gateway", "Hermes gateway"),
             ("desktop", "Hermes desktop")]


# What the form may change, and how each value is checked. Anything else in a POST is ignored.
def _int(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError("expected a whole number from %d to %d" % (lo, hi))
        return int(v)
    return check


def _choice(values):
    def check(v):
        if v not in values:
            raise ValueError("expected one of %s" % ", ".join(map(str, values)))
        return v
    return check


def _text(v):
    if not isinstance(v, str) or len(v) > 500 or "\n" in v:
        raise ValueError("expected one line of text")
    return v.strip()


def _bool(v):
    if not isinstance(v, bool):
        raise ValueError("expected on or off")
    return v


def _start_all(v):
    keys = [k for k, _ in START_ALL]
    if not isinstance(v, list) or any(x not in keys for x in v):
        raise ValueError("expected some of %s" % ", ".join(keys))
    return v


CHECKS = {
    "context": _choice([v for v, _ in CONTEXTS]), "compression_threshold": _choice([v for v, _ in COMPACT]),
    "kv_cache_type": _choice([v for v, _ in KV]), "keep_alive": _text, "num_parallel": _int(1, 8),
    "max_loaded_models": _int(1, 4), "gpu_percent": _int(0, 90), "flash_attention": _bool,
    "hermes_backend": _choice(["ollama", "endpoint"]), "llama_server": _text, "models_dir": _text,
    "exclusive_engines": _bool, "start_all": _start_all, "start_all_on_launch": _bool, "watchdog": _bool,
    "model": _text,
}


def save(values):
    with settings_lock():
        new = dict(settings())
        for key, check in CHECKS.items():
            # An unchanged value always passes: it may be one set elsewhere that the form's choices
            # don't list (a 40k context from the terminal), and saving other fields must still work.
            if key in values and values[key] is not None and values[key] != new.get(key):
                try:
                    new[key] = check(values[key])
                except ValueError as e:
                    raise ValueError("%s: %s" % (key, e))
        new["keep_alive"] = new["keep_alive"] or "30m"
        new["models_dir"] = new["models_dir"] or "~/models"
        save_settings(new)
    return "Saved to config.json for %s." % machine_name()


def _options(pairs):
    return [{"value": v, "label": l} for v, l in pairs]


def _ollama_models(s):
    try:
        return sorted(m["name"] for m in http_json(s["ollama_api"] + "/api/tags", timeout=2).get("models", []))
    except Exception:  # Ollama stopped: the form still shows the saved model
        return []


@panel("settings", "settings", "form", "", 10, refresh=0, save=save)
def settings_form(s, remote):
    st = status.recent(remote)
    models = _ollama_models(s) or [s["model"]]
    ctx, th = ollama.ctx(s), float(s["compression_threshold"])
    binary = llama.binary(s)
    endpoint = s.get("hermes_backend") == "endpoint"
    hermes = [
        {"key": "model", "label": "Model Hermes uses (Ollama)", "type": "select",
         "options": _options([(m, m) for m in models])},
        {"key": "context", "label": "Context window", "type": "select", "options": _options(CONTEXTS)},
        {"key": "compression_threshold", "label": "Compact conversation at", "type": "select", "options": _options(COMPACT),
         "hint": "Hermes compacts at about %dk tokens" % round(ctx * th / 1024)},
        {"key": "kv_cache_type", "label": "KV cache precision", "type": "select", "options": _options(KV)},
        {"key": "keep_alive", "label": "Keep model loaded for", "type": "text", "placeholder": "30m, 2h, or forever"},
        {"key": "num_parallel", "label": "Parallel requests", "type": "number", "min": 1, "max": 8},
        {"key": "max_loaded_models", "label": "Max loaded models", "type": "number", "min": 1, "max": 4},
    ]
    if "gpu_limit" in P.features:
        hermes.append({"key": "gpu_percent", "label": "GPU share of RAM (%)", "type": "number", "min": 0, "max": 90,
                       "placeholder": "0 = macOS default"})
    hermes += [
        {"key": "flash_attention", "label": "Flash attention", "type": "toggle"},
        {"key": "hermes_backend", "label": "Hermes uses", "type": "select",
         "options": _options([("ollama", "the Ollama model above"), ("endpoint", "an endpoint (set on the Clients page)")]),
         "hint": "Endpoint: %s · %s · change it on the Clients page" % (s.get("hermes_endpoint") or "not set",
                                                                        s.get("hermes_endpoint_model") or "")
         if endpoint else ""},
    ]
    engines = [
        {"key": "llama_server", "label": "llama-server program", "type": "text", "mono": True,
         "placeholder": "found automatically: %s" % binary if binary else "not found: enter the full path to llama-server"},
        {"key": "models_dir", "label": "GGUF models folder", "type": "text", "mono": True, "placeholder": "~/models"},
        {"key": "exclusive_engines", "label": "One engine at a time", "type": "toggle", "wide": True,
         "hint": "Starting llama.cpp unloads Ollama's models; loading an Ollama model stops llama.cpp. "
                 "Keeps two big models from sharing memory."},
    ]
    start_all = [(k, l) for k, l in START_ALL if k != "desktop" or "hermes_desktop" in P.features]
    startup = [
        {"key": "start_all", "label": "“Start all” starts", "type": "checks", "options": _options(start_all), "wide": True},
        {"key": "start_all_on_launch", "label": "Run Start all when Brumesse starts", "type": "toggle",
         "hint": "together with starting at login, this brings everything up after a restart"},
        {"key": "watchdog", "label": "Watchdog", "type": "toggle",
         "hint": "restarts llama.cpp, Ollama and the Hermes gateway when they crash or hang; gives up after 3 "
                 "failed tries, and never restarts what you stopped"},
    ]
    values = {f["key"]: s.get(f["key"]) for g in (hermes, engines, startup) for f in g}
    return {"title": "Settings for %s" % st["machine"], "readonly": remote,
            "readonly_note": "These are %s's settings. They can only be changed on that machine itself." % st["machine"],
            "groups": [{"title": "Ollama and Hermes", "fields": hermes}, {"title": "Engines", "fields": engines},
                       {"title": "Startup", "fields": startup}],
            "values": values,
            "buttons": [{"label": "Save & apply", "then": "apply", "primary": True, "icon": "check"},
                        {"label": "Save only"}]}


@panel("settings", "login", "actions", "Start at login", 20, remote=False, refresh=5, needs="autostart")
def login(s, remote):
    st = lifecycle.login_state()
    if not st.get("supported"):
        return {"items": [{"title": "Not set up yet", "text": st.get("hint", "")}]}
    text = st.get("hint", "")
    return {"items": [{"title": "On" if st["enabled"] else "Off", "on": st["enabled"], "text": text,
                       "buttons": [{"action": "login:off" if st["enabled"] else "login:on",
                                    "label": "Turn off" if st["enabled"] else "Turn on", "primary": not st["enabled"]}]}]}
