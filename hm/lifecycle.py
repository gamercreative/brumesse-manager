"""Start all / Stop all / Apply, start at login, and what runs in the background."""
import sys
import threading
import time

from . import agents, health, hermes, llama, logbook, ollama, reports, system, watchdog
from .config import settings
from .jobs import JOB
from .platform import P
from .registry import action


@action("apply", scope="system", label="Apply settings")
def apply_all(log):
    """Push settings everywhere and restart only what needs it."""
    s = settings()
    hermes_changed = hermes.apply_config(log)
    ollama.apply_env(log)
    srv = ollama.server_env() if ollama.server_pid() else None
    problem = None
    # Applying settings must not silently swap engines: with llama.cpp serving and one engine at
    # a time on, or Hermes on an endpoint, leave the Ollama model unloaded.
    skip_model = bool(s.get("exclusive_engines") and llama.procs()) or s.get("hermes_backend") == "endpoint"
    if skip_model and ollama.server_pid():
        log("Not loading the Ollama model: %s." % ("llama.cpp is running and one engine at a time is on"
                                                     if llama.procs() else "Hermes uses an endpoint"))
    try:
        if ollama.server_needs_restart(s, srv):
            log("Ollama is running with old settings; restarting it.")
            ollama.start(log, restart=True)
            if not skip_model:
                ollama.load_model(log)
        elif ollama.server_pid() and not skip_model:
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
    if "gpu_limit" in P.features and s.get("gpu_percent") and system.gpu_limit_mb() != system.wanted_gpu_mb(s):
        try:
            system.apply_gpu_limit(log)
        except RuntimeError as e:
            log("Skipping GPU limit: %s" % e)
    if "ollama" in steps or "model" in steps:
        srv = ollama.server_env() if ollama.server_pid() else None
        ollama.start(log, restart=bool(ollama.server_needs_restart(s, srv)))
    if "model" in steps:
        ollama.load_model(log)
    if "llama" in steps:
        llama.start(log)
    if "gateway" in steps:
        hermes.gateway_start(log)
    if "desktop" in steps and "hermes_desktop" in P.features:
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

def login_state():
    return P.autostart_state()


action("login:on", scope="system", label="Start at login", needs="autostart")(lambda log: P.autostart(True, log))
action("login:off", scope="system", label="Don't start at login", needs="autostart")(lambda log: P.autostart(False, log))


# ---------------------------------------------------------------- at launch: Start all, then the loops

def start_background(on_launch=True):
    def loop():
        if on_launch:
            time.sleep(3)
            s = settings()
            if s.get("start_all_on_launch") and not JOB.running:
                JOB.start("launch: start all", up)
        while True:
            try:
                watchdog.tick()
            except Exception as e:  # never let the watchdog take the server down
                print("Brumesse: watchdog error: %s" % e, file=sys.stderr, flush=True)
            time.sleep(watchdog.WATCH_EVERY)
    threading.Thread(target=loop, daemon=True).start()
    health.start_background()  # its own thread: a slow sensor must not hold up the watchdog
    agents.start_background()  # and so must a linked machine that is off
    logbook.start_background()
    reports.start_background()  # a model can take minutes to answer
