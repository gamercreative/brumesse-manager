"""Rules between engines. With "one engine at a time" on, llama.cpp and Ollama never both hold
a model, so two big models can't push a 32 GB machine into swap."""
from . import llama, ollama
from .util import http_json


def make_room_for_llama(log, s):
    """Free Ollama's model memory before llama.cpp loads its own."""
    if not s.get("exclusive_engines") or not ollama.server_pid():
        return
    try:
        loaded = http_json(s["ollama_api"] + "/api/ps", timeout=3).get("models", [])
    except Exception:
        return
    if not loaded:
        return
    log("One engine at a time: unloading Ollama models first (%s)." % ", ".join(m["name"] for m in loaded))
    try:
        ollama.unload_models(log)
    except RuntimeError as e:
        log("Could not unload Ollama models: %s" % e)
    from . import hermes
    if hermes.gateway_state()["running"] and s.get("hermes_backend") == "ollama":
        log("Note: the Hermes gateway uses Ollama and will load its model again on its next message.")


def make_room_for_ollama(log, s):
    if s.get("exclusive_engines") and llama.procs():
        log("One engine at a time: stopping llama.cpp before Ollama loads a model.")
        llama.stop(log)


def conflict(loaded, ll, total_mb):
    if ll.get("running") and loaded:
        return ("llama.cpp (%s) and Ollama (%s) both hold a model in memory. On %d GB that can push the "
                "machine into swap; stop one of them." % (
                    ll.get("alias") or ll.get("preset") or "llama-server",
                    ", ".join(m["name"] for m in loaded), total_mb // 1024))
    return None
