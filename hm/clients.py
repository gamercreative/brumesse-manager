"""Connecting apps to the models: which endpoints exist, testing them, and writing client settings.

Every engine speaks the OpenAI API at <base URL>/v1, so any client needs three things: the base
URL, the model name and (if the server has one) the API key. This module lists those for this
machine's engines and for linked machines, tests them from this machine, writes Qwen Code's settings file,
and points Hermes at an endpoint. Continue and other apps get ready-to-paste snippets in the window.
"""
import glob
import json
import os
import re
import time
import urllib.parse

from . import llama, ollama, paths, remote
from .config import machine_name, settings, update_settings
from .util import get_json, http_error_text, write_json
from .registry import page

page("clients", "Clients", "plug", 60, scope="local", custom=True)


def local_endpoints(s=None):
    """This machine's running engines, as another machine would need them."""
    s = s or settings()
    out = []
    ll = llama.status(s)
    if ll["running"]:
        out.append({"engine": "llama.cpp", "port": ll["port"], "network": ll["host"] in ("0.0.0.0", "::"),
                    "models": [ll.get("alias") or "local"], "ctx": ll.get("n_ctx"),
                    "key": llama.server_key() or "", "ready": ll.get("health") == "ready",
                    "preset": ll.get("running_preset") or ll.get("preset")})
    if ollama.version(s):
        lib = ollama.library(s)
        srv = ollama.server_env() or {}
        out.append({"engine": "Ollama", "port": ollama.api_port(s),
                    "network": "0.0.0.0" in srv.get("OLLAMA_HOST", ""),
                    "models": [m["name"] for m in lib["models"]], "ctx": ollama.ctx(s),
                    "key": "", "ready": True, "loaded": [m["name"] for m in lib["models"] if m["loaded"]]})
    return out


def endpoints():
    """Endpoints this machine's apps can use: its own (via 127.0.0.1) and each linked machine's."""
    me = machine_name()
    out = []
    for e in local_endpoints():
        out.append(dict(e, id="local-%s" % e["engine"].lower().replace(".", ""), machine=me, where="This machine",
                        url="http://127.0.0.1:%d/v1" % e["port"], reachable=True))
    for l in remote.links():
        code, body, _ = remote.proxy(l["id"], "GET", "/api/endpoints", timeout=8)
        if code != 200:
            out.append({"id": "link-%s" % l["id"], "machine": l["name"], "where": l["name"], "engine": "",
                        "error": (json.loads(body or b"{}").get("error") or "unreachable"), "reachable": False})
            continue
        host = urllib.parse.urlparse(l["url"]).hostname
        for e in json.loads(body).get("endpoints", []):
            out.append(dict(e, id="link-%s-%s" % (l["id"], e["engine"].lower().replace(".", "")),
                            machine=l["name"], where=l["name"], link=l["id"],
                            url="http://%s:%d/v1" % (host, e["port"]), reachable=e["network"]))
    return out


def test(url, key=""):
    """Can this machine reach `url`, and which models does it offer?"""
    t0 = time.time()
    try:
        data = get_json(url.rstrip("/") + "/models", key or None, timeout=6) or {}
    except Exception as e:
        return {"ok": False, "error": http_error_text(e)}
    ids = [m.get("id") for m in data.get("data", []) if m.get("id")]
    return {"ok": True, "ms": int((time.time() - t0) * 1000), "models": ids}


# ---------------------------------------------------------------- Qwen Code (~/.qwen/settings.json)

def _qwen_load():
    if not os.path.exists(paths.QWEN_SETTINGS):
        return {}
    with open(paths.QWEN_SETTINGS) as f:
        text = f.read()
    try:
        return json.loads(text or "{}")
    except ValueError:
        raise RuntimeError("~/.qwen/settings.json isn't plain JSON (comments?), so the manager won't edit it. "
                           "Copy the snippet instead.")


def _qwen_save(data):
    if os.path.exists(paths.QWEN_SETTINGS):
        backup = "%s.bak-hm-%s" % (paths.QWEN_SETTINGS, time.strftime("%Y%m%d-%H%M%S"))
        with open(paths.QWEN_SETTINGS) as src, \
                open(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as dst:
            dst.write(src.read())
        backups = sorted(glob.glob(paths.QWEN_SETTINGS + ".bak-hm-*"))
        for old in backups[:-5]:
            os.remove(old)
        for kept in backups[-5:]:
            os.chmod(kept, 0o600)  # they hold API keys, and up to 2.7 everyone on the machine could read them
    write_json(paths.QWEN_SETTINGS, data, private=True)


def qwen_read():
    if not os.path.exists(paths.QWEN_SETTINGS):
        return {"exists": False, "providers": [], "default": None, "path": paths.QWEN_SETTINGS}
    try:
        data = _qwen_load()
    except RuntimeError as e:
        return {"exists": True, "error": str(e), "providers": [], "path": paths.QWEN_SETTINGS}
    provs = ((data.get("modelProviders") or {}).get("openai")) or []
    d = data.get("model") or {}
    return {"exists": True, "path": paths.QWEN_SETTINGS,
            "providers": [{"id": p.get("id"), "name": p.get("name"), "baseUrl": p.get("baseUrl"),
                           "ctx": (p.get("generationConfig") or {}).get("contextWindowSize"),
                           "managed": str(p.get("envKey", "")).startswith("HM_KEY_"),
                           "default": p.get("id") == d.get("name") and (p.get("baseUrl") or "").rstrip("/") ==
                           (d.get("baseUrl") or "").rstrip("/")} for p in provs],
            "default": {"name": d.get("name"), "baseUrl": d.get("baseUrl")} if d else None}


def _env_key(url, model):
    return ("HM_KEY_" + re.sub(r"[^A-Z0-9]+", "_", ("%s_%s" % (urllib.parse.urlparse(url).netloc, model)).upper()))[:64]


def qwen_add(url, model, ctx, key="", label=None, make_default=False):
    data = _qwen_load()
    url = url.rstrip("/")
    env_key = _env_key(url, model)
    data.setdefault("env", {})[env_key] = key or "none"
    provs = data.setdefault("modelProviders", {}).setdefault("openai", [])
    provs[:] = [p for p in provs if not (p.get("id") == model and (p.get("baseUrl") or "").rstrip("/") == url)]
    provs.append({"id": model, "name": label or model, "baseUrl": url, "envKey": env_key,
                  "generationConfig": {"contextWindowSize": int(ctx or 32768)}, "wireApi": "chat-completions"})
    if make_default or not data.get("model"):
        data["model"] = {"name": model, "baseUrl": url}
        data.setdefault("security", {}).setdefault("auth", {})["selectedType"] = "openai"
    _qwen_save(data)
    return qwen_read()


def qwen_remove(url, model):
    data = _qwen_load()
    url = url.rstrip("/")
    provs = ((data.get("modelProviders") or {}).get("openai")) or []
    gone = [p for p in provs if p.get("id") == model and (p.get("baseUrl") or "").rstrip("/") == url]
    provs[:] = [p for p in provs if p not in gone]
    for p in gone:
        if str(p.get("envKey", "")).startswith("HM_KEY_"):
            (data.get("env") or {}).pop(p["envKey"], None)
    d = data.get("model") or {}
    if d.get("name") == model and (d.get("baseUrl") or "").rstrip("/") == url:
        if provs:
            data["model"] = {"name": provs[0].get("id"), "baseUrl": provs[0].get("baseUrl")}
        else:
            data.pop("model", None)
    _qwen_save(data)
    return qwen_read()


# ---------------------------------------------------------------- Hermes on this machine

def hermes_use_endpoint(url, model, ctx):
    update_settings(hermes_backend="endpoint", hermes_endpoint=url.rstrip("/"), hermes_endpoint_model=model,
                    hermes_endpoint_ctx=int(ctx or 32768))


def hermes_use_ollama():
    update_settings(hermes_backend="ollama")
