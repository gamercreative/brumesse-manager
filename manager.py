#!/usr/bin/env python3
"""Hermes Manager: run and watch Ollama, the model, the Hermes gateway and Hermes desktop.

Works with the macOS system Python (3.9+), standard library only.

  manager.py status                 what is running, memory, settings drift
  manager.py up | down              start / stop everything in start_all order
  manager.py start|stop|restart X   X = ollama, model, gateway, desktop
  manager.py awake on|off           keep the Mac running with the lid closed (asks for password)
  manager.py ps                     related processes (Ollama servers, runners, gateway, ...)
  manager.py kill PID [--force]     stop one of them (PID from `ps`)
  manager.py apply                  push settings to Hermes config + Ollama env
  manager.py serve [--port N] [--open]   web UI (used by Hermes Manager.app)
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
UI_PATH = os.path.join(HERE, "ui.html")
HOME = os.path.expanduser("~")
HERMES_HOME = os.environ.get("HERMES_HOME", os.path.join(HOME, ".hermes"))
HERMES_CFG = os.path.join(HERMES_HOME, "config.yaml")
GATEWAY_LABEL = "ai.hermes.gateway"
DESKTOP_BUNDLE_ID = "com.nousresearch.hermes"
OLLAMA_BUNDLE_ID = "com.electron.ollama"

# Apps started from Finder get a bare PATH; add the usual install locations.
os.environ["PATH"] = ":".join(
    [os.path.join(HOME, ".local/bin"), "/usr/local/bin", "/opt/homebrew/bin",
     os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")])

LOGS = {
    "ollama": os.path.join(HOME, ".ollama/logs/server.log"),
    "gateway": os.path.join(HERMES_HOME, "logs/gateway.log"),
    "gateway-errors": os.path.join(HERMES_HOME, "logs/gateway.error.log"),
    "hermes-errors": os.path.join(HERMES_HOME, "logs/errors.log"),
    "desktop": os.path.join(HERMES_HOME, "logs/desktop.log"),
}
COMPONENTS = ["ollama", "model", "gateway", "desktop"]

# Process patterns, anchored to the start of the command line (the executable path). Unanchored
# `pkill -f "Ollama.app/Contents"` also killed any shell or editor whose arguments merely
# mentioned that path. These are POSIX EREs that work for both pgrep/pkill and Python re.
RE_OLLAMA_APP_ANY = r"^[^ ]*/Ollama\.app/Contents/"
RE_OLLAMA_MAIN = r"^[^ ]*/Ollama\.app/Contents/MacOS/Ollama( |$)"
RE_OLLAMA_APP_SERVER = r"^[^ ]*/Ollama\.app/Contents/Resources/ollama serve( |$)"
RE_HERMES_DESKTOP = r"^[^ ]*/Hermes\.app/Contents/MacOS/Hermes( |$)"


# ---------------------------------------------------------------- helpers

def run(cmd, timeout=60, check=False, env=None):
    """Run a command, return (code, combined output)."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "%s: not found" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "%s: timed out after %ss" % (cmd[0], timeout)
    if check and p.returncode != 0:
        raise RuntimeError(p.stdout.strip() or "%s failed" % cmd[0])
    return p.returncode, p.stdout.strip()


def machine_name():
    return run(["scutil", "--get", "LocalHostName"])[1] or os.uname().nodename.split(".")[0]


def total_ram_mb():
    return int(run(["sysctl", "-n", "hw.memsize"])[1]) // (1024 * 1024)


def hermes_bin():
    return shutil.which("hermes") or os.path.join(HOME, ".local/bin/hermes")


def ollama_bin():
    return shutil.which("ollama") or "/usr/local/bin/ollama"


def http_json(url, body=None, timeout=5):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "null")


def tail(path, lines=200):
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - lines * 400))
        data = f.read().decode("utf-8", "replace")
    return "\n".join(data.splitlines()[-lines:])


# ---------------------------------------------------------------- settings

def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)


def settings():
    cfg = load_config()
    eff = dict(cfg.get("defaults", {}))
    eff.update(cfg.get("machines", {}).get(machine_name(), {}))
    return eff


def save_settings(new_effective):
    """Store only the values that differ from defaults under this machine."""
    cfg = load_config()
    defaults = cfg.get("defaults", {})
    allowed = set(defaults)
    overrides = {k: v for k, v in new_effective.items()
                 if k in allowed and defaults.get(k) != v}
    cfg.setdefault("machines", {})[machine_name()] = overrides
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)
    return settings()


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


def ctx(s):
    """Context actually used: the setting, capped at what the model supports. Asking for more
    makes Ollama silently cap it while Hermes still thinks it has the full window, so long chats
    lose their beginning (system prompt included) before Hermes compacts."""
    m = model_max_context(s, s["model"])
    return min(int(s["context"]), m) if m else int(s["context"])


def desired_ollama_env(s):
    env = {
        "OLLAMA_CONTEXT_LENGTH": str(ctx(s)),
        "OLLAMA_KEEP_ALIVE": keep_alive_for_env(s["keep_alive"]),
        "OLLAMA_NUM_PARALLEL": str(s["num_parallel"]),
        "OLLAMA_MAX_LOADED_MODELS": str(s["max_loaded_models"]),
        "OLLAMA_FLASH_ATTENTION": "1" if s["flash_attention"] else "",
        "OLLAMA_KV_CACHE_TYPE": s["kv_cache_type"] if s["kv_cache_type"] != "f16" else "",
    }
    return env


def desired_hermes(s):
    return {
        "model.default": s["model"],
        "model.context_length": str(ctx(s)),
        "model.ollama_num_ctx": str(ctx(s)),
        "compression.threshold": str(s["compression_threshold"]),
    }


def read_hermes_config():
    """Tiny YAML reader for the few dotted keys we care about (two levels deep)."""
    out = {}
    if not os.path.exists(HERMES_CFG):
        return out
    section = None
    with open(HERMES_CFG) as f:
        for line in f:
            m = re.match(r"^(\w[\w-]*):\s*(.*)$", line)
            if m:
                section = m.group(1)
                if m.group(2):
                    out[section] = m.group(2).strip()
                continue
            m = re.match(r"^  (\w[\w-]*):\s*(.*)$", line)
            if m and section:
                out["%s.%s" % (section, m.group(1))] = m.group(2).strip().strip("'\"")
    return out


def ollama_server_env():
    """Settings the running Ollama server actually started with (from its log)."""
    # Logged once at startup, so it sits near the top of the current server.log.
    if not os.path.exists(LOGS["ollama"]):
        return None
    with open(LOGS["ollama"], encoding="utf-8", errors="replace") as f:
        for _, line in zip(range(200), f):
            if "server config" in line:
                return dict(re.findall(r"(OLLAMA_[A-Z_]+):(\S*)", line))
    return None


FOREVER = float("inf")


def duration_seconds(v):
    """Seconds for a keep-alive value: Ollama/Go durations ("30m", "1h30m0s", "5m0s"), plain
    integers (seconds), or "-1"/"forever". Negative or absurdly long means forever."""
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
    secs = duration_seconds(v)
    if secs == FOREVER:
        return -1
    return int(v) if re.fullmatch(r"\d+", str(v).strip()) else str(v).strip()


def keep_alive_for_env(v):
    return "-1" if duration_seconds(v) == FOREVER else str(v).strip()


# The Ollama app stores its own settings (context slider, network exposure, ...) in this SQLite
# file and starts its server with them, overriding OLLAMA_CONTEXT_LENGTH from launchctl. Hermes
# talks to Ollama's OpenAI-compatible endpoint, which ignores the num_ctx Hermes sends, so this
# value decides the context Hermes's requests really run at.
OLLAMA_APP_DB = os.path.join(HOME, "Library/Application Support/Ollama/db.sqlite")


def ollama_app_context():
    import sqlite3
    try:
        con = sqlite3.connect("file:%s?mode=ro" % OLLAMA_APP_DB, uri=True, timeout=2)
        try:
            row = con.execute("SELECT context_length FROM settings WHERE id = 1").fetchone()
        finally:
            con.close()
        return int(row[0]) if row else None
    except Exception:
        return None


def set_ollama_app_context(log, value):
    """Only while the app is quit, or it would overwrite the change on its next save."""
    import sqlite3
    if run(["pgrep", "-f", RE_OLLAMA_MAIN])[0] == 0:
        raise RuntimeError("Quit the Ollama app before changing its context setting")
    cur = ollama_app_context()
    if cur is None or cur == value:
        return
    con = sqlite3.connect(OLLAMA_APP_DB, timeout=5)
    try:
        con.execute("UPDATE settings SET context_length = ? WHERE id = 1", (int(value),))
        con.commit()
    finally:
        con.close()
    log("Ollama app context setting: %s -> %s" % (cur, value))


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


def launchctl_env(keys):
    return {k: run(["launchctl", "getenv", k])[1] for k in keys}


# ---------------------------------------------------------------- who answers on the port

def api_port(s):
    return urllib.parse.urlparse(s["ollama_api"]).port or 11434


def app_server_pid():
    """pid of the Ollama app's own server (not a standalone `ollama serve`)."""
    code, out = run(["pgrep", "-f", RE_OLLAMA_APP_SERVER])
    return int(out.split()[0]) if code == 0 and out else None


def ollama_listeners(s):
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
    rows = ollama_listeners(s)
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
    """pid of whichever process actually answers ollama_api (a specific bind in the same address
    family wins over a wildcard one)."""
    rows = ollama_listeners(s)
    host = urllib.parse.urlparse(s["ollama_api"]).hostname or ""
    family = "IPv6" if ":" in host else "IPv4"
    same = [r for r in rows if r["family"] == family] or rows
    same.sort(key=lambda r: r["address"].startswith("*"))
    return same[0]["pid"] if same else None


# ---------------------------------------------------------------- processes (the Processes panel)

PROTECTED_KINDS = {"manager"}
_BLOB_NAMES = {}


def _blob_names():
    """sha256 blob -> model name, from Ollama's manifests (to label model runners)."""
    if _BLOB_NAMES:
        return _BLOB_NAMES
    root = os.path.join(HOME, ".ollama/models/manifests")
    for dirpath, _, files in os.walk(root):
        for fn in files:
            try:
                with open(os.path.join(dirpath, fn)) as f:
                    layers = json.load(f).get("layers", [])
            except (OSError, ValueError):
                continue
            parts = os.path.relpath(os.path.join(dirpath, fn), root).split(os.sep)
            name = "%s:%s" % (parts[-2], parts[-1]) if len(parts) >= 2 else fn
            for l in layers:
                if l.get("mediaType", "").endswith(".model"):
                    _BLOB_NAMES[l["digest"].replace(":", "-")] = name
    return _BLOB_NAMES


def _kind(cmd):
    """Classify by the executable at the START of the command line, so a shell, grep or editor
    whose arguments mention these paths is never listed (or offered for killing)."""
    exe = cmd.split(" ", 1)[0]
    if re.match(r"^/.*\.app/Contents/MacOS/HermesManager$", cmd) or (
            re.search(r"[Pp]ython[0-9.]*$", exe) and re.search(r"^[^ ]+ [^ ]*manager\.py serve( |$)", cmd)):
        return "manager"
    if re.match(RE_OLLAMA_MAIN, cmd):
        return "ollama-app"
    if re.match(r"^([^ ]*/)?ollama serve( |$)", cmd):
        return "ollama-server"
    if re.match(r"^([^ ]*/)?(llama-server|ollama runner)( |$)", cmd):
        return "runner"
    if re.match(RE_HERMES_DESKTOP, cmd):
        return "hermes-desktop"
    hermes_proc = exe == "/usr/bin/osascript" or "/.hermes/" in exe
    if hermes_proc and "gateway run" in cmd:
        return "gateway"
    if hermes_proc and ("hermes-agent/.hermes/bin/hermes" in cmd or "sys.exit(main())" in cmd):
        return "hermes-cli"
    return None


def _hermes_args(cmd):
    m = re.search(r"(?:bin/hermes|sys\.exit\(main\(\)\)\\012)\s+(.*)$", cmd)
    return (m.group(1) if m else "").strip()[:60]


def _parent_desc(procs, ppid):
    if ppid == 1:
        return "detached or a background service (parent is launchd)"
    p = procs.get(ppid)
    if not p:
        return "parent process %d" % ppid
    if ".claude/shell-snapshots" in p["cmd"]:
        return "started from a Claude Code shell (pid %d)" % ppid
    return "started by pid %d: %s" % (ppid, p["cmd"][:70])


def list_units(s=None):
    """Related processes grouped into units: a process whose parent is also related belongs to
    the parent's unit (gateway wrapper -> python -> gateway; Ollama app -> server -> runners)."""
    s = s or settings()
    _, out = run(["ps", "-axww", "-o", "pid=,ppid=,etime=,rss=,command="], timeout=10)
    procs = {}
    for line in out.splitlines():
        p = line.strip().split(None, 4)
        if len(p) == 5 and p[0].isdigit():
            procs[int(p[0])] = {"pid": int(p[0]), "ppid": int(p[1]), "uptime": p[2],
                                "mem_mb": int(p[3]) // 1024, "cmd": p[4]}
    related = {pid: dict(p, kind=_kind(p["cmd"])) for pid, p in procs.items() if _kind(p["cmd"])}

    def root(pid):
        while related[pid]["ppid"] in related:
            pid = related[pid]["ppid"]
        return pid

    ports = {}
    if related:
        _, lo = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-a", "-p",
                     ",".join(str(p) for p in related)], timeout=10)
        for line in lo.splitlines()[1:]:
            c = line.split()
            if len(c) >= 9 and c[1].isdigit() and c[8] not in ports.setdefault(int(c[1]), []):
                ports[int(c[1])].append(c[8])
    answering = api_server_pid(s)
    gw = gateway_state()
    names = _blob_names()

    units = {}
    for pid in sorted(related):
        r = root(pid)
        u = units.setdefault(r, {"id": r, "kind": related[r]["kind"], "members": []})
        p = related[pid]
        label = {"ollama-app": "Ollama app", "ollama-server": "server", "runner": "model runner",
                 "hermes-desktop": "Hermes desktop", "gateway": "gateway",
                 "hermes-cli": "hermes " + _hermes_args(p["cmd"]),
                 "manager": "manager"}[p["kind"]]
        if p["kind"] == "runner":
            blob = re.search(r"--model \S*?(sha256-[0-9a-f]+)", p["cmd"])
            c = re.search(r"\s-c (\d+)", p["cmd"])
            label = "runner: %s%s" % (names.get(blob.group(1), "model") if blob else "model",
                                      " · ctx %s" % c.group(1) if c else "")
        u["members"].append({"pid": pid, "kind": p["kind"], "label": label, "uptime": p["uptime"],
                             "mem_mb": p["mem_mb"], "ports": ports.get(pid, [])})

    result = []
    for r, u in units.items():
        rp, kind, notes = related[r], u["kind"], []
        pids = [m["pid"] for m in u["members"]]
        title = {"ollama-app": "Ollama app",
                 "ollama-server": "Ollama server (app)" if "Ollama.app" in rp["cmd"] else "Ollama server (standalone)",
                 "runner": "Model runner (no server)", "hermes-desktop": "Hermes desktop",
                 "gateway": "Hermes gateway", "hermes-cli": "Hermes CLI: hermes " + _hermes_args(rp["cmd"]),
                 "manager": "Hermes Manager (this app)"}[kind]
        if kind in ("ollama-server", "runner", "hermes-cli"):
            notes.append(_parent_desc(procs, rp["ppid"]))
        if answering in pids:
            notes.append("Hermes and the manager talk to this server (%s)" % s["ollama_api"])
        if kind == "gateway" and gw["pid"] in pids:
            notes.append("launchd service: Stop uses `hermes gateway stop` so it isn't restarted")
        if kind == "manager":
            notes.append("can't be stopped from here; quit the app instead")
        result.append({
            "id": r, "kind": kind, "title": title, "pids": pids, "uptime": rp["uptime"],
            "mem_mb": sum(m["mem_mb"] for m in u["members"]),
            "ports": sorted({p for m in u["members"] for p in m["ports"]}),
            "serves_hermes": answering in pids, "protected": kind in PROTECTED_KINDS,
            "notes": notes, "members": u["members"],
        })
    order = ["ollama-app", "ollama-server", "runner", "gateway", "hermes-desktop", "hermes-cli", "manager"]
    result.sort(key=lambda u: (order.index(u["kind"]), u["id"]))
    return result


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_unit(log, unit_id, force=False):
    import signal
    unit = next((u for u in list_units() if u["id"] == unit_id), None)
    if not unit:
        raise RuntimeError("No related process with id %s (it may have exited already)" % unit_id)
    if unit["protected"]:
        raise RuntimeError("%s can't be stopped from inside itself" % unit["title"])
    log("%s %s (pids %s)..." % ("Force-killing" if force else "Stopping", unit["title"],
                                ", ".join(map(str, unit["pids"]))))
    kind = unit["kind"]
    if not force:
        # Use each app's own clean shutdown where one exists.
        if kind == "ollama-app" or unit["title"] == "Ollama server (app)":
            ollama_stop(log)  # quitting the app stops its server; killing only the server makes the app respawn it
        elif kind == "gateway" and gateway_state()["pid"] in unit["pids"]:
            gateway_stop(log)
        elif kind == "hermes-desktop":
            desktop_stop(log)
        else:
            os.kill(unit_id, signal.SIGTERM)
    else:
        if kind == "gateway" and gateway_state()["running"]:
            gateway_stop(log)  # otherwise launchd restarts it right away
        for pid in reversed(unit["pids"]):  # children first
            if _alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    for _ in range(16):
        if not any(_alive(p) for p in unit["pids"]):
            log("%s stopped." % unit["title"])
            return
        time.sleep(0.5)
    left = [p for p in unit["pids"] if _alive(p)]
    raise RuntimeError("Still running after 8s (pids %s)%s" % (
        ", ".join(map(str, left)), "" if force else "; use Force kill"))


# ---------------------------------------------------------------- status

def ollama_up(s):
    try:
        return http_json(s["ollama_api"] + "/api/version", timeout=2).get("version")
    except Exception:
        return None


def gateway_state():
    uid = os.getuid()
    code, out = run(["launchctl", "print", "gui/%d/%s" % (uid, GATEWAY_LABEL)], timeout=10)
    plist = os.path.join(HOME, "Library/LaunchAgents/%s.plist" % GATEWAY_LABEL)
    if code != 0:
        return {"installed": os.path.exists(plist), "running": False, "pid": None}
    pid = re.search(r"\bpid = (\d+)", out)
    state = re.search(r"\bstate = (\w+)", out)
    return {"installed": True, "running": bool(pid) and (state and state.group(1) == "running"),
            "pid": int(pid.group(1)) if pid else None}


def desktop_pid():
    code, out = run(["pgrep", "-f", RE_HERMES_DESKTOP])
    return int(out.split()[0]) if code == 0 and out else None


def awake_state():
    """Stay-awake mode = macOS `pmset disablesleep`: no system sleep at all, also with the lid
    closed and no external display. The screen still turns off. It survives reboots."""
    _, out = run(["pmset", "-g"])
    m = re.search(r"SleepDisabled\s+(\d)", out)
    _, batt = run(["pmset", "-g", "batt"])
    pct = re.search(r"(\d+)%", batt)
    return {"on": bool(m and m.group(1) == "1"), "ac_power": "AC Power" in batt,
            "battery": int(pct.group(1)) if pct else None}


def set_awake(log, on):
    if awake_state()["on"] == on:
        log("Stay-awake mode is already %s." % ("on" if on else "off"))
        return
    log("Asking for your password to turn stay-awake mode %s..." % ("on" if on else "off"))
    script = ('do shell script "/usr/bin/pmset -a disablesleep %d" with administrator privileges'
              % (1 if on else 0))
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError("Sleep setting not changed: %s" % (out or "cancelled"))
    st = awake_state()
    if st["on"] != on:
        raise RuntimeError("macOS did not accept the change (pmset still reports SleepDisabled=%d)"
                           % st["on"])
    if on:
        log("Stay-awake is on: the Mac keeps running with the lid closed; the screen still turns off. "
            "It stays on after a restart until you turn it off.")
        if not st["ac_power"]:
            log("Warning: running on battery (%s%%). Plug in, and don't put it in a bag while on."
                % st["battery"])
    else:
        log("Stay-awake is off: the Mac sleeps normally again.")


def memory_info():
    _, mp = run(["memory_pressure", "-Q"], timeout=10)
    free = re.search(r"free percentage:\s*(\d+)%", mp)
    _, swap = run(["sysctl", "-n", "vm.swapusage"])
    used = re.search(r"used = ([\d.]+)M", swap)
    _, gpu = run(["sysctl", "-n", "iogpu.wired_limit_mb"])
    return {
        "total_mb": total_ram_mb(),
        "free_percent": int(free.group(1)) if free else None,
        "swap_used_mb": float(used.group(1)) if used else None,
        "gpu_limit_mb": int(gpu) if gpu.isdigit() else None,
    }


def status():
    s = settings()
    version = ollama_up(s)
    loaded = []
    if version:
        try:
            for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
                loaded.append({"name": m.get("name"), "size_mb": m.get("size", 0) // 2**20,
                               "vram_mb": m.get("size_vram", 0) // 2**20,
                               "context": m.get("context_length"),
                               "expires": m.get("expires_at")})
        except Exception:
            pass
    model_loaded = next((m for m in loaded if m["name"] == s["model"]), None)

    # Drift: what differs between settings and what is actually in effect
    drift = []
    hc = read_hermes_config()
    for k, v in desired_hermes(s).items():
        cur = hc.get(k)
        if cur is None or (cur != v and _num(cur) != _num(v)):
            drift.append({"where": "hermes", "key": k, "want": v, "have": cur})
    want_env = desired_ollama_env(s)
    have_env = launchctl_env(want_env.keys())
    for k, v in want_env.items():
        if have_env.get(k, "") != v:
            drift.append({"where": "launchctl", "key": k, "want": v or "(unset)",
                          "have": have_env.get(k) or "(unset)"})
    srv = ollama_server_env() if version else None
    for k, v, have in server_needs_restart(s, srv):
        drift.append({"where": "ollama", "key": k, "want": v or "(default)",
                      "have": have or "(default)"})
    network_exposed = bool(srv) and "0.0.0.0" in srv.get("OLLAMA_HOST", "")
    eff = ctx(s)
    if model_loaded and model_loaded.get("context") and model_loaded["context"] != eff:
        drift.append({"where": "model", "key": "loaded context", "want": str(eff),
                      "have": str(model_loaded["context"])})
    foreign = foreign_server(s) if version else None
    app_pid = app_server_pid()
    mem = memory_info()
    if s.get("gpu_percent"):
        want_gpu = mem["total_mb"] * s["gpu_percent"] // 100
        if mem["gpu_limit_mb"] != want_gpu:
            drift.append({"where": "gpu", "key": "iogpu.wired_limit_mb", "want": str(want_gpu),
                          "have": str(mem["gpu_limit_mb"] or "macOS default")})

    gw = gateway_state()
    dpid = desktop_pid()
    return {
        "machine": machine_name(),
        "settings": s,
        "components": {
            "ollama": {"running": bool(app_pid),
                       "detail": ("another server answers (pid %d)" % foreign["pid"])
                       if foreign and foreign["takes_api"]
                       else ("v" + version) if version and app_pid else "stopped"},
            "model": {"running": bool(model_loaded),
                      "detail": ("%s · %s ctx · %.1f GB · %s" % (s["model"], model_loaded["context"],
                                                                 model_loaded["size_mb"] / 1024,
                                                                 unload_text(model_loaded["expires"])))
                      if model_loaded else "%s not loaded" % s["model"]},
            "gateway": {"running": gw["running"],
                        "detail": ("pid %s" % gw["pid"]) if gw["running"]
                        else ("stopped" if gw["installed"] else "service not installed")},
            "desktop": {"running": bool(dpid), "detail": ("pid %s" % dpid) if dpid else "closed"},
        },
        "loaded": loaded,
        "memory": mem,
        "drift": drift,
        "context": {"requested": int(s["context"]), "model_max": model_max_context(s, s["model"]),
                    "effective": eff},
        "foreign_ollama": dict(foreign, message=foreign_message(s, foreign)) if foreign else None,
        "awake": awake_state(),
        "network_exposed": network_exposed,
        "job": JOB.snapshot(),
    }


def unload_text(expires):
    """'kept loaded' / 'unloads in 12m' from Ollama's expires_at."""
    import datetime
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


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


# ---------------------------------------------------------------- actions

class Job(object):
    """One background action at a time, with a log the UI can poll."""

    def __init__(self):
        self.lock = threading.Lock()
        self.name = None
        self.lines = []
        self.running = False
        self.ok = None
        self.finished = None

    def log(self, msg):
        line = time.strftime("%H:%M:%S ") + msg
        self.lines.append(line)
        if CLI_ECHO:
            print(msg, flush=True)

    def snapshot(self):
        return {"name": self.name, "running": self.running, "ok": self.ok,
                "lines": self.lines[-200:], "finished": self.finished}

    def start(self, name, fn):
        with self.lock:
            if self.running:
                return False
            self.name, self.lines, self.running, self.ok = name, [], True, None
        threading.Thread(target=self._run, args=(fn,), daemon=True).start()
        return True

    def _run(self, fn):
        try:
            fn(self.log)
            self.ok = True
            self.log("Done.")
        except Exception as e:  # report, don't crash the server
            self.ok = False
            self.log("Failed: %s" % e)
        finally:
            self.running = False
            self.finished = time.time()


JOB = Job()
CLI_ECHO = False


def apply_hermes_config(log):
    s = settings()
    have = read_hermes_config()
    changed = False
    for k, v in desired_hermes(s).items():
        if have.get(k) == v or _num(have.get(k)) == _num(v):
            continue
        code, out = run([hermes_bin(), "config", "set", k, v], timeout=60)
        if code != 0:
            raise RuntimeError("hermes config set %s failed: %s" % (k, out))
        log("Hermes %s: %s -> %s" % (k, have.get(k), v))
        changed = True
    if not changed:
        log("Hermes config already matches.")
    return changed


def apply_ollama_env(log):
    for k, v in desired_ollama_env(settings()).items():
        if v:
            run(["launchctl", "setenv", k, v])
        else:
            run(["launchctl", "unsetenv", k])
    log("Ollama environment set (takes effect when Ollama restarts).")


def apply_gpu_limit(log):
    s = settings()
    want = total_ram_mb() * s["gpu_percent"] // 100 if s.get("gpu_percent") else 0
    _, cur = run(["sysctl", "-n", "iogpu.wired_limit_mb"])
    if cur == str(want):
        log("GPU memory limit already %s." % (("%d MB" % want) if want else "macOS default"))
        return
    log("Asking for your password to set the GPU memory limit to %s..."
        % (("%d MB" % want) if want else "macOS default"))
    script = 'do shell script "/usr/sbin/sysctl iogpu.wired_limit_mb=%d" with administrator privileges' % want
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError("GPU limit not changed: %s" % out)
    log("GPU memory limit set.")


def ollama_start(log, restart=False):
    s = settings()
    apply_ollama_env(log)
    # Judge by the app's own server process, not by "something answers on the port":
    # a standalone `ollama serve` on the same port made restarts look instant before.
    old_pid = app_server_pid()
    if old_pid and not restart:
        log("Ollama is already running (pid %d)." % old_pid)
        require_app_answers(s)
        return
    if old_pid or run(["pgrep", "-f", RE_OLLAMA_APP_ANY])[0] == 0:
        ollama_stop(log)
    set_ollama_app_context(log, ctx(s))  # the app is quit now, so the change sticks
    log("Starting Ollama...")
    # `open` hands the app THIS process's environment, not launchd's current one, so a value
    # changed with launchctl after the manager started never reached Ollama (keep-alive stayed
    # 30m). Pass the wanted settings explicitly; empty means "Ollama's default".
    env = dict(os.environ)
    for k, v in desired_ollama_env(s).items():
        if v:
            env[k] = v
        else:
            env.pop(k, None)
    run(["open", "-b", OLLAMA_BUNDLE_ID], env=env)
    for _ in range(60):
        pid = app_server_pid()
        if pid and pid != old_pid and any(r["pid"] == pid for r in ollama_listeners(s)) and ollama_up(s):
            log("Ollama is up (pid %d)." % pid)
            require_app_answers(s)
            return
        time.sleep(1)
    raise RuntimeError("The Ollama app's server did not start listening within 60s")


def ollama_stop(log):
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


def model_load(log):
    s = settings()
    if not app_server_pid():
        ollama_start(log)
    require_app_answers(s)  # never load models into someone else's server
    want = ctx(s)
    if want < int(s["context"]):
        log("%s supports at most %d tokens; using that instead of %s." % (s["model"], want, s["context"]))
    for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
        if m["name"] != s["model"]:
            http_json(s["ollama_api"] + "/api/generate", {"model": m["name"], "keep_alive": 0})
            log("Unloaded %s." % m["name"])
        elif m.get("context_length") == want:
            log("%s already loaded at %s context." % (s["model"], want))
            return
    log("Loading %s at %s context (can take a minute)..." % (s["model"], want))
    r = http_json(s["ollama_api"] + "/api/generate",
                  {"model": s["model"], "prompt": "hi", "stream": False, "think": False,
                   "options": {"num_ctx": want, "num_predict": 1},
                   "keep_alive": keep_alive_for_api(s["keep_alive"])}, timeout=600)
    if not (r or {}).get("done"):
        # Ollama answers an empty, unfinished reply when a load fails (e.g. not enough memory).
        raise RuntimeError("Ollama could not load %s; see the ollama log tab" % s["model"])
    log("Model loaded.")


def model_unload(log):
    s = settings()
    if not app_server_pid():
        log("Ollama is not running.")
        return
    require_app_answers(s)  # don't unload another server's models
    for m in http_json(s["ollama_api"] + "/api/ps").get("models", []):
        http_json(s["ollama_api"] + "/api/generate", {"model": m["name"], "keep_alive": 0})
        log("Unloaded %s." % m["name"])


def gateway_start(log, restart=False):
    gw = gateway_state()
    if not gw["installed"]:
        log("Installing the gateway as a launchd service...")
        code, out = run([hermes_bin(), "gateway", "install"], timeout=180)
        if code != 0:
            raise RuntimeError(out)
    elif gw["running"] and not restart:
        log("Gateway is already running (pid %s)." % gw["pid"])
        return
    verb = "restart" if gw["running"] else "start"
    log("Gateway %s..." % verb)
    code, out = run([hermes_bin(), "gateway", verb], timeout=180)
    if code != 0:
        raise RuntimeError(out)
    for _ in range(30):
        if gateway_state()["running"]:
            log("Gateway is running (pid %s)." % gateway_state()["pid"])
            return
        time.sleep(1)
    raise RuntimeError("Gateway did not come up; check the gateway log.")


def gateway_stop(log):
    log("Stopping gateway...")
    code, out = run([hermes_bin(), "gateway", "stop"], timeout=120)
    if code != 0:
        raise RuntimeError(out)
    log("Gateway stopped.")


def desktop_start(log, restart=False):
    if desktop_pid() and not restart:
        log("Hermes desktop is already open.")
        return
    if desktop_pid():
        desktop_stop(log)
    log("Opening Hermes desktop...")
    subprocess.Popen([ollama_bin(), "launch", "hermes-desktop"], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        if desktop_pid():
            log("Hermes desktop is open.")
            return
        time.sleep(0.5)
    raise RuntimeError("Hermes desktop did not open within 20s")


def desktop_stop(log):
    log("Closing Hermes desktop...")
    run(["osascript", "-e", 'tell application id "%s" to quit' % DESKTOP_BUNDLE_ID], timeout=20)
    for _ in range(20):
        if not desktop_pid():
            break
        time.sleep(0.5)
    log("Hermes desktop closed.")


def apply_all(log):
    """Push settings everywhere and restart only what needs it."""
    s = settings()
    hermes_changed = apply_hermes_config(log)
    apply_ollama_env(log)
    srv = ollama_server_env() if app_server_pid() else None
    problem = None
    try:
        if server_needs_restart(s, srv):
            log("Ollama is running with old settings; restarting it.")
            ollama_start(log, restart=True)
            model_load(log)
        elif app_server_pid():
            model_load(log)  # reloads only if the loaded context differs
    except RuntimeError as e:
        problem = e  # still restart the gateway so it picks up the new Hermes config
        log("Model step skipped: %s" % e)
    if hermes_changed and gateway_state()["running"]:
        gateway_start(log, restart=True)
    if hermes_changed and desktop_pid():
        log("Hermes desktop is open: restart it to pick up the new settings.")
    if problem:
        raise problem


def up(log):
    s = settings()
    steps = s.get("start_all", COMPONENTS)
    apply_hermes_config(log)
    if s.get("gpu_percent"):
        try:
            apply_gpu_limit(log)
        except RuntimeError as e:
            log("Skipping GPU limit: %s" % e)
    if "ollama" in steps or "model" in steps:
        srv = ollama_server_env() if app_server_pid() else None
        ollama_start(log, restart=bool(server_needs_restart(s, srv)))
    if "model" in steps:
        model_load(log)
    if "gateway" in steps:
        gateway_start(log)
    if "desktop" in steps:
        desktop_start(log)


def down(log):
    if desktop_pid():
        desktop_stop(log)
    if gateway_state()["running"]:
        gateway_stop(log)
    model_unload(log)


ACTIONS = {
    "up": up,
    "down": down,
    "apply": apply_all,
    "gpu": apply_gpu_limit,
    "awake:on": lambda log: set_awake(log, True),
    "awake:off": lambda log: set_awake(log, False),
    "start:ollama": lambda log: ollama_start(log),
    "restart:ollama": lambda log: ollama_start(log, restart=True),
    "stop:ollama": ollama_stop,
    "start:model": model_load,
    "restart:model": lambda log: (model_unload(log), model_load(log)),
    "stop:model": model_unload,
    "start:gateway": lambda log: gateway_start(log),
    "restart:gateway": lambda log: gateway_start(log, restart=True),
    "stop:gateway": gateway_stop,
    "start:desktop": lambda log: desktop_start(log),
    "restart:desktop": lambda log: desktop_start(log, restart=True),
    "stop:desktop": desktop_stop,
}


# ---------------------------------------------------------------- web server

TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = set()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _guard(self, need_token):
        # Host check blocks DNS-rebinding; the token blocks other local pages posting here.
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            self._send(403, {"error": "bad host"})
            return False
        if need_token and self.headers.get("X-Token") != TOKEN:
            self._send(403, {"error": "bad token"})
            return False
        return True

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/":
            if not self._guard(False):
                return
            with open(UI_PATH, "rb") as f:
                html = f.read().replace(b"__TOKEN__", TOKEN.encode())
            return self._send(200, html, "text/html; charset=utf-8")
        if not self._guard(True):
            return
        q = urllib.parse.parse_qs(url.query)
        try:
            if url.path == "/api/status":
                return self._send(200, status())
            if url.path == "/api/job":
                return self._send(200, JOB.snapshot())
            if url.path == "/api/processes":
                return self._send(200, {"units": list_units()})
            if url.path == "/api/models":
                s = settings()
                try:
                    tags = http_json(s["ollama_api"] + "/api/tags").get("models", [])
                    names = sorted(m["name"] for m in tags)
                except Exception:
                    names = []
                return self._send(200, {"models": names})
            if url.path == "/api/logs":
                name = q.get("name", ["gateway"])[0]
                lines = min(int(q.get("lines", ["300"])[0]), 2000)
                if name not in LOGS:
                    return self._send(404, {"error": "unknown log"})
                return self._send(200, {"name": name, "path": LOGS[name],
                                        "text": tail(LOGS[name], lines)})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._guard(True):
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/action":
            name = body.get("name")
            if name not in ACTIONS:
                return self._send(400, {"error": "unknown action"})
            if not JOB.start(name, ACTIONS[name]):
                return self._send(409, {"error": "another action is running"})
            return self._send(200, {"started": name})
        if path == "/api/kill":
            try:
                uid, force = int(body.get("id")), bool(body.get("force"))
            except (TypeError, ValueError):
                return self._send(400, {"error": "bad id"})
            # Only ids from the current related-process list are accepted (checked again in stop_unit).
            if uid not in {u["id"] for u in list_units()}:
                return self._send(404, {"error": "not a related process (it may have exited)"})
            name = "%s:%d" % ("kill" if force else "stop", uid)
            if not JOB.start(name, lambda log: stop_unit(log, uid, force)):
                return self._send(409, {"error": "another action is running"})
            return self._send(200, {"started": name})
        if path == "/api/settings":
            try:
                return self._send(200, {"settings": save_settings(body.get("settings", {}))})
            except Exception as e:
                return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


def serve(port, open_browser):
    ALLOWED_HOSTS.update({"127.0.0.1:%d" % port, "localhost:%d" % port})
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("Hermes Manager on %s" % url, flush=True)
    if open_browser:
        subprocess.Popen(["open", url])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ---------------------------------------------------------------- CLI

def print_status():
    st = status()
    print("Machine: %s   RAM %d GB   free %s%%   swap %s MB" % (
        st["machine"], st["memory"]["total_mb"] // 1024, st["memory"]["free_percent"],
        st["memory"]["swap_used_mb"]))
    for name in COMPONENTS:
        c = st["components"][name]
        print("  %-8s %s  %s" % (name, "●" if c["running"] else "○", c["detail"]))
    a = st["awake"]
    print("  %-8s %s  %s" % ("awake", "●" if a["on"] else "○",
                             "stays on with lid closed" if a["on"] else "normal sleep"))
    f = st["foreign_ollama"]
    if f and f["takes_api"]:
        print("WARNING: " + f["message"])
    elif f:
        print("Note: another Ollama server (pid %d) also listens on %s." % (f["pid"], f["address"]))
    c = st["context"]
    if c["model_max"] and c["effective"] < c["requested"]:
        print("Note: %s supports at most %d tokens, so %d is used instead of %d." % (
            st["settings"]["model"], c["model_max"], c["effective"], c["requested"]))
    if st["network_exposed"]:
        print("Note: Ollama listens on 0.0.0.0 (other devices on your network can use it).")
    if st["drift"]:
        print("Not in sync with config.json:")
        for d in st["drift"]:
            print("  [%s] %s: have %s, want %s" % (d["where"], d["key"], d["have"], d["want"]))


def main(argv):
    global CLI_ECHO
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "status":
        print_status()
        return 0
    if cmd == "ps":
        for u in list_units():
            flags = (" [answers Hermes]" if u["serves_hermes"] else "") + (" [protected]" if u["protected"] else "")
            print("%-7d %-34s up %-11s %5d MB  %s%s" % (u["id"], u["title"][:34], u["uptime"], u["mem_mb"],
                                                      ",".join(u["ports"]) or "-", flags))
            for m in u["members"][1:]:
                print("        └ %-6d %s" % (m["pid"], m["label"]))
            for n in u["notes"]:
                print("          %s" % n)
        return 0
    if cmd == "kill" and len(argv) >= 2 and argv[1].isdigit():
        CLI_ECHO = True
        uid, force = int(argv[1]), "--force" in argv
        JOB.start("kill", lambda log: stop_unit(log, uid, force))
        while JOB.running or JOB.ok is None:
            time.sleep(0.2)
        return 0 if JOB.ok else 1
    if cmd == "serve":
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8765
        serve(port, "--open" in argv)
        return 0
    if cmd in ("start", "stop", "restart", "awake") and len(argv) == 2:
        key = "%s:%s" % (cmd, argv[1])
    else:
        key = cmd
    if key not in ACTIONS:
        print("Unknown command. Try --help.", file=sys.stderr)
        return 2
    CLI_ECHO = True
    JOB.start(key, ACTIONS[key])
    while JOB.running or JOB.ok is None:
        time.sleep(0.2)
    print()
    print_status()
    return 0 if JOB.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
