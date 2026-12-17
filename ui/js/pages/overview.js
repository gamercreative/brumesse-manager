import { api, $, esc, gb, icon, busy, isRemote, actionBtn, armed, toast, emit, setHTML } from "../core.js";

let root, procsKey = "", procTimer = null;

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

function awakePanel(st) {
  const a = st.awake, power = a.ac_power ? "on AC power" : a.battery != null ? `on battery (${a.battery}%)` : "on battery";
  return `<div class="panel-head"><h2>Stay awake</h2><div class="spacer"></div><span class="dot ${a.on ? "on" : ""}"></span></div>
    <div style="font-weight:600;margin-bottom:4px">${a.on ? "On: keeps running with the lid closed" : "Off: normal sleep"}</div>
    <div class="hint" style="margin-bottom:12px">${a.on
      ? `The screen still turns off. Stays on after a restart until you turn it off. Currently ${power}.${a.ac_power ? "" : " Plug it in."}`
      : `Keeps the models and Hermes reachable with the lid closed. Asks for your password. Currently ${power}.`}</div>
    ${actionBtn(a.on ? "awake:off" : "awake:on", a.on ? "Turn off" : "Turn on", a.on ? "" : "primary", "sun")}`;
}

function startupPanel(st) {
  const s = st.settings, ll = st.llama, w = ll.watchdog || {};
  return `<div class="panel-head"><h2>Startup and watchdog</h2><div class="spacer"></div>
      <button class="btn small ghost" data-page="settings">Change</button></div>
    <dl class="kv">
      <dt>Open at login</dt><dd>${st.login.supported === false ? '<span class="faint">not available here</span>' : st.login.enabled ? '<span class="pill ok">on</span>' : '<span class="pill">off</span>'}</dd>
      <dt>At launch</dt><dd>${s.start_all_on_launch ? "runs Start all (" + esc((s.start_all || []).join(", ")) + ")" : "nothing"}</dd>
      <dt>Watchdog</dt><dd>${s.watchdog ? (w.gave_up ? '<span class="pill bad">gave up after crashes</span>' : '<span class="pill ok">watching llama.cpp</span>') : '<span class="pill">off</span>'}
        ${w.restarts ? `<span class="hint">${w.restarts} restart${w.restarts > 1 ? "s" : ""} in the last hour</span>` : ""}</dd>
    </dl>`;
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

function renderProcs(units) {
  if ($(".btn.armed", root)) return;
  const b = busy();
  const key = JSON.stringify([b, units.map((u) => [u.id, u.pids, u.ports, u.serves_hermes, u.notes, Math.round(u.mem_mb / 50)])]);
  if (key === procsKey) return;
  procsKey = key;
  $("#procs", root).innerHTML = units.length ? units.map((u) => `<div class="proc">
      <div class="info">
        <div class="name">${esc(u.title)} ${u.serves_hermes ? '<span class="pill accent">Hermes uses this</span>' : ""}
          ${u.protected ? '<span class="pill">this app</span>' : ""}</div>
        <div class="meta">pid ${u.id} · up ${esc(u.uptime)} · ${u.mem_mb} MB${u.ports.length ? " · " + esc(u.ports.join(", ")) : ""}</div>
        ${u.members.length > 1 ? `<div class="members">${u.members.slice(1).map((m) => `└ ${m.pid} ${esc(m.label)}`).join("<br>")}</div>` : ""}
        ${u.notes.length ? `<div class="notes">${u.notes.map(esc).join(" · ")}</div>` : ""}
      </div>
      ${u.protected ? "" : `<div class="btns">
        <button class="btn small" data-kill="${u.id}" ${b ? "disabled" : ""}>Stop</button>
        <button class="btn small danger" data-kill="${u.id}" data-force="1" ${b ? "disabled" : ""}>Force kill</button></div>`}
    </div>`).join("") : '<div class="empty">Nothing related is running.</div>';
}

async function refreshProcs() {
  if (isRemote() || !root) return;
  try { renderProcs((await api("/api/processes")).units); } catch (e) { /* status reports problems */ }
}

export default {
  id: "overview", title: "Overview", icon: "grid", scope: "target",
  subtitle: (st) => st ? `${st.machine} · ${st.cards.filter((c) => c.running).length} of ${st.cards.length} running` : "",
  mount(el) {
    root = el;
    procsKey = "";
    el.innerHTML = `<section class="grid" id="cards"></section>
      <div id="banners" class="stack"></div>
      <div class="row">
        <section class="glass panel" id="memPanel"></section>
        <section class="glass panel" id="awakePanel"></section>
        <section class="glass panel" id="startPanel"></section>
      </div>
      <section class="glass panel" id="procPanel">
        <div class="panel-head"><h2>Processes</h2><span class="hint">Everything related to Ollama, llama.cpp and Hermes. Stop and Force kill ask you to click twice.</span></div>
        <div id="procs"><div class="empty">Loading…</div></div>
      </section>`;
    el.addEventListener("click", async (e) => {
      const k = e.target.closest("[data-kill]");
      if (!k || k.disabled) return;
      if (!armed(k, k.dataset.force ? "Confirm force kill" : "Confirm stop")) return;
      try { await api("/api/kill", { id: Number(k.dataset.kill), force: !!k.dataset.force }); }
      catch (err) { toast(err.message); }
      emit("refresh"); refreshProcs();
    });
    procTimer = setInterval(refreshProcs, 3000);
    refreshProcs();
  },
  unmount() { clearInterval(procTimer); root = null; },
  update(st) {
    if (!root) return;
    setHTML($("#cards", root), st.cards.map(card).join(""));
    setHTML($("#banners", root), banners(st));
    setHTML($("#memPanel", root), memoryPanel(st));
    const local = !isRemote();
    $("#awakePanel", root).classList.toggle("hidden", !local || !st.awake);
    $("#startPanel", root).classList.toggle("hidden", !local);
    $("#procPanel", root).classList.toggle("hidden", !local);
    if (local) {
      if (st.awake) setHTML($("#awakePanel", root), awakePanel(st));
      setHTML($("#startPanel", root), startupPanel(st));
    }
  },
};
