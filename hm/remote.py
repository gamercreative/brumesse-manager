"""Linking machines: runners (the Pro, a Linux box) and configurators (the Air).

Standalone is the default: nothing listens on the network. Turn the runner on (the Devices page,
or `manager.py runner on`) and it answers on runner_bind:runner_port, over TLS only, and only to
devices added here. Each device has its own key, which signs every request (HMAC-SHA256; the key
itself never travels over the network), and its own rights:

  view    read what the window shows
  engine  start/stop/restart llama.cpp and Ollama, presets, loading and pulling models, benchmarks
  chat    the chat, while chat_enabled and chat_remote are on too

System actions (passwords, the GPU limit, stay awake, Hermes config, deleting models, killing
processes, login items) only work on the machine itself. Revoking one device leaves the others alone.

runner_bind is an address, "tailscale" for this machine's Tailscale address, or "lan" for its
address on the local network. Empty means the platform's default: 0.0.0.0 on a Mac (as before
2.4), tailscale on Linux, where the runner should never answer the LAN unless asked to. While
there is no such address yet the runner stays off and the server retries, and it follows an
address that changes; it never falls back to 0.0.0.0.

A configurator stores the runner's address, its own key and the fingerprint of the runner's
certificate (all from the pairing code), and its window talks to the runner through its own manager
(/api/link/<id>/...), so the key never reaches the web page. The encryption itself is in secure.py,
and the reasons are in docs/adr/0001-links.md.
"""
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse

from . import paths, secure
from .platform import P
from .util import http_error_text, read_json, slug, write_json
from .registry import page

page("devices", "Devices", "devices", 70, scope="local", custom=True)


_REMOTE_LOCK = threading.Lock()


@contextlib.contextmanager
def _changing():
    """Hold this around every read-change-write of remote.json. The server and `manager.py` in a
    terminal both write it: without the file lock, one could bring back a device the other revoked."""
    with _REMOTE_LOCK:
        os.makedirs(os.path.dirname(paths.REMOTE_PATH), exist_ok=True)
        fd = os.open(paths.REMOTE_PATH + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing the file lets go of the flock


def _load():
    return read_json(paths.REMOTE_PATH, {"runner_key": None, "links": []})


def _save(data):
    write_json(paths.REMOTE_PATH, data, private=True)


# ---------------------------------------------------------------- devices that may control this machine

RIGHTS = ("view", "engine", "chat")
DEFAULT_RIGHTS = ("view", "engine")
SHARED = "shared"  # the device id of links made before 2.7, which all hold the same runner_key


def _shared_device(data):
    key = data.get("runner_key")
    return {"id": SHARED, "name": "Older links", "key": key, "may": list(DEFAULT_RIGHTS)} if key else None


def _devices(data):
    old = _shared_device(data)
    return list(data.get("devices") or []) + ([old] if old else [])


def get_device(device_id):
    """The device with its key, read from the file every time: revoking one works at once."""
    return next((d for d in _devices(_load()) if d["id"] == device_id), None)


def devices():
    """Every device without its key, for the window and the terminal."""
    with _CLIENTS_LOCK:
        seen = dict(_RUNNER["clients"])
    out = []
    for d in _devices(_load()):
        c = seen.get(d["id"])
        out.append({"id": d["id"], "name": d["name"], "may": d["may"], "added": d.get("added"),
                    "shared": d["id"] == SHARED, "addr": c["addr"] if c else None,
                    "seen_ago": int(time.time() - c["seen"]) if c else None})
    return out


def check_rights(may):
    """Rights in their usual order. view is always one of them: without it a link shows nothing."""
    if not isinstance(may, (list, tuple)) or any(m not in RIGHTS for m in may):
        raise RuntimeError("Rights are some of: %s." % ", ".join(RIGHTS))
    return [r for r in RIGHTS if r == "view" or r in may]


def add_device(name, may=DEFAULT_RIGHTS):
    """Returns (device without its key, pairing code). The code can't be shown a second time."""
    name = " ".join(str(name or "").split())
    if not name or len(name) > 40 or not name.isprintable():
        raise RuntimeError("Give the device a name of up to 40 characters, for example Air.")
    may = check_rights(may)
    with _changing():
        data = _load()
        if name.lower() == SHARED or any(name.lower() == d["name"].lower() for d in _devices(data)):
            raise RuntimeError("There is already a device called %s. Revoke it first, or pick another name." % name)
        fp = secure.fingerprint(secure.identity(paths.LINK_IDENTITY))
        d = {"id": secure.new_id(), "name": name, "key": secure.new_key(), "may": may,
             "added": time.strftime("%Y-%m-%d")}
        data.setdefault("devices", []).append(d)
        _save(data)
    return {k: v for k, v in d.items() if k != "key"}, secure.make_code(fp, d["id"], d["key"])


def set_rights(device_id, may):
    may = check_rights(may)
    if device_id == SHARED:
        raise RuntimeError("Older links can only be revoked. Add the machine as a device to choose its rights.")
    with _changing():
        data = _load()
        d = next((d for d in data.get("devices") or [] if d["id"] == device_id), None)
        if not d:
            raise RuntimeError("No such device.")
        d["may"] = may
        _save(data)


def revoke_device(device_id):
    with _changing():
        data = _load()
        if not any(d["id"] == device_id for d in _devices(data)):
            raise RuntimeError("No such device.")
        if device_id == SHARED:
            data["runner_key"] = None
        else:
            data["devices"] = [d for d in data["devices"] if d["id"] != device_id]
        _save(data)
    with _CLIENTS_LOCK:
        _RUNNER["clients"].pop(device_id, None)


# ---------------------------------------------------------------- HMAC request signing

_NONCE_LOCK = threading.Lock()
_NONCE_SEEN = {}  # nonce -> when we saw it; stops a captured request being replayed


def _canonical(device, method, path, ts, nonce, body):
    return "brumesse-link-2\n%s\n%s\n%s\n%s\n%s\n%s" % (device, method.upper(), path, ts, nonce,
                                                         hashlib.sha256(body or b"").hexdigest())


def _key_bytes(key):
    if isinstance(key, bytes):
        return key
    return (key or "").encode("utf-8")


def sign(key, method, path, body=None, device=SHARED):
    """Headers proving the request comes from `device`, the one holding `key`. The key itself never leaves."""
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    sig = hmac.new(_key_bytes(key), _canonical(device, method, path, ts, nonce, body).encode("utf-8"),
                   hashlib.sha256).hexdigest()
    return {"X-HM-Device": device, "X-HM-Timestamp": ts, "X-HM-Nonce": nonce, "X-HM-Signature": sig}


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
    device = headers.get("X-HM-Device") or SHARED
    if not (ts and nonce and sig):
        return False, "missing signature"
    try:
        when = int(ts)
    except ValueError:
        return False, "bad signature"
    if abs(now - when) > 60:
        return False, "expired"
    expected = hmac.new(_key_bytes(key), _canonical(device, method, path, ts, nonce, body).encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.encode("utf-8", "replace"), expected.encode()):
        return False, "bad signature"
    with _NONCE_LOCK:
        for old in [k for k, t in _NONCE_SEEN.items() if now - t > 120]:
            del _NONCE_SEEN[old]  # older than the 60 s window either side: can't be replayed anyway
        if nonce in _NONCE_SEEN:
            return False, "replayed"
        _NONCE_SEEN[nonce] = now
    return True, ""


def authenticate(method, path, body, headers):
    """(device, "") for a request signed by a device we know, else (None, reason): the reasons of
    verify(), and "unknown device" for one that was revoked or never added."""
    if not headers.get("X-HM-Signature"):
        return None, "missing signature"
    device = get_device(headers.get("X-HM-Device") or SHARED)
    if not device:
        return None, "unknown device"
    ok, reason = verify(device["key"], method, path, body, headers)
    return (device, "") if ok else (None, reason)


def certificate_proof(nonce):
    """For a link from before 2.7: shows that this machine, which knows the shared key, owns its
    certificate. None when there is no shared key (any more)."""
    key = _load().get("runner_key")
    return secure.proof(key, nonce, secure.fingerprint(paths.LINK_IDENTITY)) if key else None


# ---------------------------------------------------------------- the runner's listener

_RUNNER = {"server": None, "bind": None, "host": None, "port": None, "error": None, "clients": {}}
_CLIENTS_LOCK = threading.Lock()  # guards _RUNNER["clients"], written by request handler threads


def note_client(device, addr):
    with _CLIENTS_LOCK:
        _RUNNER["clients"][device["id"]] = {"name": device["name"], "addr": addr, "seen": time.time()}


def runner_bind(s):
    return (s.get("runner_bind") or "").strip() or P.default_runner_bind()


def bind_host(s):
    """(address to listen on, None) or (None, why not)."""
    bind = runner_bind(s)
    if bind == "tailscale":
        ip = P.tailscale_ip()
        return (ip, None) if ip else (None, "waiting for Tailscale (no address from `tailscale ip -4`)")
    if bind == "lan":
        ip = P.lan_ip()
        return (ip, None) if ip else (None, "waiting for a network address")
    return bind, None


def runner_state():
    with _CLIENTS_LOCK:
        clients = dict(_RUNNER["clients"])
    return {"listening": bool(_RUNNER["server"]), "host": _RUNNER["host"], "port": _RUNNER["port"],
            "error": _RUNNER["error"],
            "clients": [{"name": c["name"], "addr": c["addr"], "seen_ago": int(time.time() - c["seen"])}
                        for c in sorted(clients.values(), key=lambda c: -c["seen"])][:8]}


def _say(msg):
    """Runner changes go to the manager's log (stderr: Brumesse.log, or the journal on Linux)."""
    import sys
    sys.stderr.write("Brumesse: %s\n" % msg)
    sys.stderr.flush()


def start_runner(handler_cls, host, port, bind=None):
    stop_runner()
    try:
        with _changing():
            identity = secure.identity(paths.LINK_IDENTITY)
        srv = secure.RunnerServer((host, int(port)), handler_cls, identity)
    except (OSError, RuntimeError, OverflowError) as e:  # never plain HTTP instead; OverflowError: no such port
        error = "can't listen on %s:%s: %s" % (host, port, e)
        if error != _RUNNER["error"]:
            _say("runner " + error)
        _RUNNER.update(server=None, host=None, port=None, error=error)
        return False
    _RUNNER.update(server=srv, bind=bind or host, host=host, port=int(port), error=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _say("runner listening on %s:%d for linked machines" % (host, int(port)))
    return True


def stop_runner():
    srv = _RUNNER.get("server")
    if srv:
        srv.shutdown()
        srv.server_close()
        _say("runner stopped")
    _RUNNER.update(server=None, bind=None, host=None, port=None)


_SYNC_LOCK = threading.Lock()


def sync_runner(handler_cls, s):
    """Make the listener match the settings. Called at startup, after saving settings, and every
    few seconds by the server: that picks up `manager.py runner on|off` from another process and
    retries while there is no address yet."""
    with _SYNC_LOCK:
        if not s.get("runner_enabled"):
            if _RUNNER["server"]:
                stop_runner()
            _RUNNER["error"] = None
            return
        port, bind = int(s.get("runner_port") or 8766), runner_bind(s)
        host, why = bind_host(s)
        if host is None:
            # The network went away after we bound to its address: keep that socket, it works again
            # when the address comes back. Any other listener (say 0.0.0.0 before the setting
            # changed) closes.
            if _RUNNER["server"] and (_RUNNER["bind"], _RUNNER["port"]) == (bind, port):
                return
            if _RUNNER["server"]:
                stop_runner()
            if why != _RUNNER["error"]:
                _say("runner not started: %s; retrying" % why)
            _RUNNER["error"] = why
            return
        if not _RUNNER["server"] or (_RUNNER["host"], _RUNNER["port"]) != (host, port):
            start_runner(handler_cls, host, port, bind)


# ---------------------------------------------------------------- the configurator's links

def links(public=True):
    out = []
    for l in _load().get("links", []):
        out.append({k: v for k, v in l.items() if k not in ("key", "fingerprint")} if public else dict(l))
    return out


def get_link(link_id):
    return next((l for l in _load().get("links", []) if l["id"] == link_id), None)


def normalize_url(url, port=8766):
    """https://host:port, whatever scheme was typed: links are always encrypted."""
    url = re.sub(r"^https?:/*", "", (url or "").strip(), flags=re.I)
    if not url:
        raise RuntimeError("Enter the other machine's address.")
    p = urllib.parse.urlparse("https://" + url)
    try:
        host, port = p.hostname, p.port or port
    except ValueError:  # a port that isn't one
        host = None
    if not host:
        raise RuntimeError("That address doesn't look right.")
    return "https://%s:%d" % (host, port)


def _fetch(url, fp, method, path, body=None, headers=None, timeout=20):
    """One request over a pinned connection: (status, bytes, content type, fingerprint seen).
    Goes straight to the machine: no proxy, no redirects."""
    p = urllib.parse.urlparse(url)
    conn = secure.PinnedConnection(p.hostname, p.port, fp, timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, r.read(), r.headers.get("Content-Type", "application/json"), conn.seen
    finally:
        conn.close()


def _json(data):
    try:
        out = json.loads(data.decode() or "{}")
    except ValueError:
        out = None
    return out if isinstance(out, dict) else {}


REFUSED = {
    "unknown device": "it no longer accepts this machine. Pair again with a new code",
    "bad signature": "it rejected this machine's key. Pair again with a new code",
    "expired": "the clocks of the two machines differ by more than a minute. Set both to automatic time",
}


def _signed(link, method, path, body=None, timeout=20):
    """Send a signed request to a linked machine. A refusal (401) comes back in plain words."""
    headers = {"Content-Type": "application/json"}
    headers.update(sign(link["key"], method, path, body, link.get("device") or SHARED))
    code, data, ctype, _ = _fetch(link["url"], bytes.fromhex(link["fingerprint"]), method, path,
                                  body if method == "POST" else None, headers, timeout)
    if code == 401:
        reason = _json(data).get("error")
        data = json.dumps({"error": "%s refused: %s." % (link["name"], REFUSED.get(reason, reason))}).encode()
    return code, data, ctype


def _move_over(link, timeout):
    """Give a link from before 2.7 the fingerprint it lacks. The other machine proves its certificate
    with the key both already share; only a random number is sent before that."""
    url, nonce = normalize_url(link["url"]), secrets.token_hex(32)
    code, data, _, fp = _fetch(url, None, "GET", "/api/link-proof?nonce=" + nonce, timeout=timeout)
    given = str(_json(data).get("proof") or "")
    if code != 200 or not hmac.compare_digest(given.encode("utf-8", "replace"),
                                              secure.proof(link["key"], nonce, fp).encode()):
        raise secure.WrongMachine("this link is from before 2.7 and that machine doesn't know its key (any more). "
                                  "Pair again with a new code")
    new = {"url": url, "fingerprint": fp.hex(), "device": SHARED}
    with _changing():
        data = _load()
        for l in data.get("links", []):
            if l["id"] == link["id"] and l["key"] == link["key"] and not l.get("fingerprint"):
                l.update(new)
                _save(data)
    return dict(link, **new)


def _ready(link, timeout):
    return link if link.get("fingerprint") else _move_over(link, timeout)


def hello(link, timeout=4):
    """Who is there, and how fast? Raises RuntimeError with the reason when it doesn't work."""
    t0 = time.time()
    try:
        code, data, _ = _signed(_ready(link, timeout), "GET", "/api/hello", timeout=timeout)
    except Exception as e:
        raise RuntimeError("Can't link to %s: %s." % (link["url"], http_error_text(e)))
    info = _json(data)
    if code != 200:
        raise RuntimeError(info.get("error") or "HTTP %d" % code)
    info["ms"] = int((time.time() - t0) * 1000)
    return info


def test_link(link_id):
    l = get_link(link_id)
    if not l:
        raise LookupError("no such link")
    return hello(l)


def add_link(url, code, name=None):
    url = normalize_url(url)
    fp, device, key = secure.read_code(code)
    link = {"name": name or url, "url": url, "key": key, "device": device, "fingerprint": fp.hex()}
    info = hello(link)  # network call first, never under the lock
    machine = str(info.get("machine") or name or url)
    link.update(id=slug(machine).lower()[:40], name=name or machine, machine=machine, added=time.strftime("%Y-%m-%d"))
    with _changing():
        data = _load()
        data["links"] = [l for l in data.get("links", [])
                         if l["id"] != link["id"] and normalize_url(l["url"]) != url] + [link]
        _save(data)
    return dict(info, id=link["id"])


def remove_link(link_id):
    with _changing():
        data = _load()
        data["links"] = [l for l in data.get("links", []) if l["id"] != link_id]
        _save(data)


def proxy(link_id, method, path, body=None, timeout=20):
    """Forward a window request to a linked runner. Returns (status code, bytes, content type)."""
    l = get_link(link_id)
    if not l:
        return 404, b'{"error": "no linked machine with that id"}', "application/json"
    try:
        code, data, ctype = _signed(_ready(l, timeout), method, path, body, timeout)
        return code, data or b"{}", ctype
    except Exception as e:
        return 502, json.dumps({"error": "Can't reach %s (%s): %s" % (l["name"], l["url"], http_error_text(e)),
                                "unreachable": True}).encode(), "application/json"
