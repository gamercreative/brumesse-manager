"""Benchmarks: the same tests on every model, so llama.cpp presets and Ollama models compare fairly.

For each model in a plan:
  load      llama.cpp: start the preset and time until it answers; Ollama: load at the context
            you run (skipped when it is already loaded)
  prompt    prompt processing speed at 512 tokens (quick) or 512, 4k and 16k tokens (full), with
            a unique first line so no cached prompt is reused; real source code as the content,
            like a coding agent sends
  generate  generation speed over 256 (quick) or 512 tokens; llama.cpp also reports MTP draft
            acceptance
  agent     (full) does a tool call come back well-formed, and does it follow a JSON-only
            instruction: what Hermes and Qwen Code need
  memory    what the model holds once loaded, and swap in use afterwards

Whatever was running before (a llama.cpp preset, Ollama models) is put back afterwards, also
when the run fails or is stopped.
"""
import glob
import json
import os
import re
import threading
import time
import uuid

from . import engines, llama, ollama, paths, system
from .config import machine_name, settings
from .registry import action, page
from .util import http_json, read_json, write_json

page("bench", "Benchmark", "gauge", 40, custom=True)

SUITES = {
    "quick": {"sizes": [512], "gen": 256, "agent": False},
    "full": {"sizes": [512, 4096, 16384], "gen": 512, "agent": True},
}
KEEP = 300                      # results kept per machine
REQUEST_TIMEOUT = 900           # a 16k prompt on a big model can take minutes
CHARS_PER_TOKEN = 3.4           # Python source, roughly; the real count comes back from the server

_CANCEL = threading.Event()
PROGRESS = {"running": False}


class Stopped(Exception):
    pass


def _check():
    if _CANCEL.is_set():
        raise Stopped()


def _step(**kw):
    PROGRESS.update(kw)


# ---------------------------------------------------------------- results file

def _convert_old(r):
    """Results from the old llama.cpp-only benchmark (before 2.2)."""
    return {"v": 2, "id": "old-%s-%s" % (r.get("time", ""), r.get("preset", "")), "time": r.get("time"),
            "machine": machine_name(), "engine": "llama.cpp", "label": r.get("preset"), "model": r.get("model"),
            "suite": "old", "settings": {"ctx": r.get("ctx"), "kv": r.get("cache"), "mtp": r.get("mtp")},
            "prefill": [{"size": None, "tokens": None, "tps": r["prompt_tps"], "seconds": None}]
            if r.get("prompt_tps") else [],
            "gen_tps": r.get("gen_tps"), "accept": r.get("accept")}


def results():
    out = []
    for r in read_json(paths.BENCH_PATH, []):
        if isinstance(r, dict):
            out.append(r if r.get("v") == 2 else _convert_old(r))
    return out


def _save(rows):
    write_json(paths.BENCH_PATH, rows[-KEEP:])


def delete(ids):
    ids = set(ids)
    _save([r for r in results() if r.get("id") not in ids])


def clear():
    _save([])


# ---------------------------------------------------------------- prompts

_FILLER = []


def _filler():
    if not _FILLER:
        text = ""
        for p in sorted(glob.glob(os.path.join(paths.PROJECT_DIR, "hm", "*.py"))):
            with open(p, encoding="utf-8", errors="replace") as f:
                text += "# file: %s\n%s\n" % (os.path.basename(p), f.read())
        _FILLER.append(text or "def f(x):\n    return x * 2\n")
    return _FILLER[0]


def _code_prompt(tokens):
    want = int(tokens * CHARS_PER_TOKEN)
    text = _filler()
    while len(text) < want:
        text += text
    # a fresh first line every time, so neither engine can reuse a cached prompt
    return ("Run %s.\nHere is part of a Python project:\n\n%s\n\nIn one short sentence, what does this "
            "project do?" % (uuid.uuid4().hex[:12], text[:want]))


GEN_PROMPT = ("Run %s. Write a long, detailed story about a lighthouse keeper on the Lebanese coast who "
              "repairs old radios. Keep going until you are told to stop.")
TOOL = {"type": "function", "function": {
    "name": "get_weather", "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {
        "city": {"type": "string", "description": "City name"},
        "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]}}, "required": ["city"]}}}
TOOL_PROMPT = "What's the weather in Beirut right now, in celsius?"
JSON_PROMPT = ('Return only a JSON object with the keys "name" (string), "age" (number) and "city" (string) '
               'for this sentence, and nothing else: "Rami is 24 and lives in Byblos."')


def _strip_thinking(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    return re.sub(r"^.*?</think>", "", text, flags=re.S).strip()


def _json_ok(text):
    m = re.search(r"\{.*\}", _strip_thinking(text), re.S)
    if not m:
        return False, "no JSON object in the reply"
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return False, "reply wasn't valid JSON"
    ok = (str(d.get("name", "")).strip().lower() == "rami" and str(d.get("city", "")).strip().lower() == "byblos"
          and str(d.get("age", "")).strip() in ("24", "24.0"))
    return ok, "" if ok else "wrong values: %s" % json.dumps(d)[:80]


# ---------------------------------------------------------------- engines

class LlamaClient(object):
    engine = "llama.cpp"

    def __init__(self, st):
        self.url = st["local_url"] + "/chat/completions"
        self.model = st.get("alias") or "local"
        key = llama.server_key()
        self.headers = {"Authorization": "Bearer " + key} if key else {}

    def chat(self, messages, max_tokens, tools=None, ignore_eos=False):
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens, "stream": False,
                "cache_prompt": False}
        if ignore_eos:
            body["ignore_eos"] = True
        if tools:
            body["tools"] = tools
        t0 = time.time()
        r = http_json(self.url, body, timeout=REQUEST_TIMEOUT, headers=self.headers)
        wall = time.time() - t0
        t = r.get("timings") or {}
        msg = ((r.get("choices") or [{}])[0]).get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            f = c.get("function") or {}
            calls.append({"name": f.get("name"), "arguments": f.get("arguments")})
        n_gen = t.get("predicted_n") or (r.get("usage") or {}).get("completion_tokens") or 0
        return {"wall": wall, "prompt_n": t.get("prompt_n") or (r.get("usage") or {}).get("prompt_tokens"),
                "prompt_s": (t["prompt_ms"] / 1000.0) if t.get("prompt_ms") else None,
                "gen_n": n_gen, "gen_s": (t["predicted_ms"] / 1000.0) if t.get("predicted_ms") else None,
                "draft_n": t.get("draft_n"), "draft_ok": t.get("draft_n_accepted"),
                "content": msg.get("content") or "", "tool_calls": calls}


class OllamaClient(object):
    engine = "Ollama"

    def __init__(self, s, model):
        self.s, self.model = s, model
        self.num_ctx = ollama.ctx(s, model)

    def chat(self, messages, max_tokens, tools=None, ignore_eos=False):
        body = {"model": self.model, "messages": messages, "stream": False,
                "options": {"num_ctx": self.num_ctx, "num_predict": max_tokens},
                "keep_alive": ollama.keep_alive_for_api(self.s["keep_alive"])}
        if tools:
            body["tools"] = tools
        t0 = time.time()
        r = http_json(self.s["ollama_api"] + "/api/chat", body, timeout=REQUEST_TIMEOUT)
        wall = time.time() - t0
        msg = r.get("message") or {}
        calls = [{"name": (c.get("function") or {}).get("name"), "arguments": (c.get("function") or {}).get("arguments")}
                 for c in msg.get("tool_calls") or []]
        ns = 1e9
        return {"wall": wall, "prompt_n": r.get("prompt_eval_count"),
                "prompt_s": r["prompt_eval_duration"] / ns if r.get("prompt_eval_duration") else None,
                "gen_n": r.get("eval_count") or 0, "gen_s": r["eval_duration"] / ns if r.get("eval_duration") else None,
                "draft_n": None, "draft_ok": None, "content": msg.get("content") or "", "tool_calls": calls}


# ---------------------------------------------------------------- one model

def _measure(log, client, suite, ctx, rec):
    spec = SUITES[suite]
    _step(step="warming up")
    client.chat([{"role": "user", "content": "Hi"}], 4)
    rec["prefill"] = []
    for size in spec["sizes"]:
        _check()
        if size + 700 > (ctx or 0):
            log("  prompt %s: skipped, the context is %s" % (_k(size), ctx))
            continue
        _step(step="prompt %s" % _k(size))
        r = client.chat([{"role": "user", "content": _code_prompt(size)}], 16)
        tps = r["prompt_n"] / r["prompt_s"] if r["prompt_n"] and r["prompt_s"] else None
        rec["prefill"].append({"size": size, "tokens": r["prompt_n"], "tps": _r(tps),
                               "seconds": _r(r["prompt_s"] or r["wall"], 2)})
        log("  prompt %s: %s tok/s, first token after %ss" % (_k(size), _r(tps), _r(r["prompt_s"] or r["wall"], 2)))
    _check()
    _step(step="generating %d tokens" % spec["gen"])
    r = client.chat([{"role": "user", "content": GEN_PROMPT % uuid.uuid4().hex[:12]}], spec["gen"], ignore_eos=True)
    rec["gen_tps"] = _r(r["gen_n"] / r["gen_s"] if r["gen_n"] and r["gen_s"] else (r["gen_n"] / r["wall"] if r["wall"] else None))
    rec["gen_tokens"] = r["gen_n"]
    rec["accept"] = round(r["draft_ok"] / r["draft_n"], 2) if r.get("draft_n") else None
    if rec["accept"] is None and client.engine == "llama.cpp":
        rec["accept"] = llama.log_stats().get("accept")
    log("  generation: %s tok/s over %s tokens%s" % (rec["gen_tps"], r["gen_n"],
        ", MTP drafts accepted %d%%" % (rec["accept"] * 100) if rec["accept"] is not None else ""))
    if spec["agent"]:
        _check()
        _step(step="tool call")
        r = client.chat([{"role": "user", "content": TOOL_PROMPT}], 2048, tools=[TOOL])
        call = (r["tool_calls"] or [None])[0]
        ok = bool(call) and call["name"] == "get_weather" and "beirut" in json.dumps(call["arguments"]).lower()
        note = "" if ok else ("no tool call" if not call else "called %s(%s)" % (call["name"], str(call["arguments"])[:60]))
        rec["tools"] = {"ok": ok, "seconds": _r(r["wall"], 1), "note": note}
        log("  tool call: %s (%ss)%s" % ("ok" if ok else "failed", rec["tools"]["seconds"], "; " + note if note else ""))
        _check()
        _step(step="JSON reply")
        r = client.chat([{"role": "user", "content": JSON_PROMPT}], 2048)
        ok, note = _json_ok(r["content"])
        rec["json"] = {"ok": ok, "seconds": _r(r["wall"], 1), "note": note}
        log("  JSON reply: %s (%ss)%s" % ("ok" if ok else "failed", rec["json"]["seconds"], "; " + note if note else ""))


def _llama_target(log, s, t, suite, rec):
    if t["kind"] == "current":
        st = llama.status(s)
        if not st["running"] or st["health"] != "ready":
            raise RuntimeError("llama.cpp isn't running (or isn't ready yet).")
        rec["label"] = st.get("running_preset") or st.get("alias") or "llama-server"
        rec["load_s"] = None
    else:
        st = llama.status(s)
        if st["running"] and st.get("running_preset") == t["preset"] and not st.get("differs") and st["health"] == "ready":
            log("  %s is already running; not restarting it." % t["preset"])
            rec["load_s"] = None
        else:
            _step(step="starting llama.cpp")
            t0 = time.time()
            llama.start(log, restart=True, name=t["preset"])
            rec["load_s"] = _r(time.time() - t0, 1)
        st = llama.status(settings())
        if not st["running"] or st["health"] != "ready":
            raise RuntimeError("llama.cpp didn't come up with preset %s." % t["preset"])
        rec["label"] = t["preset"]
    rec.update(engine="llama.cpp", model=st.get("alias") or st.get("model_file"), file=st.get("model_file"),
               settings={"ctx": st.get("n_ctx"), "kv": st.get("cache"),
                         "mtp": int(st["mtp"]) if str(st.get("mtp") or "").isdigit() else None})
    _measure(log, LlamaClient(st), suite, st.get("n_ctx"), rec)
    st = llama.status(settings())
    rec["mem_gb"] = _r((st.get("mem_mb") or 0) / 1024.0, 1) or None


def _ollama_target(log, s, t, suite, rec):
    name = t["model"]
    want = ollama.ctx(s, name)
    have = next((m for m in ollama.loaded(s) if m["name"] == name), None)
    if have and have.get("context") == want:
        log("  %s is already loaded." % name)
        rec["load_s"] = None
    else:
        _step(step="loading in Ollama")
        if have:
            ollama.unload_models(log, name)
        engines.make_room_for_ollama(log, s)
        t0 = time.time()
        ollama.load_model(log, name)
        rec["load_s"] = _r(time.time() - t0, 1)
    rec.update(engine="Ollama", label=name, model=name, settings={"ctx": want, "kv": s.get("kv_cache_type"), "mtp": None})
    _measure(log, OllamaClient(s, name), suite, want, rec)
    m = next((m for m in ollama.loaded(settings()) if m["name"] == name), None)
    rec["mem_gb"] = _r(m["size_mb"] / 1024.0, 1) if m else None


# ---------------------------------------------------------------- a whole run

def _before(s):
    st = llama.status(s)
    return {"llama": st.get("running_preset") or (st.get("preset") if st["running"] else None),
            "llama_running": st["running"], "ollama": [m["name"] for m in ollama.loaded(s)] if ollama.version(s) else []}


def _restore(log, before):
    s = settings()
    log("Putting back what was running before...")
    now_llama = llama.status(s)
    now_ollama = [m["name"] for m in ollama.loaded(s)] if ollama.version(s) else []
    for name in now_ollama:
        if name not in before["ollama"]:
            ollama.unload_models(log, name)
    if before["llama_running"] and before["llama"]:
        if now_llama.get("running_preset") != before["llama"] or not now_llama["running"]:
            llama.start(log, restart=True, name=before["llama"])
    elif now_llama["running"] and not before["llama_running"]:
        llama.stop(log)
    for name in before["ollama"]:
        if name not in now_ollama and not (s.get("exclusive_engines") and before["llama_running"]):
            ollama.load_model(log, name)


def validate(plan):
    s = settings()
    suite = plan.get("suite") or "quick"
    if suite not in SUITES:
        raise RuntimeError("unknown suite")
    targets = []
    presets = s.get("llama_presets") or {}
    names = None
    for t in plan.get("targets") or []:
        kind = t.get("kind")
        if kind == "current":
            targets.append({"kind": "current"})
        elif kind == "llama" and t.get("preset") in presets:
            targets.append({"kind": "llama", "preset": t["preset"]})
        elif kind == "ollama":
            if names is None:
                names = {m["name"] for m in ollama.library(s)["models"]}
            if t.get("model") not in names:
                raise RuntimeError("Ollama has no model called %s" % t.get("model"))
            targets.append({"kind": "ollama", "model": t["model"]})
        else:
            raise RuntimeError("Unknown benchmark target: %s" % json.dumps(t)[:80])
    if not targets:
        raise RuntimeError("Pick at least one model to benchmark.")
    if len(targets) > 20:
        raise RuntimeError("At most 20 models per run.")
    return {"suite": suite, "targets": targets}


def run(log, plan):
    plan = validate(plan)
    s = settings()
    _CANCEL.clear()
    before = _before(s)
    total = len(plan["targets"])
    _step(running=True, index=0, total=total, label="", step="", started=time.time())
    touched = any(t["kind"] != "current" for t in plan["targets"])
    done = 0
    try:
        for i, t in enumerate(plan["targets"]):
            _check()
            name = t.get("preset") or t.get("model") or "the running llama.cpp server"
            _step(index=i + 1, label=name, step="")
            log("▶ %d of %d: %s (%s)" % (i + 1, total, name, "Ollama" if t["kind"] == "ollama" else "llama.cpp"))
            rec = {"v": 2, "id": "%d-%s" % (time.time() * 1000, uuid.uuid4().hex[:6]),
                   "time": time.strftime("%Y-%m-%d %H:%M"), "machine": machine_name(),
                   "chip": system.mac_info().get("chip"), "suite": plan["suite"]}
            try:
                if t["kind"] == "ollama":
                    _ollama_target(log, s, t, plan["suite"], rec)
                else:
                    _llama_target(log, s, t, plan["suite"], rec)
            except Stopped:
                raise
            except Exception as e:  # one broken model doesn't stop the rest
                rec.setdefault("label", name)
                rec.setdefault("engine", "Ollama" if t["kind"] == "ollama" else "llama.cpp")
                rec["error"] = str(e)[:300]
                log("  failed: %s" % e)
            rec["swap_gb"] = _r((system.memory_info().get("swap_used_mb") or 0) / 1024.0, 1)
            _save(results() + [rec])
            done += 1
    except Stopped:
        log("Stopped after %d of %d." % (done, total))
    finally:
        try:
            if touched:
                _restore(log, before)
        finally:
            _step(running=False, step="", label="")


def cancel():
    _CANCEL.set()


@action("bench:llama", scope="engine", label="Benchmark llama.cpp")
def bench_llama(log):
    """Quick benchmark of the llama.cpp server that is running now (the llama.cpp page's button)."""
    run(log, {"suite": "quick", "targets": [{"kind": "current"}]})


def _r(v, digits=1):
    return round(v, digits) if isinstance(v, (int, float)) else None


def _k(n):
    return "%dk" % (n // 1024) if n >= 1024 else str(n)
