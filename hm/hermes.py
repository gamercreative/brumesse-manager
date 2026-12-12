"""Hermes: its config (which model and endpoint it uses), the gateway service and the desktop app.

Hermes can use either the Ollama model chosen in Settings (hermes_backend = "ollama"), or any
OpenAI-compatible endpoint, for example the Pro's llama.cpp when Hermes runs on the Air
(hermes_backend = "endpoint"). Changes are written with `hermes config set`, like Hermes's
own setup does.
"""
import os
import re
import subprocess
import time
import urllib.parse

from . import paths
from .config import settings
from .registry import action, component
from .util import run

GATEWAY_LABEL = "ai.hermes.gateway"
DESKTOP_BUNDLE_ID = "com.nousresearch.hermes"
RE_HERMES_DESKTOP = r"^[^ ]*/Hermes\.app/Contents/MacOS/Hermes( |$)"
# provider names Hermes treats the same as "custom" (any OpenAI-compatible server)
CUSTOM_ALIASES = {"custom", "ollama", "llamacpp", "llama.cpp", "lmstudio", "vllm"}


def hermes_bin():
    import shutil
    return shutil.which("hermes") or os.path.join(paths.HOME, ".local/bin/hermes")


def installed():
    return os.path.exists(hermes_bin()) or os.path.isdir(paths.HERMES_HOME)


def read_config():
    """Tiny YAML reader for the few dotted keys we care about (two levels deep)."""
    out = {}
    if not os.path.exists(paths.HERMES_CFG):
        return out
    section = None
    with open(paths.HERMES_CFG) as f:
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


def desired(s):
    from . import ollama
    if s.get("hermes_backend") == "endpoint" and s.get("hermes_endpoint"):
        return {
            "model.provider": "custom",
            "model.base_url": s["hermes_endpoint"].rstrip("/"),
            "model.default": s.get("hermes_endpoint_model") or "",
            "model.context_length": str(int(s.get("hermes_endpoint_ctx") or 32768)),
            "compression.threshold": str(s["compression_threshold"]),
        }
    c = str(ollama.ctx(s))
    return {
        "model.provider": "custom",
        "model.base_url": s["ollama_api"].rstrip("/") + "/v1",
        "model.default": s["model"],
        "model.context_length": c,
        "model.ollama_num_ctx": c,
        "compression.threshold": str(s["compression_threshold"]),
    }


def _same(key, have, want):
    if have is None:
        return False
    if have == want:
        return True
    if key == "model.provider":
        return have.lower() in CUSTOM_ALIASES and want.lower() in CUSTOM_ALIASES
    if key == "model.base_url":
        def norm(u):
            p = urllib.parse.urlparse(u.rstrip("/"))
            host = "127.0.0.1" if p.hostname in ("localhost", "127.0.0.1", "::1") else p.hostname
            return (p.scheme, host, p.port, p.path)
        return norm(have) == norm(want)
    try:
        return float(have) == float(want)
    except (TypeError, ValueError):
        return False


def drift(s):
    if not installed():
        return []
    have = read_config()
    return [{"where": "hermes", "key": k, "want": v, "have": have.get(k)}
            for k, v in desired(s).items() if not _same(k, have.get(k), v)]


def apply_config(log):
    if not installed():
        log("Hermes is not installed on this Mac; skipping its config.")
        return False
    s = settings()
    have = read_config()
    changed = False
    for k, v in desired(s).items():
        if _same(k, have.get(k), v):
            continue
        code, out = run([hermes_bin(), "config", "set", k, v], timeout=60)
        if code != 0:
            raise RuntimeError("hermes config set %s failed: %s" % (k, out))
        log("Hermes %s: %s -> %s" % (k, have.get(k), v))
        changed = True
    if not changed:
        log("Hermes config already matches.")
    return changed


# ---------------------------------------------------------------- gateway (launchd service)

def gateway_state():
    uid = os.getuid()
    code, out = run(["launchctl", "print", "gui/%d/%s" % (uid, GATEWAY_LABEL)], timeout=10)
    plist = os.path.join(paths.HOME, "Library/LaunchAgents/%s.plist" % GATEWAY_LABEL)
    if code != 0:
        return {"installed": os.path.exists(plist), "running": False, "pid": None}
    pid = re.search(r"\bpid = (\d+)", out)
    state = re.search(r"\bstate = (\w+)", out)
    return {"installed": True, "running": bool(pid) and bool(state and state.group(1) == "running"),
            "pid": int(pid.group(1)) if pid else None}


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


# ---------------------------------------------------------------- desktop app

def desktop_pid():
    code, out = run(["pgrep", "-f", RE_HERMES_DESKTOP])
    return int(out.split()[0]) if code == 0 and out else None


def desktop_start(log, restart=False):
    from .ollama import ollama_bin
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


action("start:gateway", scope="engine", label="Start gateway")(lambda log: gateway_start(log))
action("restart:gateway", scope="engine", label="Restart gateway")(lambda log: gateway_start(log, restart=True))
action("stop:gateway", scope="engine", label="Stop gateway")(gateway_stop)
action("start:desktop", scope="system", label="Open Hermes desktop")(lambda log: desktop_start(log))
action("restart:desktop", scope="system", label="Restart Hermes desktop")(lambda log: desktop_start(log, restart=True))
action("stop:desktop", scope="system", label="Close Hermes desktop")(desktop_stop)


@component("gateway", "Hermes gateway", 40, icon="gateway")
def card_gateway(s):
    gw = gateway_state()
    if gw["running"]:
        uses = s.get("hermes_endpoint") if s.get("hermes_backend") == "endpoint" else "Ollama"
        return {"running": True, "detail": "pid %s · uses %s" % (gw["pid"], uses)}
    return {"running": False, "detail": "stopped" if gw["installed"] else
            ("service not installed" if installed() else "Hermes not installed"),
            "missing": not installed()}


@component("desktop", "Hermes desktop", 50, scope="system", icon="window")
def card_desktop(s):
    pid = desktop_pid()
    return {"running": bool(pid), "detail": ("pid %s" % pid) if pid else "closed"}
