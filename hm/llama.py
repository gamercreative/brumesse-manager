"""llama.cpp: presets (one llama-server command each), the running server, benchmarks.

The server runs detached and keeps running when the app quits. The manager remembers which
preset it started and whether you want it running, so the watchdog (lifecycle.py) can bring it
back after a crash but never fights you when you stop it.
"""
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import urllib.error

from . import paths
from .config import machine_name, save_settings, settings
from .registry import ARG_RULES, action, component
from .util import get_json, http_json, read_json, run, tail, write_json

# One preset = one llama-server command. Empty values mean "leave the flag out" (server default).
PRESET_DEFAULTS = {
    "model": "", "mmproj": "", "alias": "", "host": "127.0.0.1", "port": 8080, "api_key": "",
    "ctx": 32768, "parallel": 1, "jinja": True, "flash_attn": "on",
    "cache_k": "f16", "cache_v": "f16", "gpu_layers": "",
    "load_mode": "", "lazy_mode": "", "engram_cpu": False,
    "mtp": False, "mtp_n": 2, "reasoning": "",
    "temp": "", "top_p": "", "top_k": "", "min_p": "", "presence_penalty": "", "repeat_penalty": "",
    "extra_args": "", "source": "",
}
CACHE_TYPES = ["f16", "bf16", "f32", "q8_0", "q5_1", "q5_0", "q4_1", "q4_0", "iq4_nl"]
SAMPLING_FLAGS = [("--temp", "temp"), ("--top-p", "top_p"), ("--top-k", "top_k"), ("--min-p", "min_p"),
                  ("--presence-penalty", "presence_penalty"), ("--repeat-penalty", "repeat_penalty")]
RE_LLAMA_SERVER = r"^([^ ]*/)?llama-server( |$)"


def _blank(v):
    return v is None or str(v).strip() == ""


def arg_value(cmd, *flags):
    """Value after the first of `flags` in a command line (string) or argv (list)."""
    toks = cmd.split() if isinstance(cmd, str) else cmd
    for i, t in enumerate(toks[:-1]):
        if t in flags:
            return toks[i + 1]
    return None


# ---------------------------------------------------------------- state (which preset, do we want it up)

def load_state():
    return read_json(paths.LLAMA_STATE, {})


def save_state(**changes):
    st = load_state()
    st.update(changes)
    write_json(paths.LLAMA_STATE, st)
    return st


# ---------------------------------------------------------------- presets

def binary(s=None):
    s = s or settings()
    if s.get("llama_server"):
        p = os.path.expanduser(s["llama_server"])
        return p if os.access(p, os.X_OK) else None
    found = shutil.which("llama-server")
    if found:
        return found
    for c in ("/opt/homebrew/bin/llama-server", os.path.join(paths.HOME, ".homebrew/bin/llama-server"),
              os.path.join(paths.HOME, "llama.cpp/build/bin/llama-server"), "/usr/local/bin/llama-server"):
        if os.access(c, os.X_OK):
            return c
    return None


def presets(s=None):
    s = s or settings()
    return {n: dict(PRESET_DEFAULTS, **v) for n, v in (s.get("llama_presets") or {}).items()}


def get_preset(s, name=None):
    ps = s.get("llama_presets") or {}
    name = name or s.get("llama_preset") or ""
    if name not in ps:
        name = next(iter(ps), "")
    return name, dict(PRESET_DEFAULTS, **ps.get(name, {}))


def clean_preset(values):
    """Coerce a preset coming from the window; raises on values llama-server would reject."""
    p = dict(PRESET_DEFAULTS)
    for k in PRESET_DEFAULTS:
        if k in values:
            p[k] = values[k]

    def as_int(k, lo, hi, blank_ok=False):
        if blank_ok and _blank(p[k]):
            p[k] = ""
            return
        try:
            v = int(float(str(p[k]).strip()))
        except ValueError:
            raise RuntimeError("%s must be a whole number" % k.replace("_", " "))
        if not lo <= v <= hi:
            raise RuntimeError("%s must be between %d and %d" % (k.replace("_", " "), lo, hi))
        p[k] = v

    as_int("port", 1, 65535)
    as_int("ctx", 512, 2097152)
    as_int("parallel", 1, 32)
    as_int("mtp_n", 1, 8)
    as_int("gpu_layers", 0, 999, blank_ok=True)
    for _, k in SAMPLING_FLAGS:
        if _blank(p[k]):
            p[k] = ""
            continue
        try:
            p[k] = int(float(p[k])) if k == "top_k" else float(p[k])
        except ValueError:
            raise RuntimeError("%s must be a number" % k.replace("_", " "))
    for k in ("jinja", "engram_cpu", "mtp"):
        p[k] = bool(p[k])
    for k, choices in (("flash_attn", ("", "on", "off", "auto")), ("lazy_mode", ("", "on", "off", "auto")),
                       ("reasoning", ("", "on", "off", "auto")),
                       ("cache_k", CACHE_TYPES), ("cache_v", CACHE_TYPES)):
        p[k] = str(p[k] or "").strip()
        if k.startswith("cache") and not p[k]:
            p[k] = "f16"
        if p[k] not in choices:
            raise RuntimeError("%s must be one of: %s" % (k.replace("_", " "), ", ".join(c or "(default)" for c in choices)))
    p["load_mode"] = str(p["load_mode"] or "").strip()
    if p["load_mode"] and not re.fullmatch(r"[a-z_-]+", p["load_mode"]):
        raise RuntimeError("load mode looks wrong: %s" % p["load_mode"])
    p["host"] = str(p["host"] or "127.0.0.1").strip()
    if not re.fullmatch(r"[\w.:-]+", p["host"]):
        raise RuntimeError("host looks wrong: %s" % p["host"])
    for k in ("model", "mmproj", "alias", "api_key", "extra_args", "source"):
        p[k] = str(p[k] or "").strip()
    try:
        shlex.split(p["extra_args"])
    except ValueError as e:
        raise RuntimeError("extra arguments: %s" % e)
    return p


def argv(s, p):
    exe = binary(s)
    if not exe:
        raise RuntimeError("llama-server was not found. Install llama.cpp (brew install llama.cpp) or set "
                           "the path to llama-server in Settings.")
    if not p["model"]:
        raise RuntimeError("This preset has no model file yet.")
    a = [exe, "-m", os.path.expanduser(p["model"])]
    if p["mmproj"]:
        a += ["--mmproj", os.path.expanduser(p["mmproj"])]
    if p["alias"]:
        a += ["--alias", p["alias"]]
    a += ["--host", p["host"], "--port", str(p["port"])]
    if p["api_key"]:
        a += ["--api-key", p["api_key"]]
    a += ["-c", str(p["ctx"]), "-np", str(p["parallel"])]
    if p["jinja"]:
        a.append("--jinja")
    if p["flash_attn"]:
        a += ["-fa", p["flash_attn"]]
    if p["cache_k"] != "f16":
        a += ["-ctk", p["cache_k"]]
    if p["cache_v"] != "f16":
        a += ["-ctv", p["cache_v"]]
    if not _blank(p["gpu_layers"]):
        a += ["-ngl", str(p["gpu_layers"])]
    if p["load_mode"]:
        a += ["--load-mode", p["load_mode"]]
    if p["lazy_mode"]:
        a += ["--lazy-mode", p["lazy_mode"]]
    if p["engram_cpu"]:
        a += ["-ot", "per_layer_token_embd=CPU"]
    if p["mtp"]:
        a += ["--spec-type", "draft-mtp", "--spec-draft-n-max", str(p["mtp_n"])]
    if p["reasoning"]:
        a += ["--reasoning", p["reasoning"]]
    for flag, k in SAMPLING_FLAGS:
        if not _blank(p[k]):
            a += [flag, str(p[k])]
    if p["extra_args"]:
        a += shlex.split(p["extra_args"])
    return a


def display_cmd(args):
    """Shell-ready command with the API key hidden, split over lines like a hand-written one."""
    shown = list(args)
    for i, t in enumerate(shown[:-1]):
        if t == "--api-key":
            shown[i + 1] = "•••"
    parts, line, i = [], [shlex.quote(shown[0])], 1
    while i < len(shown):
        tok = [shlex.quote(shown[i])]
        if shown[i].startswith("-") and i + 1 < len(shown) and not shown[i + 1].startswith("-"):
            tok.append(shlex.quote(shown[i + 1]))
            i += 1
        i += 1
        if sum(len(x) + 1 for x in line) + sum(len(x) + 1 for x in tok) > 78 and len(line) > 1:
            parts.append(" ".join(line))
            line = []
        line += tok
    parts.append(" ".join(line))
    return " \\\n  ".join(parts)


def _inside(path, roots):
    real = os.path.realpath(os.path.expanduser(path))
    return any(real == r or real.startswith(r + os.sep) for r in roots)


def check_remote_preset(s, p, old):
    """A linked Mac may tune presets but not reach outside the model folders: model and projector
    files must be in models_dir or Ollama's storage, and extra arguments (which can name any file
    or folder) can only be changed on this Mac."""
    roots = [os.path.realpath(os.path.expanduser(s.get("models_dir") or "~/models")),
             os.path.realpath(paths.OLLAMA_MODELS)]
    for k in ("model", "mmproj"):
        if p[k] and p[k] != (old or {}).get(k, "") and not _inside(p[k], roots):
            raise RuntimeError("From another Mac, %s files must be in %s or Ollama's models." %
                               ("model" if k == "model" else "projector", s.get("models_dir") or "~/models"))
    if p["extra_args"] != ((old or {}).get("extra_args") or ""):
        raise RuntimeError("Extra arguments can only be changed on %s itself." % machine_name())


def save_preset(name, values, old_name=None, make_active=False, remote=False):
    if not ARG_RULES["preset"].match(name or ""):
        raise RuntimeError("Preset names use letters, numbers, spaces and . _ - ( ) : (max 60).")
    p = clean_preset(values)
    s = settings()
    ps = dict(s.get("llama_presets") or {})
    if remote:
        old = ps.get(old_name or name)
        check_remote_preset(s, p, dict(PRESET_DEFAULTS, **old) if old else None)
    active = s.get("llama_preset") or ""
    if old_name and old_name != name:
        if name in ps:
            raise RuntimeError("A preset called %s already exists." % name)
        ps.pop(old_name, None)
        if active == old_name:
            active = name
    ps[name] = {k: v for k, v in p.items() if PRESET_DEFAULTS[k] != v}
    if make_active or active not in ps:
        active = name
    return save_settings(dict(s, llama_presets=ps, llama_preset=active))


def delete_preset(name):
    s = settings()
    ps = dict(s.get("llama_presets") or {})
    ps.pop(name, None)
    active = s.get("llama_preset") or ""
    if active not in ps:
        active = next(iter(ps), "")
    return save_settings(dict(s, llama_presets=ps, llama_preset=active))


# ---------------------------------------------------------------- the running server

def procs():
    _, out = run(["ps", "-axww", "-o", "pid=,rss=,etime=,command="], timeout=10)
    rows = []
    for line in out.splitlines():
        c = line.strip().split(None, 3)
        if len(c) == 4 and c[0].isdigit() and re.match(RE_LLAMA_SERVER, c[3]):
            rows.append({"pid": int(c[0]), "mem_mb": int(c[1]) // 1024 if c[1].isdigit() else 0,
                         "uptime": c[2], "cmd": c[3]})
    return rows


def port_listeners(port):
    _, out = run(["lsof", "-nP", "-iTCP:%d" % int(port), "-sTCP:LISTEN"], timeout=10)
    rows, seen = [], set()
    for line in out.splitlines()[1:]:
        c = line.split()
        if len(c) >= 2 and c[1].isdigit() and c[1] not in seen:
            seen.add(c[1])
            rows.append({"pid": int(c[1]), "name": c[0]})
    return rows


def base_url(host, port):
    h = "127.0.0.1" if host in ("0.0.0.0", "::", "", None) else host
    return "http://%s:%s" % ("[%s]" % h if ":" in h else h, port)


def health(base, key=None):
    try:
        get_json(base + "/health", key)
        return "ready"
    except urllib.error.HTTPError as e:
        return "loading" if e.code == 503 else "error %d" % e.code
    except Exception:
        return "starting"


_PROPS = {}


def props(pid, base, key):
    """n_ctx and the served model name, asked once per server process."""
    if pid in _PROPS:
        return _PROPS[pid]
    out = {}
    try:
        p = get_json(base + "/props", key) or {}
        out["n_ctx"] = p.get("n_ctx") or (p.get("default_generation_settings") or {}).get("n_ctx")
    except Exception:
        pass
    try:
        data = (get_json(base + "/v1/models", key) or {}).get("data") or []
        out["alias"] = data[0].get("id") if data else None
    except Exception:
        pass
    if out.get("n_ctx") or out.get("alias"):
        _PROPS[pid] = out
    return out


def log_stats():
    """Speeds of the last request in the current run's log (llama-server prints them per request)."""
    text = tail(paths.LLAMA_LOG, 800)
    i = text.rfind("=== started")
    if i >= 0:
        text = text[i:]

    def last(rx, digits=1):
        found = re.findall(rx, text)
        return round(float(found[-1]), digits) if found else None

    return {"prompt_tps": last(r"prompt eval time\s*=[^\n]*?([\d.]+) tokens per second"),
            "gen_tps": last(r"(?<!prompt )eval time\s*=[^\n]*?([\d.]+) tokens per second"),
            "accept": last(r"draft acceptance rate\s*=\s*([\d.]+)", 2)}


def status(s=None):
    from . import system
    s = s or settings()
    name, p = get_preset(s)
    exe = binary(s)
    st = {"installed": bool(exe), "binary": exe, "preset": name, "running": False,
          "count": 0, "port": p["port"], "host": p["host"]}
    rows = procs()
    st["count"] = len(rows)
    state = load_state()
    st["watchdog"] = {"want": bool(state.get("want")), "gave_up": bool(state.get("gave_up")),
                      "restarts": len([t for t in state.get("restarts", []) if time.time() - t < 3600])}
    if not rows:
        return st
    proc = next((r for r in rows if (arg_value(r["cmd"], "--port") or "8080") == str(p["port"])), rows[0])
    host = arg_value(proc["cmd"], "--host") or "127.0.0.1"
    port = int(arg_value(proc["cmd"], "--port") or 8080)
    key = arg_value(proc["cmd"], "--api-key")
    base = base_url(host, port)
    h = health(base, key)
    mine = state.get("pid") == proc["pid"]
    try:
        want = " ".join(argv(s, p)) if name else None
    except RuntimeError:
        want = None
    model = arg_value(proc["cmd"], "-m", "--model")
    lan = system.lan_ip() if host in ("0.0.0.0", "::") else None
    ts = system.tailscale_ip() if host in ("0.0.0.0", "::") else None
    st.update({
        "running": True, "pid": proc["pid"], "health": h, "host": host, "port": port,
        "uptime": proc["uptime"], "mem_mb": proc["mem_mb"], "local_url": base + "/v1",
        "lan_url": ("http://%s:%d/v1" % (lan, port)) if lan else None,
        "tailscale_url": ("http://%s:%d/v1" % (ts, port)) if ts else None,
        "bonjour_url": ("http://%s:%d/v1" % (system.bonjour_host(), port)) if host in ("0.0.0.0", "::") else None,
        "running_preset": state.get("preset") if mine else None,
        "differs": bool(want) and (not mine or state.get("preset") != name or want != proc["cmd"]),
        "model_file": os.path.basename(model) if model else None,
        "mtp": arg_value(proc["cmd"], "--spec-draft-n-max") if "--spec-type" in proc["cmd"] else None,
        "cache": "%s/%s" % (arg_value(proc["cmd"], "-ctk", "--cache-type-k") or "f16",
                            arg_value(proc["cmd"], "-ctv", "--cache-type-v") or "f16"),
        "auth": bool(key), "stats": log_stats() if mine else {},
    })
    if h == "ready":
        st.update(props(proc["pid"], base, key))
    if not st.get("n_ctx"):
        c = arg_value(proc["cmd"], "-c", "--ctx-size")
        st["n_ctx"] = int(c) if c and c.isdigit() else None
    return st


def slots(s=None):
    """Live slot occupancy of the running server: [{id, busy, n_ctx, n_tokens}].
    None when the server is down or does not serve /slots."""
    try:
        s = s or settings()
        _, p = get_preset(s)
        data = http_json("http://127.0.0.1:%s/slots" % p["port"], timeout=2)
        if not isinstance(data, list):
            return None
        return [{"id": sl.get("id", sl.get("slot_id")),
                 "busy": sl.get("busy", sl.get("is_processing")),
                 "n_ctx": sl.get("n_ctx"),
                 "n_tokens": sl.get("n_tokens")}
                for sl in data if isinstance(sl, dict)]
    except Exception:
        return None


def server_key():
    """The API key of the running server (for clients on this Mac or a linked one)."""
    rows = procs()
    return arg_value(rows[0]["cmd"], "--api-key") if rows else None


@component("llama", "llama.cpp", 30, icon="chip")
def card(s):
    st = status(s)
    if not st["installed"] and not st["running"]:
        return {"running": False, "detail": "llama-server not found", "missing": True}
    if not st["running"]:
        detail = "stopped · preset %s" % st["preset"] if st["preset"] else "stopped · no preset yet"
        if st["watchdog"]["gave_up"]:
            detail += " · watchdog gave up after repeated crashes"
        return {"running": False, "detail": detail}
    bits = [st.get("running_preset") or st.get("alias") or st.get("model_file") or "llama-server",
            st["health"], ":%s" % st["port"]]
    if (st.get("stats") or {}).get("gen_tps"):
        bits.append("%s tok/s" % st["stats"]["gen_tps"])
    if st["count"] > 1:
        bits.append("%d servers running" % st["count"])
    return {"running": True, "detail": " · ".join(bits), "busy": st["health"] != "ready"}


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def start(log, restart=False, name=None):
    from . import engines
    s = settings()
    name, p = get_preset(s, name)
    if not name:
        raise RuntimeError("There is no llama.cpp preset yet. Create one on the llama.cpp page.")
    args = argv(s, p)
    model = args[2]
    if not os.path.isfile(model):
        raise RuntimeError("Model file not found: %s" % model)
    if p["mmproj"] and not os.path.isfile(os.path.expanduser(p["mmproj"])):
        raise RuntimeError("Vision projector file not found: %s" % p["mmproj"])
    running = procs()
    if running and not restart:
        log("llama.cpp is already running (pid %d). Use Restart to apply preset changes." % running[0]["pid"])
        return
    if running:
        stop(log, by_user=False)
    busy = port_listeners(p["port"])
    if busy:
        raise RuntimeError("Port %d is already in use by %s (pid %d). Pick another port in the preset."
                           % (p["port"], busy[0]["name"], busy[0]["pid"]))
    engines.make_room_for_llama(log, s)
    os.makedirs(paths.LOG_DIR, exist_ok=True)
    with open(paths.LLAMA_LOG, "a") as f:
        f.write("\n=== started %s · preset %s\n=== %s\n\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), name,
                                                              display_cmd(args).replace("\n", " ")))
    logf = open(paths.LLAMA_LOG, "a")
    try:
        proc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True, cwd=paths.HOME)
    finally:
        logf.close()
    threading.Thread(target=proc.wait, daemon=True).start()  # reap it when it exits
    save_state(pid=proc.pid, preset=name, started=time.time(), want=False)
    _PROPS.pop(proc.pid, None)
    log("Started llama-server (pid %d), preset %s. Loading %s..." % (proc.pid, name, os.path.basename(model)))
    base = base_url(p["host"], p["port"])
    t0, said = time.time(), 0
    while time.time() - t0 < 900:
        if proc.poll() is not None:
            raise RuntimeError("llama-server exited with code %s. Last log lines:\n%s"
                               % (proc.returncode, tail(paths.LLAMA_LOG, 12)))
        h = health(base, p["api_key"] or None)
        if h == "ready":
            save_state(want=True, gave_up=False)
            log("llama.cpp is ready after %ds: %s/v1" % (time.time() - t0, base))
            if p["host"] in ("0.0.0.0", "::"):
                from . import system
                for a in system.addresses():
                    log("From other devices (%s): http://%s:%d/v1" % (a["kind"], a["host"], p["port"]))
            return
        if time.time() - t0 > said + 20:
            said += 20
            log("Still loading (%ds, %s)..." % (time.time() - t0, h))
        time.sleep(1)
    raise RuntimeError("llama-server did not become ready within 15 minutes; see the llama log")


def stop(log, by_user=True):
    if by_user:
        save_state(want=False)
    rows = procs()
    if not rows:
        log("llama.cpp is not running.")
        return
    for r in rows:
        log("Stopping llama-server (pid %d)..." % r["pid"])
        try:
            os.kill(r["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(30):
        if not any(_alive(r["pid"]) for r in rows):
            break
        time.sleep(0.5)
    for r in rows:
        if _alive(r["pid"]):
            log("pid %d did not stop in 15s; force-killing it." % r["pid"])
            try:
                os.kill(r["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
    log("llama.cpp stopped.")


def use(log, name):
    s = settings()
    if name not in (s.get("llama_presets") or {}):
        raise RuntimeError("No preset called %s" % name)
    if s.get("llama_preset") != name:
        save_settings(dict(s, llama_preset=name))
        log("Default preset: %s" % name)
    start(log, restart=True, name=name)


action("start:llama", scope="engine", label="Start llama.cpp")(lambda log: start(log))
action("restart:llama", scope="engine", label="Restart llama.cpp")(lambda log: start(log, restart=True))
action("stop:llama", scope="engine", label="Stop llama.cpp")(lambda log: stop(log))
action("llama:use", scope="engine", arg="preset", label="Start preset")(use)
