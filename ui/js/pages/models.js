import { state, api, $, esc, icon, busy, can, toast, emit, on, setHTML, k } from "../core.js";

let root = null, lib = null;

function ggufTable(g) {
  if (!g.exists) return `<div class="notice warn">${icon("alert")}<div>The folder <code>${esc(g.root)}</code> doesn't exist. Set the GGUF models folder in Settings.</div></div>`;
  if (!g.models.length) return '<div class="empty">No .gguf files in this folder yet.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Model</th><th>Details</th><th class="num">Size</th><th></th></tr></thead><tbody>
    ${g.models.map((m) => {
      const meta = m.meta || {};
      const badges = [
        meta.architecture ? `<span class="pill">${esc(meta.architecture)}</span>` : "",
        m.quant ? `<span class="pill">${esc(m.quant)}</span>` : "",
        meta.context_length ? `<span class="pill">${k(meta.context_length)} ctx</span>` : "",
        meta.experts ? `<span class="pill">MoE ${meta.experts}</span>` : "",
        meta.has_engram ? `<span class="pill accent">engram ${meta.engram_gb} GB</span>` : "",
        meta.has_mtp ? `<span class="pill accent">MTP</span>` : "",
        m.mmproj ? `<span class="pill">vision</span>` : "",
        m.kind !== "model" ? `<span class="pill">${esc(m.kind)}</span>` : "",
        m.complete ? "" : `<span class="pill warn">${m.found} of ${m.parts} parts</span>`,
      ].join(" ");
      return `<tr><td><b>${esc(m.name)}</b><div class="faint">${esc(m.folder)}</div>
          ${m.used_by.length ? `<div style="margin-top:4px">${m.used_by.map((n) => `<span class="pill accent">${esc(n)}</span>`).join(" ")}</div>` : ""}</td>
        <td><div class="btns">${badges}</div></td>
        <td class="num">${m.size_gb} GB${meta.resident_gb && meta.has_engram ? `<div class="faint">${meta.resident_gb} GB in memory</div>` : ""}</td>
        <td>${m.kind === "model" && m.complete ? `<div class="btns"><button class="btn small primary" data-tune="gguf" data-ref="${esc(m.path)}">${icon("bolt")}Tuned preset</button></div>` : ""}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

function ollamaTable(o) {
  const b = busy();
  if (!o.up && !o.models.length) return `<div class="notice">${icon("info")}<div>Ollama is not running. <button class="btn small primary" data-action="start:ollama" ${!can("start:ollama") || b ? "disabled" : ""}>Start Ollama</button></div></div>`;
  return `${o.foreign ? `<div class="notice warn" style="margin-bottom:10px">${icon("alert")}<div>Another Ollama server answers on the Ollama port; these are its models.</div></div>` : ""}
    <div class="table-wrap"><table><thead><tr><th>Model</th><th>Format</th><th class="num">Size</th><th></th></tr></thead><tbody>
    ${o.models.map((m) => `<tr>
      <td><b>${esc(m.name)}</b> ${m.loaded ? `<span class="pill ok">loaded · ${k(m.loaded_ctx)} ctx</span>` : ""} ${m.hermes ? '<span class="pill accent">Hermes</span>' : ""}
        <div class="faint">${esc([m.params, m.quant, m.family, m.modified].filter(Boolean).join(" · "))}</div></td>
      <td>${m.gguf ? `<span class="pill ok">GGUF</span>` : `<span class="pill" title="llama.cpp can't read this format">${esc(m.format)}</span>`} ${m.vision ? '<span class="pill">vision</span>' : ""}</td>
      <td class="num">${m.size_gb} GB</td>
      <td><div class="btns">
        ${m.gguf ? `<button class="btn small" data-tune="ollama" data-ref="${esc(m.name)}" title="Run this model with llama.cpp straight from Ollama's storage">${icon("chip")}Run in llama.cpp</button>` : ""}
        ${o.up ? (m.loaded ? `<button class="btn small" data-do="ollama:unload" data-arg="${esc(m.name)}" ${!can("ollama:unload") || b ? "disabled" : ""}>Unload</button>`
          : `<button class="btn small" data-do="ollama:load" data-arg="${esc(m.name)}" ${!can("ollama:load") || b ? "disabled" : ""}>Load</button>`) : ""}
        ${m.hermes || !can("hermes:model") ? "" : `<button class="btn small ghost" data-do="hermes:model" data-arg="${esc(m.name)}" ${b ? "disabled" : ""}>Use for Hermes</button>`}
        ${can("ollama:delete") ? `<button class="btn small danger" data-do="ollama:delete" data-arg="${esc(m.name)}" data-confirm="Confirm delete" ${b ? "disabled" : ""}>Delete</button>` : ""}
      </div></td></tr>`).join("")}</tbody></table></div>`;
}

async function refresh() {
  if (!root) return;
  const el = root;
  let answer;
  try { answer = await api("/api/library"); }
  catch (e) { if (root === el) setHTML($("#gguf", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (root !== el) return;  // the page was left or shows another machine now
  lib = answer;
  setHTML($("#ggufRoot", root), `Scanned <code>${esc(lib.gguf.root)}</code> · split files show as one model · a tuned preset reads the file to pick context, engram, MTP and vision settings for this machine.`);
  setHTML($("#gguf", root), ggufTable(lib.gguf));
  const o = lib.ollama;
  setHTML($("#ollamaInfo", root), o.models.length ? `${o.models.length} models · ${o.total_gb} GB on disk · GGUF models also run in llama.cpp without a copy` : "");
  setHTML($("#ollamaList", root), ollamaTable(o));
  $("#pullBox", root).classList.toggle("hidden", !can("ollama:pull"));
}

export default {
  id: "models", title: "Models", icon: "cube", scope: "target", interval: 10000,
  subtitle: (st) => st ? `GGUF files and Ollama models on ${st.machine}` : "",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel">
        <div class="panel-head"><h2>GGUF files</h2><span class="hint">for llama.cpp</span></div>
        <div class="hint" id="ggufRoot" style="margin-bottom:10px"></div>
        <div id="gguf"><div class="empty">Loading…</div></div>
      </section>
      <section class="glass panel">
        <div class="panel-head"><h2>Ollama models</h2><span class="hint" id="ollamaInfo"></span></div>
        <div id="ollamaList"></div>
        <div class="btns" id="pullBox" style="margin-top:14px">
          <input id="pullName" placeholder="Pull a model, e.g. qwen3.5:9b" style="flex:1;min-width:220px">
          <button class="btn primary" id="pullBtn">${icon("download")}Pull</button></div>
      </section>`;
    el.addEventListener("click", async (e) => {
      const t = e.target.closest("[data-tune]");
      if (!t) return;
      t.disabled = true;
      try {
        const res = await api("/api/llama/preset/from", { kind: t.dataset.tune, ref: t.dataset.ref });
        state.pendingPreset = res;
        emit("goto", "llama");
      } catch (err) { toast(err.message); t.disabled = false; }
    });
    const pull = () => {
      const n = $("#pullName", el).value.trim();
      if (!n) return;
      api("/api/do", { name: "ollama:pull", arg: n }).then(() => { $("#pullName", el).value = ""; emit("refresh"); }).catch((err) => toast(err.message));
    };
    $("#pullBtn", el).onclick = pull;
    $("#pullName", el).addEventListener("keydown", (e) => { if (e.key === "Enter") pull(); });
  },
  unmount() { root = null; },
  refresh,
};

on("job-finished", () => { if (root) refresh(); });
