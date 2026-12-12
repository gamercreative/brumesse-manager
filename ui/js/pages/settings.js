import { api, $, $$, esc, icon, toast, emit, setHTML } from "../core.js";

let root = null, current = null;

const FORM = `
  <div class="group-title">Ollama and Hermes</div>
  <label class="field">Model Hermes uses (Ollama) <select name="model" id="modelSelect"></select></label>
  <label class="field">Context window
    <select name="context"><option value="8192">8k</option><option value="16384">16k</option><option value="32768">32k</option>
      <option value="49152">48k</option><option value="65536">64k</option><option value="98304">96k</option><option value="131072">128k</option></select></label>
  <label class="field">Compact conversation at
    <select name="compression_threshold"><option value="0.5">50% of context</option><option value="0.6">60%</option>
      <option value="0.7">70%</option><option value="0.75">75%</option><option value="0.8">80%</option></select></label>
  <label class="field">KV cache precision
    <select name="kv_cache_type"><option value="f16">f16 (most memory)</option><option value="q8_0">q8_0 (half)</option><option value="q4_0">q4_0 (least)</option></select></label>
  <label class="field">Keep model loaded for <input name="keep_alive" placeholder="30m, 2h, or forever" list="keepAlive">
    <datalist id="keepAlive"><option value="forever"><option value="30m"><option value="2h"><option value="5m"></datalist></label>
  <label class="field">Parallel requests <input name="num_parallel" type="number" min="1" max="8"></label>
  <label class="field">Max loaded models <input name="max_loaded_models" type="number" min="1" max="4"></label>
  <label class="field">GPU share of RAM (%) <input name="gpu_percent" type="number" min="0" max="90" placeholder="0 = macOS default"></label>
  <label class="switch"><input type="checkbox" name="flash_attention"><span class="text">Flash attention</span></label>
  <label class="field">Hermes uses
    <select name="hermes_backend"><option value="ollama">the Ollama model above</option><option value="endpoint">an endpoint (set on the Clients page)</option></select></label>
  <div class="field wide hint" id="endpointNote"></div>

  <div class="group-title">Engines</div>
  <label class="field">llama-server program <input name="llama_server" class="mono" id="llamaBin" placeholder="found automatically"></label>
  <label class="field">GGUF models folder <input name="models_dir" class="mono" placeholder="~/models"></label>
  <label class="switch wide"><input type="checkbox" name="exclusive_engines"><span class="text">One engine at a time
    <small>Starting llama.cpp unloads Ollama's models; loading an Ollama model stops llama.cpp. Keeps two big models from sharing memory.</small></span></label>

  <div class="group-title">Startup</div>
  <div class="field wide">“Start all” starts
    <div class="checks" style="margin-top:4px">
      <label class="switch"><input type="checkbox" name="start_all" value="ollama"><span class="text">Ollama</span></label>
      <label class="switch"><input type="checkbox" name="start_all" value="model"><span class="text">Ollama model</span></label>
      <label class="switch"><input type="checkbox" name="start_all" value="llama"><span class="text">llama.cpp</span></label>
      <label class="switch"><input type="checkbox" name="start_all" value="gateway"><span class="text">Hermes gateway</span></label>
      <label class="switch"><input type="checkbox" name="start_all" value="desktop"><span class="text">Hermes desktop</span></label>
    </div></div>
  <label class="switch"><input type="checkbox" name="start_all_on_launch"><span class="text">Run Start all when the manager opens
    <small>together with Open at login, this brings everything up after a restart</small></span></label>
  <label class="switch"><input type="checkbox" name="watchdog"><span class="text">Watchdog for llama.cpp
    <small>restarts it if it crashes (up to 3 times in 10 minutes), never after you stop it</small></span></label>
  <label class="switch"><input type="checkbox" id="loginToggle"><span class="text">Open at login
    <small id="loginNote">menu bar only, no window</small></span></label>`;

function fill(s, models, login) {
  const f = $("#settingsForm", root);
  const sel = $("#modelSelect", root);
  sel.innerHTML = models.map((m) => `<option>${esc(m)}</option>`).join("");
  for (const [k, v] of Object.entries(s)) {
    if (k === "start_all") { $$('[name="start_all"]', f).forEach((c) => (c.checked = v.includes(c.value))); continue; }
    const input = f.elements[k];
    if (!input || (input.length > 1 && !input.tagName)) continue;
    if (input.type === "checkbox") input.checked = !!v;
    else {
      if (input.tagName === "SELECT" && ![...input.options].some((o) => o.value === String(v))) input.add(new Option(String(v), String(v)));
      input.value = v;
    }
  }
  $("#loginToggle", root).checked = login.enabled;
  $("#loginNote", root).textContent = login.app_found ? "menu bar only, no window" : "build the app first (./build-app.sh)";
  $("#loginToggle", root).disabled = !login.app_found;
  setHTML($("#endpointNote", root), s.hermes_backend === "endpoint"
    ? `Endpoint: <code>${esc(s.hermes_endpoint || "not set")}</code> · ${esc(s.hermes_endpoint_model || "")} · change it on the <a href="#clients" data-page="clients">Clients</a> page`
    : "");
  estimate();
}

function read() {
  const f = $("#settingsForm", root), s = Object.assign({}, current.settings);
  s.model = f.model.value;
  s.context = parseInt(f.context.value, 10);
  s.compression_threshold = parseFloat(f.compression_threshold.value);
  s.kv_cache_type = f.kv_cache_type.value;
  s.keep_alive = f.keep_alive.value.trim() || "30m";
  s.num_parallel = parseInt(f.num_parallel.value, 10) || 1;
  s.max_loaded_models = parseInt(f.max_loaded_models.value, 10) || 1;
  s.gpu_percent = parseInt(f.gpu_percent.value, 10) || 0;
  s.flash_attention = f.flash_attention.checked;
  s.hermes_backend = f.hermes_backend.value;
  s.llama_server = f.llama_server.value.trim();
  s.models_dir = f.models_dir.value.trim() || "~/models";
  s.exclusive_engines = f.exclusive_engines.checked;
  s.start_all = $$('[name="start_all"]:checked', f).map((c) => c.value);
  s.start_all_on_launch = f.start_all_on_launch.checked;
  s.watchdog = f.watchdog.checked;
  return s;
}

function estimate() {
  const f = $("#settingsForm", root), th = parseFloat(f.compression_threshold.value);
  let ctx = parseInt(f.context.value, 10), note = "";
  const max = current && current.context && f.model.value === current.settings.model ? current.context.model_max : null;
  if (max && max < ctx) { ctx = max; note = ` (${f.model.value} supports at most ${Math.round(max / 1024)}k)`; }
  $("#estimate", root).textContent = `Hermes compacts at about ${Math.round(ctx * th / 1024)}k tokens${note}`;
}

async function save(apply) {
  try {
    const r = await api("/api/settings", { settings: read() }, { local: true });
    current.settings = r.settings;
    $("#saveMsg", root).textContent = "Saved to config.json for " + current.machine + ".";
    if (apply) await api("/api/action", { name: "apply" }, { local: true }).catch((e) => toast(e.message));
    emit("refresh");
  } catch (e) { $("#saveMsg", root).innerHTML = `<span style="color:var(--bad)">${esc(e.message)}</span>`; }
}

async function load() {
  try {
    const [st, m] = await Promise.all([api("/api/status", undefined, { local: true }), api("/api/models", undefined, { local: true })]);
    current = st;
    $("#settingsTitle", root).textContent = "Settings for " + st.machine;
    $("#llamaBin", root).placeholder = st.llama.binary ? "found automatically: " + st.llama.binary : "not found: enter the full path to llama-server";
    fill(st.settings, m.models.length ? m.models : [st.settings.model], st.login);
  } catch (e) { $("#saveMsg", root).textContent = e.message; }
}

export default {
  id: "settings", title: "Settings", icon: "sliders", scope: "local",
  subtitle: () => "Stored in config.json under this Mac's name; other Macs keep their own values",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel">
        <div class="panel-head"><h2 id="settingsTitle">Settings</h2></div>
        <form class="fields" id="settingsForm" onsubmit="return false">${FORM}</form>
        <div class="btns" style="margin-top:16px">
          <button class="btn primary" id="saveApply">${icon("check")}Save &amp; apply</button>
          <button class="btn" id="saveOnly">Save only</button>
          <span class="hint" id="saveMsg"></span><div class="spacer"></div><span class="hint" id="estimate"></span></div>
      </section>`;
    $("#settingsForm", el).addEventListener("change", (e) => {
      if (e.target.id === "loginToggle") {
        api("/api/action", { name: e.target.checked ? "login:on" : "login:off" }, { local: true }).then(() => emit("refresh")).catch((err) => toast(err.message));
        return;
      }
      estimate();
    });
    $("#saveApply", el).onclick = () => save(true);
    $("#saveOnly", el).onclick = () => save(false);
    load();
  },
  unmount() { root = null; },
};
