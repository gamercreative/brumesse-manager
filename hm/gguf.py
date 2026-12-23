"""Read what the manager needs from GGUF headers, without loading any weights.

From the key-value section: architecture, trained context, layer and attention-head counts,
and the general.* names. From the tensor list: whether the file has an engram (Qwen4's
per_layer_token_embd n-gram table, which llama.cpp can keep on the SSD) or an MTP head, and how
many bytes each takes. Split files (-00001-of-0000N) are read part by part.
"""
import os
import struct

MAGIC = b"GGUF"
_SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?",
           10: "<Q", 11: "<q", 12: "<d"}
_STRING, _ARRAY = 8, 9
_CACHE = {}


class _Reader(object):
    def __init__(self, f):
        self.f = f

    def unpack(self, fmt):
        n = struct.calcsize(fmt)
        data = self.f.read(n)
        if len(data) != n:
            raise ValueError("truncated GGUF header")
        return struct.unpack(fmt, data)[0]

    def string(self, keep=True):
        n = self.unpack("<Q")
        if n > 1 << 26:
            raise ValueError("corrupt string length")
        if not keep:
            self.f.seek(n, 1)
            return None
        return self.f.read(n).decode("utf-8", "replace")

    def value(self, vtype, keep=True):
        if vtype in _SCALAR:
            return self.unpack(_SCALAR[vtype])
        if vtype == _STRING:
            return self.string(keep)
        if vtype == _ARRAY:
            etype, count = self.unpack("<I"), self.unpack("<Q")
            if etype in _SCALAR and etype != 7:
                size = struct.calcsize(_SCALAR[etype])
                if keep and count <= 4096:  # small arrays, e.g. per-layer head counts
                    return list(struct.unpack("<%d%s" % (count, _SCALAR[etype][1]), self.f.read(size * count)))
                self.f.seek(size * count, 1)
                return None
            for _ in range(count):  # strings or nested arrays (tokenizer vocab): skip them
                self.value(etype, keep=False)
            return None
        raise ValueError("unknown GGUF value type %s" % vtype)


def is_gguf(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == MAGIC
    except OSError:
        return False


def _read_one(path):
    kv, tensors = {}, []
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if f.read(4) != MAGIC:
            raise ValueError("not a GGUF file")
        r = _Reader(f)
        version = r.unpack("<I")
        n_tensors = r.unpack("<Q") if version >= 2 else r.unpack("<I")
        n_kv = r.unpack("<Q") if version >= 2 else r.unpack("<I")
        for _ in range(n_kv):
            key = r.string()
            vtype = r.unpack("<I")
            want = not key.startswith("tokenizer.ggml.")
            val = r.value(vtype, keep=want)
            if want and val is not None:
                kv[key] = val
        for _ in range(n_tensors):
            name = r.string()
            n_dims = r.unpack("<I")
            for _ in range(n_dims):
                r.unpack("<Q")
            r.unpack("<I")  # type
            tensors.append((name, r.unpack("<Q")))
        align = int(kv.get("general.alignment", 32))
        if align < 1:
            raise ValueError("corrupt alignment")
        data_start = (f.tell() + align - 1) // align * align
    # Tensor sizes from the gaps between their offsets (the last one runs to the end of the file).
    tensors.sort(key=lambda t: t[1])
    sized = []
    for i, (name, off) in enumerate(tensors):
        end = tensors[i + 1][1] if i + 1 < len(tensors) else size - data_start
        sized.append((name, max(0, end - off)))
    return kv, sized, size


def split_parts(path):
    """All parts of a split GGUF given its first part (or just [path])."""
    base = os.path.basename(path)
    import re
    m = re.match(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", base)
    if not m:
        return [path]
    n = int(m.group(3))
    d = os.path.dirname(path)
    return [os.path.join(d, "%s-%05d-of-%05d.gguf" % (m.group(1), i, n)) for i in range(1, n + 1)]


def info(path):
    """Summary of a GGUF model (all parts of a split file); cached by size and mtime."""
    parts = split_parts(path)
    try:
        key = tuple((p, os.path.getsize(p), int(os.path.getmtime(p))) for p in parts)
    except OSError:
        return {"error": "missing parts", "parts_found": sum(os.path.exists(p) for p in parts),
                "parts": len(parts)}
    if key in _CACHE:
        return _CACHE[key]
    kv, sizes, total = {}, [], 0
    try:
        for p in parts:
            k, s, n = _read_one(p)
            for name, val in k.items():
                kv.setdefault(name, val)
            sizes += s
            total += n
    except (OSError, ValueError, struct.error) as e:
        return {"error": str(e)}
    arch = kv.get("general.architecture", "")

    def a(name, default=None):
        return kv.get("%s.%s" % (arch, name), default)

    engram = sum(n for t, n in sizes if "per_layer_token_embd" in t)
    mtp = sum(n for t, n in sizes if ".nextn." in t or "mtp" in t.split(".")[0] or ".mtp." in t)
    heads_kv = a("attention.head_count_kv")
    heads = a("attention.head_count")
    if isinstance(heads_kv, list):
        attn_layers = sum(1 for h in heads_kv if h)
        heads_kv = max(heads_kv) if heads_kv else None
    else:
        attn_layers = a("block_count")
        interval = a("full_attention_interval")
        if interval and attn_layers:
            attn_layers = max(1, int(attn_layers) // int(interval))
    if isinstance(heads, list):
        heads = max(heads) if heads else None
    # Sliding-window layers (Gemma, gpt-oss) only cache the last `window` tokens.
    window = a("attention.sliding_window")
    swa_layers = 0
    if window and attn_layers:
        pattern = a("attention.sliding_window_pattern")
        if isinstance(pattern, list) and pattern:
            swa_layers = sum(1 for x in pattern if x)
        elif arch.startswith("gemma"):
            swa_layers = int(attn_layers) - int(attn_layers) // 6  # 5 local : 1 global
        attn_layers = int(attn_layers) - swa_layers
    head_dim = a("attention.key_length") or (
        (a("embedding_length") // heads) if a("embedding_length") and heads else None)
    out = {
        "architecture": arch,
        "name": kv.get("general.name") or kv.get("general.basename") or "",
        "size_label": kv.get("general.size_label", ""),
        "context_length": a("context_length"),
        "layers": a("block_count"),
        "attention_layers": attn_layers,
        "swa_layers": swa_layers,
        "swa_window": int(window) if swa_layers else None,
        "kv_heads": heads_kv,
        "head_dim": head_dim,
        "experts": a("expert_count"),
        "experts_used": a("expert_used_count"),
        "has_template": "tokenizer.chat_template" in kv or any(k.startswith("tokenizer.chat_template") for k in kv),
        "file_gb": round(total / 2**30, 2),
        "engram_gb": round(engram / 2**30, 2),
        "mtp_gb": round(mtp / 2**30, 2),
        "has_engram": engram > 0,
        "has_mtp": mtp > 0 or bool(a("nextn_predict_layers")),
        "resident_gb": round((total - engram) / 2**30, 2),
        "sampling": {k.split(".")[-1]: v for k, v in kv.items() if k.startswith("general.sampling.")},
    }
    _CACHE[key] = out
    return out


def kv_gb(meta, ctx, cache_type="q8_0", parallel=1):
    """Context (KV cache) memory for `ctx` tokens: keys + values of every attention layer.
    Linear-attention layers (Qwen3.5/4 hybrids) cache nothing; sliding-window layers cache at most
    their window. None when the file doesn't say enough."""
    layers, heads, dim = meta.get("attention_layers"), meta.get("kv_heads"), meta.get("head_dim")
    if not (layers and heads and dim):
        return None
    width = {"f32": 4, "f16": 2, "bf16": 2, "q8_0": 1.0625, "q5_1": 0.75, "q5_0": 0.6875,
             "q4_1": 0.625, "q4_0": 0.5625, "iq4_nl": 0.5625}.get(cache_type, 2)
    per_layer_token = 2 * int(heads) * int(dim) * width
    tokens = int(layers) * ctx * parallel
    if meta.get("swa_layers"):
        tokens += meta["swa_layers"] * min(ctx, meta["swa_window"] or ctx) * parallel
    return per_layer_token * tokens / 2**30
