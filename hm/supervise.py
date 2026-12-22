"""Which services you asked for, so the watchdog knows what to keep running.

Ollama and the Hermes gateway write here when they are started or stopped through Brumesse:
  want      you started it and have not stopped it since
  stopped   when you last stopped it (a restart that was under way must not undo that)
  gave_up, tries, restarts   the watchdog's own bookkeeping (see watchdog.py)
llama.cpp keeps the same fields in its own state file (llama.load_state)."""
import threading

from . import paths
from .util import read_json, write_json

_LOCK = threading.Lock()


def load(name):
    return read_json(paths.SERVICES_STATE, {}).get(name) or {}


def save(name, **changes):
    with _LOCK:
        everything = read_json(paths.SERVICES_STATE, {})
        everything[name] = dict(everything.get(name) or {}, **changes)
        write_json(paths.SERVICES_STATE, everything)
        return everything[name]
