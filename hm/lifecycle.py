"""Start all / Stop all / Apply, start at login, and the llama.cpp watchdog."""
import os
import threading
import time

from . import hermes, llama, ollama, paths, system
from .config import settings
from .jobs import JOB
from .registry import COMPONENTS, action
from .util import run, stamp


@action("apply", scope="system", label="Apply settings")
def apply_all(log):
    """Push settings everywhere and restart only what needs it."""
    s = settings()
    hermes_changed = hermes.apply_config(log)
    ollama.apply_env(log)
    srv = ollama.server_env() if ollama.app_server_pid() else None
    problem = None
    # Applying settings must not silently swap engines: with llama.cpp serving and one engine at
    # a time on, or Hermes on an endpoint, leave the Ollama model unloaded.
    skip_model = bool(s.get("exclusive_engines") and llama.procs()) or s.get("hermes_backend") == "endpoint"
    if skip_model and ollama.app_server_pid():
        log("Not loading the Ollama model: %s." % ("llama.cpp is running and one engine at a time is on"
                                                     if llama.procs() else "Hermes uses an endpoint"))
    try:
        if ollama.server_needs_restart(s, srv):
            log("Ollama is running with old settings; restarting it.")
            ollama.start(log, restart=True)
            if not skip_model:
                ollama.load_model(log)
        elif ollama.app_server_pid() and not skip_model:
            ollama.load_model(log)  # reloads only if the loaded context differs
    except RuntimeError as e:
        problem = e  # still restart the gateway so it picks up the new Hermes config
        log("Model step skipped: %s" % e)
    if hermes_changed and hermes.gateway_state()["running"]:
        hermes.gateway_start(log, restart=True)
    if hermes_changed and hermes.desktop_pid():
        log("Hermes desktop is open: restart it to pick up the new settings.")
    if problem:
        raise problem


@action("up", scope="system", label="Start all")
def up(log):
    s = settings()
    steps = list(s.get("start_all") or [])
    if s.get("hermes_backend") == "endpoint" and "model" in steps:
        log("Hermes uses an endpoint, so the Ollama model isn't loaded.")
        steps.remove("model")
    if "llama" in steps and "model" in steps and s.get("exclusive_engines"):
        log("Start all includes both the Ollama model and llama.cpp, and one engine at a time is on: "
            "starting llama.cpp only.")
        steps.remove("model")
    hermes.apply_config(log)
    if s.get("gpu_percent") and system.gpu_limit_mb() != system.wanted_gpu_mb(s):
        try:
            system.apply_gpu_limit(log)
        except RuntimeError as e:
            log("Skipping GPU limit: %s" % e)
    if "ollama" in steps or "model" in steps:
        srv = ollama.server_env() if ollama.app_server_pid() else None
        ollama.start(log, restart=bool(ollama.server_needs_restart(s, srv)))
    if "model" in steps:
        ollama.load_model(log)
    if "llama" in steps:
        llama.start(log)
    if "gateway" in steps:
        hermes.gateway_start(log)
    if "desktop" in steps:
        hermes.desktop_start(log)


@action("down", scope="system", label="Stop all")
def down(log):
    if hermes.desktop_pid():
        hermes.desktop_stop(log)
    if hermes.gateway_state()["running"]:
        hermes.gateway_stop(log)
    ollama.unload_models(log)
    if llama.procs():
        llama.stop(log)


# ---------------------------------------------------------------- start at login

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/open</string><string>-g</string><string>-j</string>
    <string>-a</string><string>%s</string>
    <string>--args</string><string>--hidden</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict></plist>
"""


def login_state():
    return {"enabled": os.path.exists(paths.LOGIN_PLIST), "app": paths.APP_PATH,
            "app_found": os.path.isdir(paths.APP_PATH)}


@action("login:on", scope="system", label="Start at login")
def login_on(log):
    if not os.path.isdir(paths.APP_PATH):
        raise RuntimeError("%s.app isn't in ~/Applications yet. Build it with ./build-app.sh first." % paths.APP_NAME)
    from xml.sax.saxutils import escape
    os.makedirs(os.path.dirname(paths.LOGIN_PLIST), exist_ok=True)
    with open(paths.LOGIN_PLIST, "w") as f:
        f.write(PLIST % (paths.LOGIN_LABEL, escape(paths.APP_PATH)))
    log(paths.APP_NAME + " will open in the background (menu bar only) when you log in. macOS may show a "
        "“Background item added” notice.")


@action("login:off", scope="system", label="Don't start at login")
def login_off(log):
    if os.path.exists(paths.LOGIN_PLIST):
        run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), paths.LOGIN_LABEL)], timeout=10)
        os.remove(paths.LOGIN_PLIST)
    log(paths.APP_NAME + " won't start at login any more.")


# ---------------------------------------------------------------- watchdog + launch

WATCH_EVERY = 10
MAX_RESTARTS = 3          # within RESTART_WINDOW seconds, then give up until you start it again
RESTART_WINDOW = 600


def _note(msg):
    try:
        with open(paths.LLAMA_LOG, "a") as f:
            f.write("=== watchdog %s: %s\n" % (stamp(), msg))
    except OSError:
        pass


def _run_watches(s):
    """Call every component's optional watch(settings, log) hook; one failing hook
    is logged and skipped so it can't stop the watchdog or the other hooks."""
    for c in COMPONENTS:
        fn = getattr(c, "watch", None)
        if fn is None:
            continue
        try:
            fn(s, JOB.log)
        except Exception as e:
            _note("watch hook of %s failed: %s" % (c.key, e))


def watchdog_tick():
    s = settings()
    if not s.get("watchdog"):
        return
    _run_watches(s)
    st = llama.load_state()
    if not st.get("want") or st.get("gave_up") or JOB.running or llama.procs():
        return
    recent = [t for t in st.get("restarts", []) if time.time() - t < RESTART_WINDOW]
    if len(recent) >= MAX_RESTARTS:
        llama.save_state(gave_up=True, want=False)
        _note("llama.cpp crashed %d times in %d minutes; not restarting it again." % (len(recent), RESTART_WINDOW // 60))
        return
    llama.save_state(restarts=recent + [time.time()])
    _note("llama.cpp is not running but should be; restarting preset %s." % st.get("preset"))

    def restart(log):
        log("Watchdog: llama.cpp stopped unexpectedly; restarting preset %s." % st.get("preset"))
        llama.start(log, name=st.get("preset"))
    JOB.start("watchdog: restart llama.cpp", restart)


def start_background(on_launch=True):
    def loop():
        if on_launch:
            time.sleep(3)
            s = settings()
            if s.get("start_all_on_launch") and not JOB.running:
                JOB.start("launch: start all", up)
        while True:
            try:
                watchdog_tick()
            except Exception as e:  # never let the watchdog take the server down
                _note("watchdog error: %s" % e)
            time.sleep(WATCH_EVERY)
    threading.Thread(target=loop, daemon=True).start()
