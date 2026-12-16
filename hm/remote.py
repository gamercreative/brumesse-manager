"""Linking Macs: a runner (the Pro) and configurators (the Air).

Standalone is the default: nothing listens on the network. Turn on "Let other Macs control this
one" and the runner answers on runner_port (default 8766), but only to requests signed with its
pairing key (HMAC-SHA256; the key itself never travels over the network), and only for engine
actions (start/stop/restart llama.cpp and Ollama, presets, loading and pulling models,
benchmarks). System actions (passwords, the GPU limit, stay awake, Hermes config, deleting
models, killing processes, login items) only work on the Mac itself.

A configurator stores the runner's address and key, and its window talks to the runner through
its own manager (/api/link/<id>/...), so the key never reaches the web page.
"""
import hashlib
import hmac
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from . import paths
from .util import http_error_text, read_json, slug, write_json


_REMOTE_LOCK = threading.Lock()  # serializes read-modify-write of remote.json across server threads


def _load():
    return read_json(paths.REMOTE_PATH, {"runner_key": None, "links": []})


def _save(data):
    write_json(paths.REMOTE_PATH, data, private=True)


def runner_key(create=True):
    with _REMOTE_LOCK:
        data = _load()
        if not data.get("runner_key") and create:
            data["runner_key"] = secrets.token_urlsafe(24)
            _save(data)
        return data.get("runner_key")


def new_runner_key():
    with _REMOTE_LOCK:
        data = _load()
        data["runner_key"] = secrets.token_urlsafe(24)
        _save(data)
        return data["runner_key"]


# ---------------------------------------------------------------- HMAC request signing

_NONCE_LOCK = threading.Lock()
_NONCE_SEEN = {}  # nonce -> when we saw it; stops a captured request being replayed


def _canonical(method, path, ts, nonce, body):
    return "%s\n%s\n%s\n%s\n%s" % (method.upper(), path, ts, nonce, hashlib.sha256(body or b"").hexdigest())


def _key_bytes(key):
    if isinstance(key, bytes):
        return key
    return (key or "").encode("utf-8")


def sign(key, method, path, body=None):
    """Headers proving the request comes from someone holding `key` — the key itself never leaves."""
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    sig = hmac.new(_key_bytes(key), _canonical(method, path, ts, nonce, body).encode("utf-8"),
                   hashlib.sha256).hexdigest()
    return {"X-HM-Timestamp": ts, "X-HM-Nonce": nonce, "X-HM-Signature": sig}


def verify(key, method, path, body, headers):
    """Check signed headers. Returns (ok, reason); reason is one of: no pairing key,
    missing signature, expired, bad signature, replayed ("" when ok).

    The nonce is remembered only once the signature is valid, so someone without the key
    can neither burn a real client's nonce nor fill the cache."""
    if not key:
        return False, "no pairing key"
    now = time.time()
    ts = headers.get("X-HM-Timestamp") or ""
    nonce = headers.get("X-HM-Nonce") or ""
    sig = headers.get("X-HM-Signature") or ""
    if not (ts and nonce and sig):
        return False, "missing signature"
    try:
        when = int(ts)
    except ValueError:
        return False, "bad signature"
    if abs(now - when) > 60:
        return False, "expired"
    expected = hmac.new(_key_bytes(key), _canonical(method, path, ts, nonce, body).encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False, "bad signature"
    with _NONCE_LOCK:
        for old in [k for k, t in _NONCE_SEEN.items() if now - t > 120]:
            del _NONCE_SEEN[old]  # older than the 60 s window either side: can't be replayed anyway
        if nonce in _NONCE_SEEN:
            return False, "replayed"
        _NONCE_SEEN[nonce] = now
    return True, ""


# ---------------------------------------------------------------- the runner's listener

_RUNNER = {"server": None, "port": None, "error": None, "clients": {}}
_CLIENTS_LOCK = threading.Lock()  # guards _RUNNER["clients"], written by request handler threads


def note_client(name, addr):
    with _CLIENTS_LOCK:
        _RUNNER["clients"][name or addr] = {"addr": addr, "seen": time.time()}


def runner_state():
    with _CLIENTS_LOCK:
        clients = dict(_RUNNER["clients"])
    return {"listening": bool(_RUNNER["server"]), "port": _RUNNER["port"], "error": _RUNNER["error"],
            "clients": [{"name": k, "addr": v["addr"], "seen_ago": int(time.time() - v["seen"])}
                        for k, v in sorted(clients.items(), key=lambda kv: -kv[1]["seen"])][:8]}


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
    headers = {"X-HM-Client": _client_name()}
    headers.update(sign(key, "GET", "/api/hello", None))
    req = urllib.request.Request(url + "/api/hello", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            import json
            data = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            import json
            try:
                info = json.loads(e.read().decode() or "{}")
            except ValueError:
                info = {}
            if info.get("auth") == "hmac-v1":
                raise RuntimeError("The other Mac rejected the pairing key.")
            raise RuntimeError("The other Mac must be updated to the same Brumesse version.")
        if e.code == 403:
            raise RuntimeError("The other Mac rejected the pairing key.")
        raise RuntimeError(http_error_text(e))
    except Exception as e:
        raise RuntimeError("Can't reach %s: %s" % (url, http_error_text(e)))
    data["ms"] = int((time.time() - t0) * 1000)
    return data


def add_link(url, key, name=None):
    url = normalize_url(url)
    info = hello(url, key)  # network call first, never under the lock
    with _REMOTE_LOCK:
        data = _load()
        machine = info.get("machine") or name or url
        link_id = slug(machine).lower()[:40]
        data["links"] = [l for l in data.get("links", []) if l["id"] != link_id and l["url"] != url]
        data["links"].append({"id": link_id, "name": name or machine, "machine": machine, "url": url, "key": key,
                              "added": time.strftime("%Y-%m-%d")})
        _save(data)
    return dict(info, id=link_id)


def remove_link(link_id):
    with _REMOTE_LOCK:
        data = _load()
        data["links"] = [l for l in data.get("links", []) if l["id"] != link_id]
        _save(data)


def proxy(link_id, method, path, body=None, timeout=20):
    """Forward a window request to a linked runner. Returns (status code, bytes, content type)."""
    l = get_link(link_id)
    if not l:
        return 404, b'{"error": "no linked Mac with that id"}', "application/json"
    headers = {"Content-Type": "application/json", "X-HM-Client": _client_name()}
    headers.update(sign(l["key"], method, path, body))
    req = urllib.request.Request(l["url"] + path, data=body if method == "POST" else None, method=method,
                                 headers=headers)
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
