"""The local web server the window talks to, and (optionally) the runner listener for linked Macs.

Local:  127.0.0.1 only, checks the Host header (no DNS rebinding) and a per-run token (other web
        pages can't drive it). Serves the window from ui/.
Runner: 0.0.0.0:runner_port, only when enabled, only with the pairing key, and only the routes
        and actions marked remote (engine scope). See remote.py.
"""
import json
import mimetypes
import os
import re
import secrets
import sys
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Importing the engines registers their cards and actions.
from . import bench, clients, fans, hermes, lifecycle, library, llama, modules, ollama, paths, processes, registry, remote, system
from . import VERSION
from .config import machine_name, save_settings, settings
from .jobs import JOB
from .status import status
from .util import tail

modules.load_all()  # drop-in modules/ packages register their cards and actions too

TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = set()
ROUTES = {}


class Request(object):
    def __init__(self, method, path, query, body, remote_call, client):
        self.method, self.path, self.query, self.body = method, path, query, body
        self.remote, self.client = remote_call, client

    def q(self, name, default=None):
        return self.query.get(name, [default])[0]


def route(method, path, remote_ok=False):
    def wrap(fn):
        ROUTES[(method, path)] = (fn, remote_ok)
        return fn
    return wrap


def _start_job(name, fn, label=None):
    if not JOB.start(label or name, fn):
        return 409, {"error": "Another action is running (%s). Try again when it finishes." % JOB.name}
    return 200, {"started": name}


# ---------------------------------------------------------------- read

@route("GET", "/api/hello", remote_ok=True)
def r_hello(req):
    return {"machine": machine_name(), "version": VERSION, "mac": system.mac_info(), "remote": req.remote,
            "auth": "hmac-v1"}


# The built-in sidebar pages, in the order main.js has always shown them.
BUILTIN_PAGES = [
    {"id": "overview", "title": "Overview", "icon": "grid", "scope": "target"},
    {"id": "llama", "title": "llama.cpp", "icon": "chip", "scope": "target"},
    {"id": "models", "title": "Models", "icon": "cube", "scope": "target", "interval": 10000},
    {"id": "bench", "title": "Benchmark", "icon": "gauge", "scope": "target", "interval": 4000},
    {"id": "fans", "title": "Fans", "icon": "fan", "scope": "target"},
    {"id": "clients", "title": "Clients", "icon": "plug", "scope": "local"},
    {"id": "devices", "title": "Devices", "icon": "devices", "scope": "local"},
    {"id": "settings", "title": "Settings", "icon": "sliders", "scope": "local"},
    {"id": "logs", "title": "Logs", "icon": "logs", "scope": "target", "interval": 3000},
]


@route("GET", "/api/pages", remote_ok=True)
def r_pages(req):
    pages = [dict(p) for p in BUILTIN_PAGES]
    for m in modules.loaded():
        pg = m.get("page")
        if not isinstance(pg, dict) or not pg.get("script"):
            continue
        pages.append({"id": "module:" + m["key"], "title": pg.get("label") or m.get("label") or m["key"],
                      "icon": pg.get("icon") or "grid", "scope": "local",
                      "module": m["key"], "script": pg["script"]})
    return pages


@route("GET", "/api/status", remote_ok=True)
def r_status(req):
    return status(remote_view=req.remote)


@route("GET", "/api/job", remote_ok=True)
def r_job(req):
    return JOB.snapshot()


@route("GET", "/api/processes")
def r_processes(req):
    return {"units": processes.list_units()}


@route("GET", "/api/models")
def r_models(req):
    s = settings()
    try:
        from .util import http_json
        names = sorted(m["name"] for m in http_json(s["ollama_api"] + "/api/tags").get("models", []))
    except Exception:
        names = []
    return {"models": names}


@route("GET", "/api/llama", remote_ok=True)
def r_llama(req):
    s = settings()
    name, p = llama.get_preset(s)
    try:
        cmd = llama.display_cmd(llama.argv(s, p)) if name else ""
    except RuntimeError as e:
        cmd = "# " + str(e)
    return {"status": llama.status(s), "presets": llama.presets(s), "active": name, "command": cmd,
            "defaults": llama.PRESET_DEFAULTS, "cache_types": llama.CACHE_TYPES,
            "bench": [r for r in bench.results() if r.get("engine") == "llama.cpp"][-8:], "binary": llama.binary(s),
            "addresses": system.addresses(), "ram_gb": system.total_ram_mb() // 1024}


@route("GET", "/api/library", remote_ok=True)
def r_library(req):
    return library.library()


@route("GET", "/api/logs", remote_ok=True)
def r_logs(req):
    name = req.q("name", "llama")
    lines = min(int(req.q("lines", "300")), 2000)
    if name not in paths.LOGS:
        return 404, {"error": "unknown log"}
    if req.remote and name not in paths.REMOTE_LOGS:
        return 403, {"error": "That log can only be read on the Mac itself."}
    return {"name": name, "path": paths.LOGS[name], "text": tail(paths.LOGS[name], lines)}


@route("GET", "/api/endpoints", remote_ok=True)
def r_endpoints(req):
    return {"machine": machine_name(), "endpoints": clients.local_endpoints()}


@route("GET", "/api/clients")
def r_clients(req):
    s = settings()
    have = hermes.read_config()
    return {"endpoints": clients.endpoints(), "qwen": clients.qwen_read(),
            "hermes": {"installed": hermes.installed(), "backend": s.get("hermes_backend"),
                       "endpoint": s.get("hermes_endpoint"), "endpoint_model": s.get("hermes_endpoint_model"),
                       "endpoint_ctx": s.get("hermes_endpoint_ctx"), "ollama_model": s.get("model"),
                       "config": {k: have.get(k) for k in ("model.provider", "model.base_url", "model.default",
                                                           "model.context_length")}},
            "continue": os.path.isdir(os.path.join(paths.HOME, ".continue"))}


@route("GET", "/api/devices")
def r_devices(req):
    s = settings()
    return {"machine": machine_name(), "addresses": system.addresses(), "runner": remote.runner_state(),
            "runner_enabled": bool(s.get("runner_enabled")), "runner_port": int(s.get("runner_port") or 8766),
            "key": remote.runner_key(create=bool(s.get("runner_enabled"))), "links": remote.links(),
            "login": lifecycle.login_state(),
            "remote_actions": [{"name": a.name, "label": a.label} for a in registry.ACTIONS.values() if a.scope == "engine"],
            "local_actions": [{"name": a.name, "label": a.label} for a in registry.ACTIONS.values() if a.scope != "engine"]}


# ---------------------------------------------------------------- actions

@route("POST", "/api/action", remote_ok=True)
def r_action(req):
    name = req.body.get("name")
    if name not in registry.ACTIONS:
        return 400, {"error": "unknown action"}
    a = registry.ACTIONS[name]
    if not registry.allowed(name, req.remote):
        return 403, {"error": "%s can only be done on that Mac itself." % a.label}
    if a.arg:
        return 400, {"error": "%s needs an argument" % name}
    label = "%s%s" % (a.label, " (from %s)" % req.client if req.remote else "")
    return _start_job(name, a.fn, label)


@route("POST", "/api/do", remote_ok=True)
def r_do(req):
    name, arg = req.body.get("name"), str(req.body.get("arg") or "").strip()
    a = registry.ACTIONS.get(name)
    if not a or not a.arg:
        return 400, {"error": "unknown action"}
    if not registry.allowed(name, req.remote):
        return 403, {"error": "%s can only be done on that Mac itself." % a.label}
    if not a.check_arg(arg):
        return 400, {"error": "That doesn't look like a valid %s name." % a.arg}
    if a.arg == "preset" and arg not in (settings().get("llama_presets") or {}):
        return 400, {"error": "No preset called %s" % arg}
    label = "%s %s%s" % (a.label, arg, " (from %s)" % req.client if req.remote else "")
    return _start_job(name, lambda log: a.fn(log, arg), label)


@route("POST", "/api/kill")
def r_kill(req):
    try:
        uid, force = int(req.body.get("id")), bool(req.body.get("force"))
    except (TypeError, ValueError):
        return 400, {"error": "bad id"}
    if uid not in {u["id"] for u in processes.list_units()}:
        return 404, {"error": "not a related process (it may have exited)"}
    return _start_job("kill", lambda log: processes.stop_unit(log, uid, force),
                      "%s %d" % ("Force kill" if force else "Stop", uid))


@route("POST", "/api/settings")
def r_settings(req):
    cur = settings()
    new = dict(cur)
    new.update(req.body.get("settings") or {})
    # presets have their own endpoints; never let a stale form overwrite them
    new["llama_presets"], new["llama_preset"] = cur.get("llama_presets"), cur.get("llama_preset")
    s = save_settings(new)
    remote.sync_runner(RunnerHandler, s)
    return {"settings": s}


# ---------------------------------------------------------------- llama.cpp presets

@route("POST", "/api/llama/preview", remote_ok=True)
def r_preview(req):
    s = settings()
    try:
        return {"command": llama.display_cmd(llama.argv(s, llama.clean_preset(req.body.get("preset") or {})))}
    except RuntimeError as e:
        return {"command": "# " + str(e), "error": str(e)}


@route("POST", "/api/llama/preset", remote_ok=True)
def r_preset_save(req):
    s = llama.save_preset(str(req.body.get("name") or "").strip(), req.body.get("preset") or {},
                          old_name=req.body.get("old_name"), make_active=bool(req.body.get("make_active")),
                          remote=req.remote)
    return {"active": s.get("llama_preset")}


@route("POST", "/api/llama/preset/delete", remote_ok=True)
def r_preset_delete(req):
    return {"active": llama.delete_preset(str(req.body.get("name") or "")).get("llama_preset")}


@route("POST", "/api/llama/preset/from", remote_ok=True)
def r_preset_from(req):
    return library.preset_from(req.body.get("kind"), req.body.get("ref"))


# ---------------------------------------------------------------- benchmarks

@route("GET", "/api/fans", remote_ok=True)
def r_fans(req):
    return fans.status()


@route("GET", "/api/bench", remote_ok=True)
def r_bench(req):
    s = settings()
    ll = llama.status(s)
    lib = ollama.library(s) if ollama.version(s) else {"models": []}
    presets = []
    for name, p in sorted((s.get("llama_presets") or {}).items()):
        p = llama.clean_preset(p)
        presets.append({"name": name, "file": os.path.basename(p["model"]), "ctx": p["ctx"],
                        "kv": "%s/%s" % (p["cache_k"], p["cache_v"]), "mtp": p["mtp_n"] if p["mtp"] else None,
                        "running": ll.get("running_preset") == name})
    return {"machine": machine_name(), "results": bench.results(), "progress": dict(bench.PROGRESS),
            "suites": bench.SUITES, "llama": {"running": ll["running"], "ready": ll.get("health") == "ready",
                                              "preset": ll.get("running_preset"), "installed": ll["installed"]},
            "presets": presets, "ollama_up": bool(ollama.version(s)),
            "ollama": [{"name": m["name"], "size_gb": m.get("size_gb"), "format": m.get("format"),
                        "loaded": bool(m.get("loaded"))} for m in lib["models"]]}


@route("POST", "/api/bench/run", remote_ok=True)
def r_bench_run(req):
    plan = bench.validate(req.body)
    n = len(plan["targets"])
    label = "Benchmark %s (%s)%s" % (plan["targets"][0].get("preset") or plan["targets"][0].get("model") or "llama.cpp"
                                    if n == 1 else "%d models" % n, plan["suite"],
                                    " from %s" % req.client if req.remote else "")
    return _start_job("bench", lambda log: bench.run(log, plan), label)


@route("POST", "/api/bench/cancel", remote_ok=True)
def r_bench_cancel(req):
    bench.cancel()
    return {"ok": True}


@route("POST", "/api/bench/delete", remote_ok=True)
def r_bench_delete(req):
    bench.delete([str(i) for i in (req.body.get("ids") or [])][:500])
    return {"ok": True}


@route("POST", "/api/bench/clear", remote_ok=True)
def r_bench_clear(req):
    bench.clear()
    return {"ok": True}


# ---------------------------------------------------------------- clients (this Mac's apps)

@route("POST", "/api/clients/test")
def r_clients_test(req):
    return clients.test(str(req.body.get("url") or ""), str(req.body.get("key") or ""))


@route("POST", "/api/clients/qwen")
def r_clients_qwen(req):
    b = req.body
    if not b.get("url") or not b.get("model"):
        return 400, {"error": "Pick an endpoint and a model first."}
    return clients.qwen_add(b["url"], b["model"], b.get("ctx"), b.get("key", ""), b.get("label"), bool(b.get("default")))


@route("POST", "/api/clients/qwen/remove")
def r_clients_qwen_remove(req):
    return clients.qwen_remove(str(req.body.get("url") or ""), str(req.body.get("model") or ""))


@route("POST", "/api/clients/hermes")
def r_clients_hermes(req):
    b = req.body
    if b.get("mode") == "endpoint":
        if not b.get("url") or not b.get("model"):
            return 400, {"error": "Pick an endpoint and a model first."}
        clients.hermes_use_endpoint(b["url"], b["model"], b.get("ctx"))
    else:
        clients.hermes_use_ollama()
    return _start_job("apply", lifecycle.apply_all, "Point Hermes at %s" % (b.get("url") or "Ollama"))


# ---------------------------------------------------------------- devices (linking)

@route("POST", "/api/devices/key/new")
def r_new_key(req):
    return {"key": remote.new_runner_key()}


@route("POST", "/api/devices/link")
def r_link(req):
    return remote.add_link(req.body.get("url"), str(req.body.get("key") or "").strip(), req.body.get("name") or None)


@route("POST", "/api/devices/unlink")
def r_unlink(req):
    remote.remove_link(str(req.body.get("id") or ""))
    return {"links": remote.links()}


@route("POST", "/api/devices/test")
def r_link_test(req):
    l = remote.get_link(str(req.body.get("id") or ""))
    if not l:
        return 404, {"error": "no such link"}
    return remote.hello(l["url"], l["key"])


# ---------------------------------------------------------------- HTTP plumbing

class _Base(BaseHTTPRequestHandler):
    server_version = "Brumesse/" + VERSION
    remote_call = False

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        """Read the request body exactly once. A negative or non-numeric Content-Length is a 400,
        not a read-until-EOF that would block the handler."""
        try:
            n = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("bad content-length")
        if n < 0:
            raise ValueError("bad content-length")
        if n > 2_000_000:
            raise ValueError("request too large")
        return self.rfile.read(n) if n else b""

    def body_json(self, raw):
        return json.loads(raw or b"{}")

    def dispatch(self, method, client=None, raw=None):
        url = urllib.parse.urlparse(self.path)
        entry = ROUTES.get((method, url.path))
        if not entry:
            return self.send(404, {"error": "not found"})
        fn, remote_ok = entry
        if self.remote_call and not remote_ok:
            return self.send(403, {"error": "That can only be done on the Mac itself."})
        try:
            body = self.body_json(self.read_body() if raw is None else raw) if method == "POST" else {}
        except ValueError:
            return self.send(400, {"error": "bad json"})
        req = Request(method, url.path, urllib.parse.parse_qs(url.query), body, self.remote_call, client)
        try:
            res = fn(req)
        except RuntimeError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return self.send(500, {"error": "%s: %s" % (type(e).__name__, e)})
        code, payload = res if isinstance(res, tuple) else (200, res)
        self.send(code, payload)


class LocalHandler(_Base):
    def _host_ok(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:  # blocks DNS rebinding
            self.send(403, {"error": "bad host"})
            return False
        return True

    def _token_ok(self):
        if self.headers.get("X-Token") != TOKEN:  # blocks other local pages
            self.send(403, {"error": "bad token"})
            return False
        return True

    def serve_ui(self, path):
        rel = "index.html" if path in ("/", "/index.html") else path[len("/ui/"):]
        full = os.path.realpath(os.path.join(paths.UI_DIR, rel))
        if not full.startswith(os.path.realpath(paths.UI_DIR) + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "not found"})
        with open(full, "rb") as f:
            data = f.read()
        if rel == "index.html":
            data = data.replace(b"__TOKEN__", TOKEN.encode())
        ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}.get(
            os.path.splitext(full)[1]) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        self.send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    def serve_module_ui(self, path):
        m = re.match(r"^/modules/([a-z0-9._-]+)/ui/(.+)$", path)
        if not m:
            return self.send(404, {"error": "not found"})
        root = os.path.realpath(os.path.join(modules.MODULES_DIR, m.group(1), "ui"))
        full = os.path.realpath(os.path.join(root, m.group(2)))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "not found"})
        with open(full, "rb") as f:
            data = f.read()
        ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}.get(
            os.path.splitext(full)[1]) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        self.send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    def do_GET(self):
        if not self._host_ok():
            return
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html") or path.startswith("/ui/"):
            return self.serve_ui(path)
        if path.startswith("/modules/"):
            return self.serve_module_ui(path)
        if not self._token_ok():
            return
        if path.startswith("/api/link/"):
            return self.forward("GET")
        self.dispatch("GET")

    def do_POST(self):
        if not (self._host_ok() and self._token_ok()):
            return
        if urllib.parse.urlparse(self.path).path.startswith("/api/link/"):
            return self.forward("POST")
        self.dispatch("POST")

    def forward(self, method):
        m = re.match(r"^/api/link/([a-z0-9._-]+)(/api/.*)$", self.path)
        if not m:
            return self.send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else None
        code, data, ctype = remote.proxy(m.group(1), method, m.group(2), body)
        self.send(code, data, ctype)


class RunnerHandler(_Base):
    remote_call = True

    def _handle(self, method):
        try:
            raw = self.read_body()
        except ValueError:
            return self.send(400, {"error": "bad json"})
        ok, reason = remote.verify(remote.runner_key(create=False), method, self.path, raw, self.headers)
        if not ok:
            time.sleep(0.4)  # slow down guessing
            self.send(401, {"error": reason, "auth": "hmac-v1"})
            return
        client = (self.headers.get("X-HM-Client") or "")[:60]
        remote.note_client(client, self.client_address[0])
        self.dispatch(method, client or self.client_address[0], raw)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def serve(port, open_browser=False, background=True):
    ALLOWED_HOSTS.update({"127.0.0.1:%d" % port, "localhost:%d" % port})
    srv = ThreadingHTTPServer(("127.0.0.1", port), LocalHandler)
    url = "http://127.0.0.1:%d/" % port
    print("Brumesse %s on %s" % (VERSION, url), flush=True)
    remote.sync_runner(RunnerHandler, settings())
    if remote.runner_state()["listening"]:
        print("Runner listening on 0.0.0.0:%d for linked Macs" % remote.runner_state()["port"], flush=True)
    if background:
        lifecycle.start_background()
    if open_browser:
        import subprocess
        subprocess.Popen(["open", url])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
