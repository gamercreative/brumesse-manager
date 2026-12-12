"""Linking Macs: a runner (the Pro) and configurators (the Air).

Standalone is the default: nothing listens on the network. Turn on "Let other Macs control this
one" and the runner answers on runner_port (default 8766), but only to requests carrying its
pairing key, and only for engine actions (start/stop/restart llama.cpp and Ollama, presets,
loading and pulling models, benchmarks). System actions (passwords, the GPU limit, stay awake,
Hermes config, deleting models, killing processes, login items) only work on the Mac itself.

A configurator stores the runner's address and key, and its window talks to the runner through
its own manager (/api/link/<id>/...), so the key never reaches the web page.
"""
import hmac
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from . import paths
from .util import bearer, http_error_text, read_json, slug, write_json


def _load():
    return read_json(paths.REMOTE_PATH, {"runner_key": None, "links": []})


def _save(data):
    write_json(paths.REMOTE_PATH, data, private=True)


def runner_key(create=True):
    data = _load()
    if not data.get("runner_key") and create:
        data["runner_key"] = secrets.token_urlsafe(24)
        _save(data)
    return data.get("runner_key")


def new_runner_key():
    data = _load()
    data["runner_key"] = secrets.token_urlsafe(24)
    _save(data)
    return data["runner_key"]


def key_ok(given):
    key = runner_key(create=False)
    return bool(key and given) and hmac.compare_digest(given.encode(), key.encode())


# ---------------------------------------------------------------- the runner's listener

_RUNNER = {"server": None, "port": None, "error": None, "clients": {}}


def note_client(name, addr):
    _RUNNER["clients"][name or addr] = {"addr": addr, "seen": time.time()}


def runner_state():
    return {"listening": bool(_RUNNER["server"]), "port": _RUNNER["port"], "error": _RUNNER["error"],
            "clients": [{"name": k, "addr": v["addr"], "seen_ago": int(time.time() - v["seen"])}
                        for k, v in sorted(_RUNNER["clients"].items(), key=lambda kv: -kv[1]["seen"])][:8]}


def start_runner(handler_cls, port):
    stop_runner()
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", int(port)), handler_cls)
    except OSError as e:
        _RUNNER.update(server=None, port=None, error="can't listen on port %s: %s" % (port, e))
        return False
    runner_key()
    _RUNNER.update(server=srv, port=int(port), error=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return True


def stop_runner():
    srv = _RUNNER.get("server")
    if srv:
        srv.shutdown()
        srv.server_close()
    _RUNNER.update(server=None, port=None)


def sync_runner(handler_cls, s):
    """Make the listener match the settings (called at startup and after saving settings)."""
    want = bool(s.get("runner_enabled"))
    port = int(s.get("runner_port") or 8766)
    if want and (not _RUNNER["server"] or _RUNNER["port"] != port):
        start_runner(handler_cls, port)
    elif not want and _RUNNER["server"]:
        stop_runner()


# ---------------------------------------------------------------- the configurator's links

def links(public=True):
    out = []
    for l in _load().get("links", []):
        out.append({k: v for k, v in l.items() if k != "key"} if public else dict(l))
    return out


def get_link(link_id):
    return next((l for l in _load().get("links", []) if l["id"] == link_id), None)


def normalize_url(url, port=8766):
    url = (url or "").strip().rstrip("/")
    if not url:
        raise RuntimeError("Enter the other Mac's address.")
    if "://" not in url:
        url = "http://" + url
    p = urllib.parse.urlparse(url)
    if not p.hostname:
        raise RuntimeError("That address doesn't look right.")
    return "%s://%s:%d" % (p.scheme, p.hostname, p.port or port)


def hello(url, key, timeout=4):
    t0 = time.time()
    req = urllib.request.Request(url + "/api/hello", headers=dict(bearer(key), **{"X-HM-Client": _client_name()}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            import json
            data = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("The other Mac rejected the pairing key.")
        raise RuntimeError(http_error_text(e))
    except Exception as e:
        raise RuntimeError("Can't reach %s: %s" % (url, http_error_text(e)))
    data["ms"] = int((time.time() - t0) * 1000)
    return data


def add_link(url, key, name=None):
    url = normalize_url(url)
    info = hello(url, key)
    data = _load()
    machine = info.get("machine") or name or url
    link_id = slug(machine).lower()[:40]
    data["links"] = [l for l in data.get("links", []) if l["id"] != link_id and l["url"] != url]
    data["links"].append({"id": link_id, "name": name or machine, "machine": machine, "url": url, "key": key,
                          "added": time.strftime("%Y-%m-%d")})
    _save(data)
    return dict(info, id=link_id)


def remove_link(link_id):
    data = _load()
    data["links"] = [l for l in data.get("links", []) if l["id"] != link_id]
    _save(data)


def proxy(link_id, method, path, body=None, timeout=20):
    """Forward a window request to a linked runner. Returns (status code, bytes, content type)."""
    l = get_link(link_id)
    if not l:
        return 404, b'{"error": "no linked Mac with that id"}', "application/json"
    req = urllib.request.Request(l["url"] + path, data=body if method == "POST" else None, method=method,
                                 headers=dict(bearer(l["key"]), **{"Content-Type": "application/json",
                                                                    "X-HM-Client": _client_name()}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "application/json")
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b"{}", "application/json"
    except Exception as e:
        import json
        return 502, json.dumps({"error": "Can't reach %s (%s): %s" % (l["name"], l["url"], http_error_text(e)),
                                "unreachable": True}).encode(), "application/json"


def _client_name():
    from .config import machine_name
    return machine_name()
