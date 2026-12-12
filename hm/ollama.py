"""Ollama: the app's server, the model Hermes uses, and the model library.

The manager only ever loads or unloads models in the Ollama *app's* own server. If another
`ollama serve` answers on the same port, it refuses (it would otherwise change someone else's
server and Hermes would silently use the wrong one).
"""
import datetime
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request

from . import paths
from .config import save_settings, settings
from .registry import action, component
from .util import http_json, run

OLLAMA_BUNDLE_ID = "com.electron.ollama"

# Process patterns, anchored to the start of the command line (the executable path). Unanchored
# `pkill -f "Ollama.app/Contents"` also killed any shell or editor whose arguments merely
# mentioned that path. These are POSIX EREs that work for both pgrep/pkill and Python re.
RE_OLLAMA_APP_ANY = r"^[^ ]*/Ollama\.app/Contents/"
RE_OLLAMA_MAIN = r"^[^ ]*/Ollama\.app/Contents/MacOS/Ollama( |$)"
RE_OLLAMA_APP_SERVER = r"^[^ ]*/Ollama\.app/Contents/Resources/ollama serve( |$)"


def ollama_bin():
    import shutil
    return shutil.which("ollama") or "/usr/local/bin/ollama"


# ---------------------------------------------------------------- context and keep-alive

_MAX_CTX = {}


def model_max_context(s, model):
    """The model's trained context window from Ollama (/api/show), cached per model."""
    if model in _MAX_CTX:
        return _MAX_CTX[model]
    try:
        info = http_json(s["ollama_api"] + "/api/show", {"model": model}).get("model_info") or {}
    except Exception:
        return None
    m = next((int(v) for k, v in info.items() if k.endswith(".context_length")), None)
    if m:
        _MAX_CTX[model] = m
    return m


def ctx(s, model=None):
    """Context actually used: the setting, capped at what the model supports. Asking for more
    makes Ollama silently cap it while Hermes still thinks it has the full window, so long chats
    lose their beginning (system prompt included) before Hermes compacts."""
    m = model_max_context(s, model or s["model"])
    return min(int(s["context"]), m) if m else int(s["context"])


FOREVER = float("inf")


def duration_seconds(v):
    """Seconds for a keep-alive value: Go durations ("30m", "1h30m0s"), plain integers (seconds),
    or "-1"/"forever". Negative or absurdly long means forever."""
    v = str(v).strip().lower()
    if v in ("forever", "never", "inf", "infinite"):
        return FOREVER
    if re.fullmatch(r"-?\d+", v):
        n = int(v)
        return FOREVER if n < 0 else n
    neg = v.startswith("-")
    total = 0.0
    for num, unit in re.findall(r"([\d.]+)(ns|us|µs|ms|s|m|h)", v):
        total += float(num) * {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600}[unit]
    if neg or total > 10 * 365 * 86400:  # Go prints "forever" as ~292 years
        return FOREVER
    return total


def keep_alive_for_api(v):
    """Ollama's API rejects "-1" (no unit); send numbers as numbers and forever as -1."""
    if duration_seconds(v) == FOREVER:
        return -1
    return int(v) if re.fullmatch(r"\d+", str(v).strip()) else str(v).strip()


def keep_alive_for_env(v):
    return "-1" if duration_seconds(v) == FOREVER else str(v).strip()


def unload_text(expires):
    """'kept loaded' / 'unloads in 12m' from Ollama's expires_at."""
    if not expires:
        return ""
    m = re.match(r"(\d{4})-(\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?", expires)
    if not m:
        return ""
    if int(m.group(1)) > 2100:
        return "kept loaded"
    iso = "%s-%s.%s%s" % (m.group(1), m.group(2), (m.group(3) or "0")[:6].ljust(6, "0"),
                          (m.group(4) or "+00:00").replace("Z", "+00:00"))
    left = (datetime.datetime.fromisoformat(iso) - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
    if left <= 0:
        return "unloading"
    return "unloads in %dm" % max(1, round(left / 60)) if left < 5400 else "unloads in %.1fh" % (left / 3600)


# ---------------------------------------------------------------- server settings (env, app db)

def desired_env(s):
    return {
        "OLLAMA_CONTEXT_LENGTH": str(ctx(s)),
        "OLLAMA_KEEP_ALIVE": keep_alive_for_env(s["keep_alive"]),
        "OLLAMA_NUM_PARALLEL": str(s["num_parallel"]),
        "OLLAMA_MAX_LOADED_MODELS": str(s["max_loaded_models"]),
        "OLLAMA_FLASH_ATTENTION": "1" if s["flash_attention"] else "",
        "OLLAMA_KV_CACHE_TYPE": s["kv_cache_type"] if s["kv_cache_type"] != "f16" else "",
    }


def launchctl_env(keys):
    return {k: run(["launchctl", "getenv", k])[1] for k in keys}


def server_env():
    """Settings the running Ollama server actually started with (from its log)."""
    log = paths.LOGS["ollama"]
    if not os.path.exists(log):
        return None
    with open(log, encoding="utf-8", errors="replace") as f:
        for _, line in zip(range(200), f):
            if "server config" in line:
                return dict(re.findall(r"(OLLAMA_[A-Z_]+):(\S*)", line))
    return None


def server_needs_restart(s, srv):
    """Settings that only take effect when the Ollama server restarts."""
    if not srv:
        return []
    want = {"OLLAMA_FLASH_ATTENTION": "true" if s["flash_attention"] else "false",
            "OLLAMA_KV_CACHE_TYPE": s["kv_cache_type"] if s["kv_cache_type"] != "f16" else "",
            "OLLAMA_CONTEXT_LENGTH": str(ctx(s))}
    out = [(k, v, srv[k]) for k, v in want.items() if k in srv and srv[k] != v]
    if "OLLAMA_KEEP_ALIVE" in srv and duration_seconds(srv["OLLAMA_KEEP_ALIVE"]) != duration_seconds(s["keep_alive"]):
        out.append(("OLLAMA_KEEP_ALIVE", keep_alive_for_env(s["keep_alive"]), srv["OLLAMA_KEEP_ALIVE"]))
    return out


# The Ollama app stores its own settings (context slider, network exposure, ...) in this SQLite
# file and starts its server with them, overriding OLLAMA_CONTEXT_LENGTH from launchctl. Hermes
# talks to Ollama's OpenAI-compatible endpoint, which ignores the num_ctx Hermes sends, so this
# value decides the context Hermes's requests really run at.
def app_context():
    try:
        con = sqlite3.connect("file:%s?mode=ro" % paths.OLLAMA_APP_DB, uri=True, timeout=2)
        try:
            row = con.execute("SELECT context_length FROM settings WHERE id = 1").fetchone()
        finally:
            con.close()
        return int(row[0]) if row else None
    except Exception:
        return None


def set_app_context(log, value):
    """Only while the app is quit, or it would overwrite the change on its next save."""
    if run(["pgrep", "-f", RE_OLLAMA_MAIN])[0] == 0:
        raise RuntimeError("Quit the Ollama app before changing its context setting")
    cur = app_context()
    if cur is None or cur == value:
        return
    con = sqlite3.connect(paths.OLLAMA_APP_DB, timeout=5)
    try:
        con.execute("UPDATE settings SET context_length = ? WHERE id = 1", (int(value),))
        con.commit()
    finally:
        con.close()
    log("Ollama app context setting: %s -> %s" % (cur, value))


def apply_env(log):
    for k, v in desired_env(settings()).items():
        run(["launchctl", "setenv", k, v] if v else ["launchctl", "unsetenv", k])
    log("Ollama environment set (takes effect when Ollama restarts).")


# ---------------------------------------------------------------- who answers on the port

def api_port(s):
    return urllib.parse.urlparse(s["ollama_api"]).port or 11434


def app_server_pid():
    """pid of the Ollama app's own server (not a standalone `ollama serve`)."""
    code, out = run(["pgrep", "-f", RE_OLLAMA_APP_SERVER])
    return int(out.split()[0]) if code == 0 and out else None


def listeners(s):
    code, out = run(["lsof", "-nP", "-iTCP:%d" % api_port(s), "-sTCP:LISTEN"], timeout=10)
    rows, seen = [], set()
    for line in out.splitlines()[1:]:
        c = line.split()
        if len(c) < 9 or not c[1].isdigit():
            continue
        key = (c[1], c[4], c[8])
        if key in seen:
            continue
        seen.add(key)
        cmd = run(["ps", "-o", "command=", "-p", c[1]])[1]
        rows.append({"pid": int(c[1]), "family": c[4], "address": c[8], "command": cmd[:160],
                     "app": "Ollama.app/Contents/" in cmd})
    return rows


def foreign_server(s):
    """Another Ollama server (not the app's) listening on our port, or None.
    takes_api: True when requests to ollama_api reach it instead of the app. A server bound to
    127.0.0.1 wins IPv4 loopback traffic over the app's wildcard IPv6 listener, which is how a
    test backend's `ollama serve` silently hijacked Hermes."""
    rows = listeners(s)
    foreign = [r for r in rows if not r["app"]]
    if not foreign:
        return None
    host = urllib.parse.urlparse(s["ollama_api"]).hostname or ""
    family = "IPv6" if ":" in host else "IPv4"
    takes = any(r["family"] == family for r in foreign) or not any(r["app"] for r in rows)
    f = next((r for r in foreign if r["family"] == family), foreign[0])
    return {"pid": f["pid"], "address": f["address"], "command": f["command"], "takes_api": takes}


def foreign_message(s, f):
    return ("Another Ollama server (pid %d: %s) is listening on %s, so requests to %s reach it "
            "instead of the Ollama app. Hermes would use that server too. Stop it, or start it on "
            "another port (OLLAMA_HOST=127.0.0.1:%d ollama serve)."
            % (f["pid"], f["command"], f["address"], s["ollama_api"], api_port(s) + 1))


def require_app_answers(s):
    f = foreign_server(s)
    if f and f["takes_api"]:
        raise RuntimeError(foreign_message(s, f))


def api_server_pid(s):
    """pid of whichever process answers ollama_api (a specific bind in the same address family
    wins over a wildcard one)."""
    rows = listeners(s)
    host = urllib.parse.urlparse(s["ollama_api"]).hostname or ""
    family = "IPv6" if ":" in host else "IPv4"
    same = [r for r in rows if r["family"] == family] or rows
    same.sort(key=lambda r: r["address"].startswith("*"))
    return same[0]["pid"] if same else None


def version(s):
    try:
        return http_json(s["ollama_api"] + "/api/version", timeout=2).get("version")
    except Exception:
        return None


def loaded(s):
    try:
        out = []
        for m in http_json(s["ollama_api"] + "/api/ps", timeout=3).get("models", []):
            out.append({"name": m.get("name"), "size_mb": m.get("size", 0) // 2**20,
                        "vram_mb": m.get("size_vram", 0) // 2**20, "context": m.get("context_length"),
                        "expires": m.get("expires_at")})
        return out
    except Exception:
        return []


# ---------------------------------------------------------------- start / stop

def start(log, restart=False):
    s = settings()
    apply_env(log)
    # Judge by the app's own server process, not by "something answers on the port":
    # a standalone `ollama serve` on the same port made restarts look instant before.
    old_pid = app_server_pid()
    if old_pid and not restart:
        log("Ollama is already running (pid %d)." % old_pid)
        require_app_answers(s)
        return
    if old_pid or run(["pgrep", "-f", RE_OLLAMA_APP_ANY])[0] == 0:
        stop(log)
    set_app_context(log, ctx(s))  # the app is quit now, so the change sticks
    log("Starting Ollama...")
    # `open` hands the app THIS process's environment, not launchd's current one, so pass the
    # wanted settings explicitly; empty means "Ollama's default".
    env = dict(os.environ)
    for k, v in desired_env(s).items():
        if v:
            env[k] = v
        else:
            env.pop(k, None)
    run(["open", "-b", OLLAMA_BUNDLE_ID], env=env)
    for _ in range(60):
        pid = app_server_pid()
        if pid and pid != old_pid and any(r["pid"] == pid for r in listeners(s)) and version(s):
            log("Ollama is up (pid %d)." % pid)
            require_app_answers(s)
            return
        time.sleep(1)
    raise RuntimeError("The Ollama app's server did not start listening within 60s")


def stop(log):
    log("Stopping Ollama...")
    # Quit the whole app: its server only re-reads launchctl env when the app restarts.
    run(["osascript", "-e", 'tell application id "%s" to quit' % OLLAMA_BUNDLE_ID], timeout=20)
    for _ in range(20):
        if run(["pgrep", "-f", RE_OLLAMA_APP_ANY])[0] != 0:
            break
        time.sleep(0.5)
    run(["pkill", "-f", RE_OLLAMA_APP_ANY])
    for _ in range(20):
        if not app_server_pid():
            break
        time.sleep(0.5)
    if app_server_pid():
        raise RuntimeError("The Ollama app's server is still running after quitting the app")
    log("Ollama stopped.")
    f = foreign_server(settings())
    if f:
        log("Note: another Ollama server (pid %d) is still listening on %s." % (f["pid"], f["address"]))


def _ensure_running(log, s):
    if not app_server_pid():
        start(log)
    require_app_answers(s)  # never load models into someone else's server


def load_model(log, name=None):
    """Load `name` (default: the model Hermes uses) at the configured context."""
    from . import engines
    s = settings()
    name = name or s["model"]
    _ensure_running(log, s)
    want = ctx(s, name)
    if want < int(s["context"]):
        log("%s supports at most %d tokens; using that instead of %s." % (name, want, s["context"]))
    for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
        if m["name"] == name and m.get("context_length") == want:
            log("%s already loaded at %s context." % (name, want))
            return
    engines.make_room_for_ollama(log, s)
    for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
        if m["name"] != name and s.get("max_loaded_models", 1) <= 1:
            http_json(s["ollama_api"] + "/api/generate", {"model": m["name"], "keep_alive": 0})
            log("Unloaded %s." % m["name"])
    log("Loading %s at %s context (can take a minute)..." % (name, want))
    r = http_json(s["ollama_api"] + "/api/generate",
                  {"model": name, "prompt": "hi", "stream": False, "think": False,
                   "options": {"num_ctx": want, "num_predict": 1},
                   "keep_alive": keep_alive_for_api(s["keep_alive"])}, timeout=600)
    if not (r or {}).get("done"):
        # Ollama answers an empty, unfinished reply when a load fails (e.g. not enough memory).
        raise RuntimeError("Ollama could not load %s; see the ollama log" % name)
    log("%s loaded." % name)


def unload_models(log, name=None):
    s = settings()
    if not app_server_pid():
        log("Ollama is not running.")
        return
    require_app_answers(s)  # don't unload another server's models
    for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
        if name and m["name"] != name:
            continue
        http_json(s["ollama_api"] + "/api/generate", {"model": m["name"], "keep_alive": 0})
        log("Unloaded %s." % m["name"])


def delete_model(log, name):
    s = settings()
    if not version(s):
        raise RuntimeError("Start Ollama first.")
    require_app_answers(s)
    if name == s["model"]:
        log("Note: %s is the model Hermes is set to use; pick another one in Settings." % name)
    try:
        http_json(s["ollama_api"] + "/api/generate", {"model": name, "keep_alive": 0})
    except Exception:
        pass
    http_json(s["ollama_api"] + "/api/delete", {"model": name}, method="DELETE")
    _BLOB_NAMES.clear()
    log("Deleted %s." % name)


def pull_model(log, name):
    s = settings()
    _ensure_running(log, s)
    log("Pulling %s..." % name)
    req = urllib.request.Request(s["ollama_api"] + "/api/pull",
                                 data=json.dumps({"model": name, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    last_status, last_pct = None, -10
    with urllib.request.urlopen(req, timeout=3600) as r:
        for raw in r:
            try:
                ev = json.loads(raw.decode("utf-8", "replace") or "{}")
            except ValueError:
                continue
            if ev.get("error"):
                raise RuntimeError(ev["error"])
            st = ev.get("status", "")
            if st != last_status:
                last_pct = -10
                if not ev.get("total"):
                    log(st)
            if ev.get("total") and ev.get("completed") is not None:
                pct = int(ev["completed"] * 100 / ev["total"])
                if pct >= last_pct + 10:
                    log("%s: %d%% of %.1f GB" % (st.replace("pulling ", "layer ")[:30], pct, ev["total"] / 2**30))
                    last_pct = pct
            last_status = st
    _BLOB_NAMES.clear()
    log("%s is ready." % name)


def set_hermes_model(log, name):
    save_settings(dict(settings(), model=name, hermes_backend="ollama"))
    log("Hermes is now set to use %s through Ollama. Press Apply settings (Overview) to push it "
        "to Hermes and load it." % name)


action("start:ollama", scope="engine", label="Start Ollama")(lambda log: start(log))
action("restart:ollama", scope="engine", label="Restart Ollama")(lambda log: start(log, restart=True))
action("stop:ollama", scope="engine", label="Stop Ollama")(stop)
action("start:model", scope="engine", label="Load the Hermes model")(lambda log: load_model(log))
action("restart:model", scope="engine", label="Reload the Hermes model")(
    lambda log: (unload_models(log), load_model(log)))
action("stop:model", scope="engine", label="Unload Ollama models")(lambda log: unload_models(log))
action("ollama:load", scope="engine", arg="ollama", label="Load model")(load_model)
action("ollama:unload", scope="engine", arg="ollama", label="Unload model")(unload_models)
action("ollama:pull", scope="engine", arg="ollama", label="Pull model")(pull_model)
action("ollama:delete", scope="system", arg="ollama", label="Delete model")(delete_model)
action("hermes:model", scope="system", arg="ollama", label="Use for Hermes")(set_hermes_model)


# ---------------------------------------------------------------- cards

@component("ollama", "Ollama", 10, icon="ollama")
def card_ollama(s):
    v = version(s)
    f = foreign_server(s) if v else None
    pid = app_server_pid()
    if f and f["takes_api"]:
        detail = "another server answers (pid %d)" % f["pid"]
    else:
        detail = ("v" + v) if v and pid else "starting…" if pid else "stopped"
    return {"running": bool(pid and v), "detail": detail}


@component("model", "Ollama model", 20, icon="cube")
def card_model(s):
    m = next((x for x in loaded(s) if x["name"] == s["model"]), None)
    if m:
        detail = "%s · %s ctx · %.1f GB · %s" % (s["model"], m["context"], m["size_mb"] / 1024, unload_text(m["expires"]))
    elif s.get("hermes_backend") == "endpoint":
        detail = "not used: Hermes uses an endpoint"
    else:
        detail = "%s not loaded" % s["model"]
    return {"running": bool(m), "detail": detail, "action_labels": {"start": "Load", "stop": "Unload"}}


# ---------------------------------------------------------------- library

_BLOB_NAMES = {}


def blob_names():
    """sha256 blob -> model name, from Ollama's manifests (to label model runners)."""
    if _BLOB_NAMES:
        return _BLOB_NAMES
    for m in manifests():
        if m["model_blob"]:
            _BLOB_NAMES[os.path.basename(m["model_blob"])] = m["name"]
    return _BLOB_NAMES


def manifests():
    """Every model Ollama has on disk, read straight from its manifest files."""
    root = os.path.join(paths.OLLAMA_MODELS, "manifests")
    blobs = os.path.join(paths.OLLAMA_MODELS, "blobs")
    out = []
    for dirpath, _, files in os.walk(root):
        for fn in files:
            full = os.path.join(dirpath, fn)
            try:
                with open(full) as f:
                    layers = json.load(f).get("layers", [])
            except (OSError, ValueError):
                continue
            parts = os.path.relpath(full, root).split(os.sep)
            # registry/namespace/model/tag; drop the default registry and library namespace
            if len(parts) >= 2:
                name = "%s:%s" % ("/".join(p for p in parts[:-1] if p not in ("registry.ollama.ai", "library")),
                                  parts[-1])
            else:
                name = fn
            entry = {"name": name, "model_blob": None, "projector": None, "params": {}, "kind": None}
            for l in layers:
                mt = l.get("mediaType", "")
                path = os.path.join(blobs, l.get("digest", "").replace(":", "-"))
                if mt.endswith(".model"):
                    entry["model_blob"] = path
                elif mt.endswith(".projector"):
                    entry["projector"] = path
                elif mt.endswith(".params"):
                    try:
                        with open(path) as f:
                            entry["params"] = json.load(f)
                    except (OSError, ValueError):
                        pass
                elif "safetensor" in mt or "mlx" in mt or "tensor" in mt:
                    entry["kind"] = entry["kind"] or "safetensors"
            out.append(entry)
    return out


def library(s=None):
    """Models Ollama has, with whether llama.cpp can run each one straight from Ollama's storage."""
    from . import gguf
    s = s or settings()
    up = bool(version(s))
    f = foreign_server(s) if up else None
    rows, by_name = [], {}
    if up:
        try:
            tags = http_json(s["ollama_api"] + "/api/tags").get("models", [])
            loaded_now = {m["name"]: m for m in http_json(s["ollama_api"] + "/api/ps").get("models", [])}
        except Exception:
            tags, loaded_now = [], {}
        for m in tags:
            by_name[m["name"]] = (m, loaded_now.get(m["name"]))
    disk = {m["name"]: m for m in manifests()}
    names = sorted(set(by_name) | set(disk))
    for name in names:
        tag, l = by_name.get(name, (None, None))
        man = disk.get(name) or disk.get(name.replace(":latest", "")) or {}
        d = (tag or {}).get("details") or {}
        blob = man.get("model_blob")
        is_gguf = bool(blob) and gguf.is_gguf(blob)
        rows.append({
            "name": name,
            "size_gb": round((tag or {}).get("size", os.path.getsize(blob) if blob and os.path.exists(blob) else 0) / 2**30, 1),
            "params": d.get("parameter_size", ""), "quant": d.get("quantization_level", ""),
            "family": d.get("family", ""), "modified": ((tag or {}).get("modified_at") or "")[:10],
            "loaded": bool(l), "loaded_ctx": l.get("context_length") if l else None,
            "hermes": name == s["model"],
            "gguf": is_gguf, "vision": bool(man.get("projector")),
            "format": "GGUF" if is_gguf else ("MLX / safetensors" if blob or man.get("kind") else "unknown"),
        })
    return {"up": up, "models": rows, "total_gb": round(sum(r["size_gb"] for r in rows), 1),
            "foreign": bool(f and f["takes_api"])}
