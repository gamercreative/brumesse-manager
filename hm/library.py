"""Model files: GGUF files in your models folder, Ollama's models, and tuned llama.cpp presets.

A preset made here is tuned from the file itself: the trained context and the attention layout
decide how much context fits next to the weights on this machine, Qwen4-style engram tables stay on
the SSD, an MTP head turns on speculative decoding, a vision projector is attached, and Ollama's
own sampling values (its params file) carry over. Anything the file doesn't call for is left at
llama-server's default.
"""
import os
import re

from . import gguf, llama
from . import ollama as ollama_mod
from .config import settings
from .platform import P
from .registry import page

page("models", "Models", "cube", 30, custom=True)

RE_SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")
RE_QUANT = re.compile(r"(UD-)?(IQ\d_[A-Z0-9_]+|Q\d_[A-Z0-9_]+|Q\d_\d|MXFP4|NVFP4|BF16|F16|F32)", re.I)
CONTEXT_STEPS = [262144, 131072, 98304, 65536, 49152, 32768, 16384, 8192]


def gguf_files(s=None):
    """GGUF files under models_dir; split files (-00001-of-0000N) count as one model."""
    s = s or settings()
    root = os.path.expanduser(s.get("models_dir") or "~/models")
    found = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fn in sorted(files):
            if not fn.lower().endswith(".gguf"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            m = RE_SHARD.match(fn)
            key = os.path.join(dirpath, m.group(1)) if m else full
            e = found.setdefault(key, {"name": m.group(1) if m else fn[:-5], "path": None,
                                       "folder": os.path.relpath(dirpath, root), "size_gb": 0.0,
                                       "parts": int(m.group(3)) if m else 1, "found": 0})
            e["found"] += 1
            e["size_gb"] += size / 2**30
            if not m or m.group(2) == "00001":
                e["path"] = full
    ps = s.get("llama_presets") or {}
    out = []
    for e in found.values():
        low = e["name"].lower()
        q = RE_QUANT.search(e["name"])
        e.update(size_gb=round(e["size_gb"], 1), complete=e["found"] == e["parts"] and bool(e["path"]),
                 quant=q.group(0) if q else "",
                 kind="vision projector" if "mmproj" in low else "MTP draft" if low.startswith("mtp-") else "model",
                 used_by=[n for n, p in ps.items()
                          if e["path"] and os.path.expanduser(p.get("model", "")) == e["path"]])
        if e["kind"] == "model" and e["complete"]:
            meta = gguf.info(e["path"])
            if not meta.get("error"):
                e["meta"] = {k: meta[k] for k in ("architecture", "size_label", "context_length", "experts",
                                                  "has_engram", "has_mtp", "engram_gb", "resident_gb")}
                if not e["quant"]:
                    e["quant"] = meta.get("size_label", "")
        out.append(e)
    out.sort(key=lambda e: (e["kind"] != "model", e["folder"], e["name"]))
    # a projector in the same folder is offered for that folder's models
    projectors = {e["folder"]: e["path"] for e in out if e["kind"] == "vision projector"}
    for e in out:
        if e["kind"] == "model":
            e["mmproj"] = projectors.get(e["folder"])
    return {"root": root, "exists": os.path.isdir(root), "models": out}


def fit_context(meta, cache_type="q8_0", parallel=1):
    """Largest context step that fits in memory next to the weights. Returns (ctx, note).
    The room is what the platform says a model may use: the GPU's share of unified memory on a
    Mac, RAM minus a reserve for the OS on a machine without a GPU."""
    cap = int(meta.get("context_length") or 32768)
    room_gb = (P.model_memory_mb() or 9728) / 1024.0
    where = "GPU memory" if P.memory_model == "unified" else "RAM for models"
    weights = meta.get("resident_gb") or 0
    budget = room_gb - weights
    if budget < 1:
        if meta.get("experts"):
            # A mixture-of-experts file bigger than that still runs: llama.cpp maps it and the OS
            # pages experts in from the disk as they're used. Keep context modest to leave room.
            ctx = min(cap, 65536)
            return ctx, "the weights (%.1f GB) are more than %.0f GB of %s: experts page in from the disk, " \
                        "so context stays at %dk" % (weights, room_gb, where, ctx // 1024)
        return min(cap, 8192), "the weights (%.1f GB) barely fit this machine: expect it to be slow" % weights
    steps = [c for c in CONTEXT_STEPS if c <= cap] or [cap]
    for step in steps:
        need = gguf.kv_gb(meta, step, cache_type, parallel)
        if need is None:
            if step <= 32768:
                return step, "context %dk (the file doesn't describe its attention, so a safe default)" % (step // 1024)
            continue
        if need <= budget:
            return step, "context %dk uses %.1f GB beside %.1f GB of weights" % (step // 1024, need, weights)
    return steps[-1], "context %dk: memory is tight" % (steps[-1] // 1024)


def tuned_preset(path, alias, mmproj=None, params=None, source=""):
    """A preset tuned for this file on this machine (see the module docstring)."""
    s = settings()
    meta = gguf.info(path)
    if meta.get("error"):
        raise RuntimeError("Can't read %s: %s" % (os.path.basename(path), meta["error"]))
    p = dict(llama.PRESET_DEFAULTS)
    p.update(model=path, alias=alias, source=source, jinja=True, flash_attn="on",
             cache_k="q8_0", cache_v="q8_0", parallel=1)
    p["host"] = "0.0.0.0" if s.get("runner_enabled") else "127.0.0.1"
    used_ports = {int(v.get("port", 8080)) for v in (s.get("llama_presets") or {}).values()}
    p["port"] = 8080
    p["ctx"], note = fit_context(meta)
    notes = [note]
    if meta.get("has_engram"):
        p.update(engram_cpu=True, load_mode="mmap", lazy_mode="on")
        notes.append("engram (%.1f GB) stays on the SSD" % meta["engram_gb"])
    if meta.get("has_mtp"):
        p.update(mtp=True, mtp_n=2)
        notes.append("MTP head found: speculative decoding on")
    if mmproj:
        p["mmproj"] = mmproj
        notes.append("vision projector attached")
    fs = meta.get("sampling") or {}
    for src, dst in (("temp", "temp"), ("top_p", "top_p"), ("top_k", "top_k"), ("min_p", "min_p"),
                     ("penalty_repeat", "repeat_penalty")):
        if fs.get(src) is not None:
            p[dst] = round(float(fs[src]), 3) if dst != "top_k" else int(fs[src])
    if fs and not params:
        notes.append("sampling from the values the model's makers put in the file")
    params = params or {}
    for src, dst in (("temperature", "temp"), ("top_p", "top_p"), ("top_k", "top_k"), ("min_p", "min_p"),
                     ("presence_penalty", "presence_penalty"), ("repeat_penalty", "repeat_penalty")):
        if src in params and params[src] is not None:
            p[dst] = round(float(params[src]), 3) if dst != "top_k" else int(params[src])
    if any(k in params for k in ("temperature", "top_p", "top_k")):
        notes.append("sampling from Ollama's settings for this model")
    if not meta.get("has_template"):
        notes.append("no chat template in the file: llama.cpp will guess")
    if p["port"] in used_ports and source:
        notes.append("uses port 8080 like your other presets: only one runs at a time")
    return llama.clean_preset(p), notes, meta


def preset_from(kind, ref):
    """kind "gguf": ref = path under models_dir; kind "ollama": ref = Ollama model name."""
    if kind == "gguf":
        files = gguf_files()["models"]
        e = next((m for m in files if m["path"] == ref), None)
        if not e:
            raise RuntimeError("That file isn't in your models folder.")
        name = re.sub(r"[^A-Za-z0-9 ._():-]+", "-", e["name"])[:60]
        p, notes, meta = tuned_preset(e["path"], alias=e["name"].lower()[:60], mmproj=e.get("mmproj"),
                                      source="file")
        return {"name": name, "preset": p, "notes": notes}
    if kind == "ollama":
        man = next((m for m in ollama_mod.manifests() if m["name"] == ref), None)
        if man and man.get("kind") == "safetensors" and not man.get("model_blob"):
            raise RuntimeError("%s is stored in MLX/safetensors format; llama.cpp can only run GGUF models." % ref)
        if not man or not man.get("model_blob"):
            raise RuntimeError("Ollama has no model file for %s." % ref)
        if not gguf.is_gguf(man["model_blob"]):
            raise RuntimeError("%s is stored in MLX/safetensors format; llama.cpp can only run GGUF models." % ref)
        p, notes, meta = tuned_preset(man["model_blob"], alias=ref, mmproj=man.get("projector"),
                                      params=man.get("params"), source="ollama:" + ref)
        notes.insert(0, "runs straight from Ollama's storage: no copy, no extra disk space")
        return {"name": (ref + " (ollama)")[:60], "preset": p, "notes": notes}
    raise RuntimeError("unknown source")


def library(s=None):
    s = s or settings()
    return {"gguf": gguf_files(s), "ollama": ollama_mod.library(s)}
