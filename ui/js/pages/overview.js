// Overview for a linked machine that has no manifest (Brumesse before 2.5): the fixed page it
// always had. Newer machines describe their Overview as panels (hm/overview.py).
import { esc, gb, icon, actionBtn, setHTML, $ } from "../core.js";

let root;

function card(c) {
  const labels = Object.assign({ start: "Start", stop: "Stop" }, c.action_labels || {});
  let btns;
  if (c.missing) btns = c.key === "llama" ? `<button class="btn small" data-page="settings">Set path</button>` : "";
  else if (c.running) btns = actionBtn(`restart:${c.key}`, "Restart", "small", "restart") + actionBtn(`stop:${c.key}`, labels.stop, "small", "stop");
  else btns = actionBtn(`start:${c.key}`, labels.start, "small primary", "play");
  return `<div class="card glass ${c.running ? "running" : ""}">
    <div class="top"><div class="tile">${icon(c.icon)}</div><div class="name">${esc(c.label)}</div>
      <div class="spacer"></div><span class="dot ${c.running ? (c.busy ? "busy" : "on") : ""}"></span></div>
    <div class="detail">${esc(c.detail)}</div>
    <div class="btns">${btns}</div></div>`;
}

function memoryPanel(st) {
  const m = st.memory, used = m.free_percent == null ? null : 100 - m.free_percent;
  const models = st.loaded.map((x) => `<span class="pill">${esc(x.name)} · ${gb(x.size_mb)}</span>`);
  if (st.llama.running) models.push(`<span class="pill accent">${icon("chip")} ${esc(st.llama.alias || st.llama.model_file || "llama-server")}</span>`);
  return `<div class="panel-head"><h2>Memory</h2><div class="spacer"></div><span class="hint">${used == null ? "" : used + "% in use"}</span></div>
    <div class="meter ${used > 85 ? "hot" : ""}"><i style="width:${used || 0}%"></i></div>
    <div class="stats" style="margin-top:14px">
      <div><b>${gb(m.total_mb)}</b><span>RAM</span></div>
      <div><b>${m.swap_used_mb == null ? "–" : gb(m.swap_used_mb)}</b><span>Swap</span></div>
      ${!st.features || st.features.includes("gpu_limit") ? `<div><b>${m.gpu_limit_mb ? gb(m.gpu_limit_mb) : "default"}</b><span>GPU limit</span></div>` : ""}
    </div>
    <div class="btns" style="margin-top:12px">${models.join("") || '<span class="hint">No model in memory</span>'}</div>
    ${st.network_exposed ? '<div class="hint" style="margin-top:10px">Ollama listens on all network interfaces, so devices on your network can use it.</div>' : ""}`;
}

function banners(st) {
  let h = "";
  if (st.engine_conflict) h += `<div class="banner glass"><h3>${icon("alert")} Two engines hold a model</h3>
    <div class="hint" style="margin-bottom:10px">${esc(st.engine_conflict)}</div>
    <div class="btns">${actionBtn("stop:llama", "Stop llama.cpp", "small")}${actionBtn("stop:model", "Unload Ollama models", "small")}</div></div>`;
  const f = st.foreign_ollama;
  if (f) h += `<div class="banner glass"><h3>${icon("alert")} Another Ollama server is in the way</h3>
    <div class="hint">${esc(f.takes_api ? f.message : `Another Ollama server (pid ${f.pid}) also listens on ${f.address}. Hermes still reaches the Ollama app.`)}</div></div>`;
  if (st.drift && st.drift.length) h += `<div class="banner glass"><h3>${icon("sliders")} Not in sync with your settings</h3>
    <ul>${st.drift.map((d) => `<li><code>${esc(d.key)}</code> is ${esc(d.have ?? "unset")}, settings say ${esc(d.want)} <span class="faint">(${esc(d.where)})</span></li>`).join("")}</ul>
    <div class="btns">${actionBtn("apply", "Apply settings", "small primary")}
      ${st.drift.some((d) => d.where === "gpu") ? actionBtn("gpu", "Set GPU limit (asks for password)", "small") : ""}</div></div>`;
  return h;
}

export default {
  id: "overview", title: "Overview", icon: "grid", scope: "target",
  subtitle: (st) => st ? `${st.machine} · ${st.cards.filter((c) => c.running).length} of ${st.cards.length} running` : "",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="grid" id="cards"></section>
      <div id="banners" class="stack"></div>
      <section class="glass panel" id="memPanel"></section>`;
  },
  unmount() { root = null; },
  update(st) {
    if (!root) return;
    setHTML($("#cards", root), st.cards.map(card).join(""));
    setHTML($("#banners", root), banners(st));
    setHTML($("#memPanel", root), memoryPanel(st));
  },
};
