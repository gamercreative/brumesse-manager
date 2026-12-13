"""Fleet: a read-only look at every linked Mac.

One component card on the overview lists each link's reachability and which
engine (llama.cpp / Ollama) is serving on that Mac; the Fleet page shows the
same as a table. Probes go through remote.proxy and are cached briefly so the
overview refresh never blocks on unreachable machines.
"""
import json
import threading
import time

from hm import registry, remote

MODULE = {"key": "fleet", "label": "Fleet", "order": 50,
          "page": {"label": "Fleet", "icon": "devices", "script": "fleet.js"}}

_TTL = 20.0  # seconds a probe result stays fresh
_LOCK = threading.Lock()
_CACHE = {}  # link id -> (timestamp, info dict)


def _engines(doc):
    """Which engines the linked Mac reports running in its /api/status payload."""
    engines = []
    ll = doc.get("llama")
    if isinstance(ll, dict) and ll.get("running"):
        engines.append("llama.cpp")
    for c in doc.get("cards") or []:
        if isinstance(c, dict) and c.get("key") == "ollama" and c.get("running"):
            engines.append("Ollama")
            break
    if "Ollama" not in engines and doc.get("loaded"):
        engines.append("Ollama")  # models in memory imply the server answers
    return engines


def _probe(link):
    """Reachability + engine of one linked Mac, cached for _TTL seconds."""
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(link["id"])
        if hit and now - hit[0] < _TTL:
            return hit[1]
    info = {"reachable": False, "engine": "offline"}
    try:
        code, data, _ctype = remote.proxy(link["id"], "GET", "/api/status", timeout=2)
        doc = json.loads(data.decode("utf-8")) if data else {}
        if not isinstance(doc, dict):
            doc = {}
        if code == 200 and not doc.get("unreachable"):
            engines = _engines(doc)
            info = {"reachable": True, "engine": " + ".join(engines) if engines else "no engine"}
        elif doc.get("unreachable"):
            info = {"reachable": False, "engine": "offline"}
        else:
            info = {"reachable": False, "engine": "http %s" % code}
    except Exception:
        info = {"reachable": False, "engine": "offline"}
    with _LOCK:
        _CACHE[link["id"]] = (now, info)
    return info


def _fleet(_s=None):
    links = remote.links()
    with _LOCK:  # drop entries for links removed since the last call
        for lid in [lid for lid in _CACHE if lid not in {l["id"] for l in links}]:
            del _CACHE[lid]
    if not links:
        return {"running": False, "detail": "no linked Macs", "missing": True}
    parts, up = [], 0
    for l in links:
        info = _probe(l)
        if info["reachable"]:
            up += 1
        parts.append("%s %s (%s)" % (l["name"], "up" if info["reachable"] else "down", info["engine"]))
    return {"running": up > 0,
            "detail": "%d/%d up: %s" % (up, len(links), " · ".join(parts)),
            "missing": True}


registry.component("fleet", "Fleet", 50, scope="system", icon="devices")(_fleet)