import { state, api, $, $$, esc, icon, busy, can, actionBtn, armed, toast, copyText, copyBtn, emit, on, isRemote, targetName, setHTML, k } from "../core.js";

let root = null, data = null, library = null;
let edit = { name: null, orig: null, dirty: false, snap: null, notes: [] };
let previewTimer = null;

const FIELDS_HTML = `
  <div class="group-title">Model and network</div>
  <label class="field">Preset name <input name="__name" required></label>
  <label class="field">Served as (model name clients use) <input name="alias" placeholder="file name"></label>
  <label class="field wide">Model file
    <select id="ggufPick"></select>
    <input name="model" class="mono" placeholder="/Users/you/models/…/model.gguf (first part of a split file)">
  </label>
  <label class="field wide">Vision projector (optional)
    <input name="mmproj" class="mono" placeholder="mmproj-….gguf, only for models that read images">
  </label>
  <label class="field">Who can connect
    <select name="host">
      <option value="127.0.0.1">Only the machine it runs on</option>
      <option value="0.0.0.0">Every device on the network</option>
    </select>
  </label>
  <label class="field">Port <input name="port" type="number" min="1" max="65535"></label>
  <label class="field">API key <input name="api_key" type="password" placeholder="none"></label>

  <div class="group-title">Context and memory</div>
  <label class="field">Context window
    <select name="ctx">
      <option value="8192">8k</option><option value="16384">16k</option><option value="32768">32k</option>
      <option value="49152">48k</option><option value="65536">64k</option><option value="98304">96k</option>
      <option value="131072">128k</option><option value="196608">192k</option><option value="262144">256k</option>
    </select>
  </label>
  <label class="field">Parallel requests <input name="parallel" type="number" min="1" max="32"></label>
  <label class="field">KV cache keys <select name="cache_k" class="cacheSel"></select></label>
  <label class="field">KV cache values <select name="cache_v" class="cacheSel"></select></label>
  <label class="field">Flash attention
    <select name="flash_attn"><option value="">default</option><option value="on">on</option><option value="off">off</option><option value="auto">auto</option></select>
  </label>
  <label class="field">GPU layers <input name="gpu_layers" type="number" min="0" max="999" placeholder="default (all)"></label>
  <label class="field">Load mode
    <select name="load_mode"><option value="">default</option><option value="mmap">mmap</option></select>
  </label>
  <label class="field">Lazy mode
    <select name="lazy_mode"><option value="">default</option><option value="on">on</option><option value="off">off</option><option value="auto">auto</option></select>
  </label>
  <label class="switch wide"><input type="checkbox" name="engram_cpu"><span class="text">Keep the engram on the SSD
    <small>-ot per_layer_token_embd=CPU · for Qwen4 with lazy mode on</small></span></label>

  <div class="group-title">Speed</div>
  <label class="switch"><input type="checkbox" name="mtp"><span class="text">MTP speculative decoding<small>needs a model with an MTP head</small></span></label>
  <label class="field">Draft depth
    <select name="mtp_n"><option>1</option><option>2</option><option>3</option><option>4</option></select>
  </label>
  <div class="hint" style="align-self:end">Try depth 1 and 2, then compare them with Benchmark.</div>

  <div class="group-title">Sampling <span class="spacer"></span>
    <button type="button" class="btn small" id="sampThink">Thinking: coding, agents</button>
    <button type="button" class="btn small" id="sampNoThink">No thinking: quick replies</button>
    <button type="button" class="btn small ghost" id="sampClear">Model defaults</button>
  </div>
  <label class="field">Thinking
    <select name="reasoning"><option value="">default (on)</option><option value="off">off</option></select>
  </label>
  <label class="field">Temperature <input name="temp" placeholder="model default"></label>
  <label class="field">Top-p <input name="top_p" placeholder="model default"></label>
  <label class="field">Top-k <input name="top_k" placeholder="model default"></label>
  <label class="field">Min-p <input name="min_p" placeholder="model default"></label>
  <label class="field">Presence penalty <input name="presence_penalty" placeholder="model default"></label>
  <label class="field">Repeat penalty <input name="repeat_penalty" placeholder="model default"></label>

  <div class="group-title">Advanced</div>
  <label class="switch wide"><input type="checkbox" name="jinja"><span class="text">Use the model's own chat template
    <small>--jinja · needed for tool calls in Qwen Code and Hermes</small></span></label>
  <label class="field wide">Extra arguments <input name="extra_args" class="mono" placeholder="anything else, e.g. --metrics -lv 4"></label>`;

function serverPanel() {
  const s = data.status, b = busy();
  if (!s.installed && !s.running) {
    return `<div class="panel-head"><h2>Server</h2></div>
      <div class="notice warn">${icon("alert")}<div><b>llama-server not found.</b> Install llama.cpp (<code>brew install llama.cpp</code>)
      or set the path to <code>llama-server</code> in Settings.</div></div>`;
  }
  if (!s.running) {
    const w = s.watchdog || {};
    return `<div class="panel-head"><h2>Server</h2><div class="spacer"></div><span class="pill">stopped</span></div>
      <dl class="kv"><dt>Starts with preset</dt><dd><b>${esc(s.preset || "none yet")}</b></dd>
        <dt>Program</dt><dd><code>${esc(s.binary || "")}</code></dd>
        ${w.gave_up ? '<dt>Watchdog</dt><dd><span class="pill bad">gave up after repeated failures; check the llama log</span></dd>' : ""}</dl>
      <div class="btns" style="margin-top:12px">${s.preset ? actionBtn("start:llama", "Start", "primary", "play") : ""}</div>`;
  }
  const ready = s.health === "ready", st = s.stats || {};
  const speed = [st.gen_tps != null ? `<b>${st.gen_tps}</b> tok/s generation` : "", st.prompt_tps != null ? `${st.prompt_tps} tok/s prompt` : "",
    st.accept != null ? `${Math.round(st.accept * 100)}% drafts accepted` : ""].filter(Boolean).join(" · ");
  const url = (label, u) => u ? `<dt>${label}</dt><dd><code>${esc(u)}</code>${copyBtn(u)}</dd>` : "";
  return `<div class="panel-head"><h2>Server</h2><div class="spacer"></div>
      <span class="pill ${ready ? "ok" : "warn"}"><span class="dot ${ready ? "on" : "busy"}"></span>${ready ? "ready" : esc(s.health)}</span>
      ${s.count > 1 ? `<span class="pill warn">${s.count} llama-server processes</span>` : ""}</div>
    ${s.differs ? `<div class="notice warn" style="margin-bottom:12px">${icon("alert")}<div>This server runs a different command than preset
      <b>${esc(s.preset)}</b>${s.running_preset ? "" : " (it was started outside the manager)"}. Restart to apply the preset.</div></div>` : ""}
    <div class="row">
      <dl class="kv">
        <dt>Preset</dt><dd>${esc(s.running_preset || "started outside the manager")}</dd>
        <dt>Model</dt><dd><b>${esc(s.alias || "?")}</b> <span class="faint">${esc(s.model_file || "")}</span></dd>
        <dt>Context · KV · MTP</dt><dd>${k(s.n_ctx)} · ${esc(s.cache)} · ${s.mtp ? "depth " + esc(s.mtp) : "off"}</dd>
        <dt>Process</dt><dd>pid ${s.pid} · up ${esc(s.uptime)} · ${(s.mem_mb / 1024).toFixed(1)} GB resident</dd>
        <dt>Last request</dt><dd>${speed || `<span class="faint">no requests yet${s.running_preset ? "" : " (speeds come from the manager's log)"}</span>`}</dd>
      </dl>
      <dl class="kv">
        ${url(isRemote() ? "On " + targetName() + " itself" : "This machine", s.local_url)}
        ${url("Tailscale", s.tailscale_url)}${url("Wi-Fi / LAN", s.lan_url)}${url("Bonjour", s.bonjour_url)}
        ${s.host === "0.0.0.0" ? "" : `<dt>Other devices</dt><dd class="faint">not reachable: “Who can connect” is the machine it runs on</dd>`}
        <dt>Access</dt><dd>${s.auth ? '<span class="pill ok">API key required</span>' : '<span class="faint">no API key</span>'}</dd>
      </dl>
    </div>
    <div class="btns" style="margin-top:12px">${actionBtn("restart:llama", "Restart", s.differs ? "primary" : "", "restart")}${actionBtn("stop:llama", "Stop", "", "stop")}
      <button class="btn" data-action="bench:llama" ${b || !ready ? "disabled" : ""}>${icon("gauge")}Quick benchmark</button></div>`;
}

function benchTable() {
  const rows = (data.bench || []).filter((r) => !r.error);
  if (!rows.length) return '<div class="empty">No results yet. Start the server and press Quick benchmark.</div>';
  const best = Math.max(...rows.map((r) => r.gen_tps || 0));
  const pf = (r) => (r.prefill || []).find((p) => p.size === 512 || p.size === null);
  return `<div class="table-wrap"><table><thead><tr><th>When</th><th>Preset</th><th>Settings</th>
      <th class="num">Generation</th><th class="num">Prompt (512)</th><th class="num">MTP drafts accepted</th></tr></thead><tbody>
    ${rows.slice().reverse().map((r) => `<tr><td>${esc(r.time)}</td><td>${esc(r.label)}</td>
      <td class="faint">${k((r.settings || {}).ctx)} · ${esc((r.settings || {}).kv || "")}${(r.settings || {}).mtp ? " · MTP " + esc(r.settings.mtp) : ""}</td>
      <td class="num ${r.gen_tps === best ? "best" : ""}">${r.gen_tps != null ? r.gen_tps + " tok/s" : "–"}</td>
      <td class="num">${pf(r) && pf(r).tps != null ? pf(r).tps + " tok/s" : "–"}</td>
      <td class="num">${r.accept != null ? Math.round(r.accept * 100) + "%" : "–"}</td></tr>`).join("")}</tbody></table></div>`;
}

// ---------------------------------------------------------------- preset editor

const form = () => $("#preset", root);

function setField(k, v) {
  const input = form().elements[k];
  if (!input) return;
  if (input.type === "checkbox") { input.checked = !!v; return; }
  if (input.tagName === "SELECT" && ![...input.options].some((o) => o.value === String(v ?? ""))) input.add(new Option(String(v), String(v)));
  input.value = v ?? "";
}

function readPreset() {
  const p = {};
  for (const key of Object.keys(data.defaults)) {
    const input = form().elements[key];
    if (input) p[key] = input.type === "checkbox" ? input.checked : input.value.trim();
    else p[key] = (edit.base || {})[key] ?? data.defaults[key];
  }
  return p;
}

function fillPreset(name, p) {
  setField("__name", name);
  for (const key of Object.keys(data.defaults)) setField(key, p[key]);
  edit.base = p;
  syncPick();
  $("#presetMsg", root).textContent = "";
  renderNotes();
  previewSoon();
}

function renderNotes() {
  const n = edit.notes || [];
  setHTML($("#presetNotes", root), n.length ? `<div class="notice">${icon("bolt")}<div><b>Tuned for this machine:</b> ${n.map(esc).join(" · ")}.
    Review it, then Save.</div></div>` : "");
}

function renderBar() {
  const names = Object.keys(data.presets);
  const opts = names.map((n) => `<option value="${esc(n)}">${esc(n)}${n === data.active ? " · default" : ""}</option>`);
  if (edit.orig === null && edit.name !== null) opts.push(`<option value="__new">${esc(edit.name)} (not saved)</option>`);
  const sel = $("#presetSel", root);
  sel.innerHTML = opts.join("") || '<option value="">no presets yet</option>';
  sel.value = edit.orig === null && edit.name !== null ? "__new" : (edit.name || "");
  $("#presetDel", root).disabled = !edit.orig;
  $("#presetDup", root).disabled = !edit.orig;
  $("#presetNote", root).textContent = edit.dirty ? "unsaved changes" : "";
}

function loadPreset(name) {
  const p = data.presets[name];
  if (!p) return;
  const snap = JSON.stringify(p);
  if (edit.orig === name && edit.snap === snap && !edit.dirty) return;
  edit = { name, orig: name, dirty: false, snap, notes: [] };
  fillPreset(name, p);
  renderBar();
}

export function openNewPreset(preset, name, notes) {
  edit = { name: name || "new preset", orig: null, dirty: true, snap: null, notes: notes || [] };
  fillPreset(edit.name, Object.assign({}, data.defaults, preset || {}));
  edit.dirty = true;
  renderBar();
  root.querySelector("#presetPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

function syncPick() {
  const pick = $("#ggufPick", root);
  if (!pick) return;
  const cur = form().elements.model.value;
  const models = library ? library.gguf.models.filter((m) => m.kind === "model" && m.path) : [];
  const fromOllama = library ? library.ollama.models.filter((m) => m.gguf) : [];
  pick.innerHTML = `<option value="">Choose a file from ${library ? esc(library.gguf.root) : "your models folder"}…</option>` +
    models.map((m) => `<option value="${esc(m.path)}">${esc(m.name)} · ${m.size_gb} GB${m.parts > 1 ? " · " + m.parts + " parts" : ""}${m.complete ? "" : " · INCOMPLETE"}</option>`).join("") +
    (fromOllama.length ? `<option disabled>── Ollama models: use “Run in llama.cpp” on the Models page ──</option>` : "");
  pick.value = models.some((m) => m.path === cur) ? cur : "";
}

function previewSoon() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    try {
      const d = await api("/api/llama/preview", { preset: readPreset() });
      const pre = $("#cmdPreview", root);
      if (!pre) return;
      pre.textContent = d.command;
      pre.style.color = d.error ? "var(--bad)" : "";
    } catch (e) { /* shown on save */ }
  }, 180);
}

function markDirty() { edit.dirty = true; $("#presetNote", root).textContent = "unsaved changes"; previewSoon(); }

async function save(andRun) {
  const name = form().elements.__name.value.trim();
  try {
    await api("/api/llama/preset", { name, preset: readPreset(), old_name: edit.orig, make_active: andRun });
    edit = { name, orig: name, dirty: false, snap: null, notes: [] };
    $("#presetMsg", root).textContent = "Saved.";
    if (andRun) { await api("/api/do", { name: "llama:use", arg: name }).catch((e) => toast(e.message)); emit("refresh"); }
    await refresh();
  } catch (e) { $("#presetMsg", root).innerHTML = `<span style="color:var(--bad)">${esc(e.message)}</span>`; }
}

function sampling(mode) {
  const v = mode === "think" ? { reasoning: "", temp: "1.0", top_p: "0.95", top_k: "20", min_p: "0.0", presence_penalty: "", repeat_penalty: "" }
    : mode === "nothink" ? { reasoning: "off", temp: "0.7", top_p: "0.8", top_k: "20", min_p: "0.0", presence_penalty: "1.5", repeat_penalty: "" }
    : { reasoning: "", temp: "", top_p: "", top_k: "", min_p: "", presence_penalty: "", repeat_penalty: "" };
  for (const [key, x] of Object.entries(v)) setField(key, x);
  markDirty();
}

async function refresh() {
  if (!root) return;
  const el = root;
  let answer;
  try {
    answer = await Promise.all([api("/api/llama"), api("/api/library").catch(() => library)]);
  } catch (e) { if (root === el) setHTML($("#serverPanel", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (root !== el) return;  // the page was left or shows another machine now
  [data, library] = answer;
  $("#presetPanel", root).inert = false;
  $$(".cacheSel", root).forEach((s) => { if (!s.options.length) s.innerHTML = data.cache_types.map((c) => `<option>${c}</option>`).join(""); });
  setHTML($("#serverPanel", root), serverPanel());
  setHTML($("#bench", root), benchTable());
  const names = Object.keys(data.presets);
  if (!edit.dirty) {
    if (edit.orig && data.presets[edit.orig]) loadPreset(edit.orig);
    else if (edit.orig === null && edit.name !== null) { /* keep the unsaved preset */ }
    else if (names.length) loadPreset(data.active || names[0]);
    else openNewPreset();
  }
  renderBar();
  if (state.pendingPreset) {
    const p = state.pendingPreset; state.pendingPreset = null;
    openNewPreset(p.preset, p.name, p.notes);
  }
}

export default {
  id: "llama", title: "llama.cpp", icon: "chip", scope: "target", interval: 3000,
  subtitle: (st) => st && st.llama ? (st.llama.running ? `${st.llama.running_preset || st.llama.alias || "server"} · ${st.llama.health}` : "stopped") + (isRemote() ? " · " + st.machine : "") : "",
  mount(el) {
    root = el; data = library = null;  // the last visit may have shown another machine
    edit = { name: null, orig: null, dirty: false, snap: null, notes: [] };
    el.innerHTML = `<section class="glass panel" id="serverPanel"><div class="empty">Loading…</div></section>
      <section class="glass panel" id="presetPanel">
        <div class="panel-head"><h2>Preset</h2>
          <select id="presetSel" style="min-width:200px"></select>
          <button class="btn small" id="presetNew">${icon("plus")}New</button>
          <button class="btn small" id="presetDup">Duplicate</button>
          <button class="btn small danger" id="presetDel">Delete</button>
          <div class="spacer"></div><span class="hint" id="presetNote"></span></div>
        <div id="presetNotes" style="margin-bottom:12px"></div>
        <form class="fields" id="preset" autocomplete="off">${FIELDS_HTML}</form>
        <div class="group-title" style="margin-top:16px">Command this preset runs</div>
        <pre id="cmdPreview" style="margin-top:8px"></pre>
        <div class="btns" style="margin-top:12px">
          <button class="btn primary" id="presetSaveRun">${icon("play")}Save &amp; restart server</button>
          <button class="btn" id="presetSave">Save preset</button>
          <button class="btn ghost" id="cmdCopy">${icon("copy")}Copy command</button>
          <span class="hint" id="presetMsg"></span></div>
      </section>
      <section class="glass panel">
        <div class="panel-head"><h2>Benchmark</h2><span class="hint">Quick test of the running server. Change one thing, Save &amp; restart, run again.</span>
          <div class="spacer"></div>
          <button class="btn small primary" data-action="bench:llama">${icon("gauge")}Quick benchmark</button>
          <button class="btn small" data-page="bench">Compare everything</button></div>
        <div id="bench"></div>
      </section>`;
    $("#presetPanel", el).inert = true;  // nothing to edit until this machine answered
    const f = form();
    if (isRemote()) {
      const x = f.elements.extra_args;
      x.readOnly = true;
      x.title = "Extra arguments can name any file or folder, so they can only be changed on that machine itself.";
      x.closest("label").insertAdjacentHTML("beforeend", '<small class="faint">only editable on that machine itself</small>');
    }
    f.addEventListener("input", markDirty);
    f.addEventListener("change", markDirty);
    f.addEventListener("submit", (e) => e.preventDefault());
    $("#ggufPick", el).onchange = () => { const v = $("#ggufPick", el).value; if (v) { f.elements.model.value = v; markDirty(); } };
    $("#presetSel", el).onchange = () => { const v = $("#presetSel", el).value; if (v && v !== "__new") { edit.dirty = false; edit.snap = null; loadPreset(v); } };
    $("#presetNew", el).onclick = () => openNewPreset();
    $("#presetDup", el).onclick = () => openNewPreset(readPreset(), f.elements.__name.value.trim() + " copy");
    $("#presetDel", el).onclick = async (e) => {
      if (!edit.orig || !armed(e.currentTarget, "Confirm delete")) return;
      try { await api("/api/llama/preset/delete", { name: edit.orig }); edit = { name: null, orig: null, dirty: false, snap: null, notes: [] }; refresh(); }
      catch (err) { toast(err.message); }
    };
    $("#presetSave", el).onclick = () => save(false);
    $("#presetSaveRun", el).onclick = () => save(true);
    $("#cmdCopy", el).onclick = (e) => copyText($("#cmdPreview", el).textContent, e.currentTarget);
    $("#sampThink", el).onclick = () => sampling("think");
    $("#sampNoThink", el).onclick = () => sampling("nothink");
    $("#sampClear", el).onclick = () => sampling("clear");
  },
  unmount() { root = null; },
  update() { if (root && data) { setHTML($("#serverPanel", root), serverPanel()); } },
  refresh,
};

on("job-finished", () => { if (root) refresh(); });
