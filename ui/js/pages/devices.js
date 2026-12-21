import { api, $, esc, icon, toast, emit, armed, copyBtn, setHTML } from "../core.js";

let root = null, data = null, reveal = false;

function thisMac() {
  return `<div class="panel-head"><h2>This machine</h2><span class="pill">${esc(data.machine)}</span></div>
    <dl class="kv" style="grid-template-columns:110px 1fr">${data.addresses.map((a) => `<dt>${esc(a.kind)}</dt>
      <dd style="flex-direction:column;align-items:flex-start;gap:2px"><div class="btns"><code>${esc(a.host)}</code>${copyBtn(a.host)}</div>
        <small class="faint">${esc(a.note)}</small></dd>`).join("")}</dl>`;
}

function runnerPanel() {
  const r = data.runner, on = data.runner_enabled;
  const key = data.key || "";
  return `<div class="panel-head"><h2>Let other machines control this one</h2><span class="hint">runner</span><div class="spacer"></div>
      ${on ? (r.listening ? `<span class="pill ok"><span class="dot on"></span>listening on ${esc(r.host === "0.0.0.0" ? "" : r.host)}:${r.port}</span>` : `<span class="pill bad">${esc(r.error || "not listening")}</span>`) : '<span class="pill">off</span>'}</div>
    <div class="btns" style="margin-bottom:12px;align-items:flex-end;flex-wrap:wrap">
      <label class="switch"><input type="checkbox" id="runnerOn" ${on ? "checked" : ""}>
        <span class="text">Answer linked machines<small>Off by default. Only requests with the pairing key are answered.</small></span></label>
      <div class="spacer"></div>
      <label class="field" style="width:130px" title="An address, lan for this machine's address on the local network, or tailscale for its Tailscale address. Empty: ${esc(data.runner_bind_default)}.">Listen on<input id="runnerBind" class="mono" value="${esc(data.runner_bind)}" placeholder="${esc(data.runner_bind_default)}"></label>
      <label class="field" style="width:96px">Port<input id="runnerPort" type="number" value="${data.runner_port}" min="1024" max="65535"></label></div>
    ${on ? `<dl class="kv">
      <dt>Pairing key</dt><dd><code style="flex:1">${reveal ? esc(key) : "•".repeat(16)}</code>
        <button class="btn small ghost" id="keyReveal">${reveal ? "Hide" : "Show"}</button>${copyBtn(key, " Copy")}
        <button class="btn small danger" id="keyNew">New key</button></dd>
      <dt>Address to enter</dt><dd><div class="btns">${(r.host && r.host !== "0.0.0.0" ? [r.host] : data.addresses.map((a) => a.host)).map((h) => `<code>${esc(h)}:${data.runner_port}</code>`).join("")}</div></dd>
      <dt>Recently connected</dt><dd>${r.clients.length ? r.clients.map((c) => `<span class="pill">${esc(c.name)} · ${c.seen_ago < 60 ? "now" : Math.round(c.seen_ago / 60) + " min ago"}</span>`).join(" ") : '<span class="faint">nobody yet</span>'}</dd>
    </dl>
    <div class="notice" style="margin-top:12px">${icon("info")}<div>On the other machine: Devices → Control another machine, enter one of the addresses above and this key.
      macOS may ask whether Python can accept incoming connections: allow it. Over Tailscale the traffic is encrypted; on Wi-Fi it is plain HTTP, so use this on networks you trust.</div></div>` : ""}`;
}

function permissions() {
  const li = (a) => `<li>${esc(a.label)}</li>`;
  return `<div class="panel-head"><h2>What a linked machine can do here</h2></div>
    <div class="row">
      <div><h3 style="color:var(--ok);margin-bottom:6px">${icon("check")} Allowed</h3><ul class="hint" style="margin:0;padding-left:18px;columns:2">${data.remote_actions.map(li).join("")}
        <li>Create, edit and delete llama.cpp presets</li><li>Benchmarks, model lists, llama and Ollama logs</li></ul></div>
      <div><h3 style="color:var(--bad);margin-bottom:6px">${icon("lock")} Only on this machine</h3><ul class="hint" style="margin:0;padding-left:18px;columns:2">${data.local_actions.map(li).join("")}
        <li>Settings (Ollama, Hermes, GPU, startup)</li><li>Killing processes</li><li>Linking and pairing keys</li><li>Client setup</li></ul></div>
    </div>`;
}

function linksPanel() {
  return `<div class="panel-head"><h2>Control another machine</h2><span class="hint">configurator</span></div>
    ${data.links.length ? `<div class="table-wrap" style="margin-bottom:14px"><table><thead><tr><th>Machine</th><th>Address</th><th>Status</th><th></th></tr></thead><tbody>
      ${data.links.map((l) => `<tr><td><b>${esc(l.name)}</b><div class="faint">linked ${esc(l.added || "")}</div></td><td><code>${esc(l.url)}</code></td>
        <td data-link-status="${esc(l.id)}" class="hint">–</td>
        <td><div class="btns"><button class="btn small primary" data-target="${esc(l.id)}">${icon("link")}Control</button>
          <button class="btn small" data-link-test="${esc(l.id)}">Test</button>
          <button class="btn small danger" data-unlink="${esc(l.id)}">Remove</button></div></td></tr>`).join("")}</tbody></table></div>` : ""}
    <form class="fields" id="linkForm" onsubmit="return false">
      <label class="field">Address of the other machine <input name="url" placeholder="100.x.y.z (Tailscale) or name.local" class="mono"></label>
      <label class="field">Its pairing key <input name="key" type="password" placeholder="from its Devices page"></label>
      <label class="field">Name (optional) <input name="name" placeholder="Pro"></label>
      <div class="field" style="justify-content:flex-end"><button class="btn primary" id="linkAdd">${icon("plus")}Link</button></div>
    </form>
    <div class="hint" style="margin-top:8px">The window then shows a switch in the sidebar. A linked machine's engines, presets and models can be controlled from here;
      its system settings stay on that machine.</div>`;
}

async function refresh() {
  if (!root) return;
  try { data = await api("/api/devices", undefined, { local: true }); }
  catch (e) { if (root) setHTML($("#macPanel", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (!root) return;  // the page was left while this loaded
  setHTML($("#macPanel", root), thisMac());
  setHTML($("#runnerPanel", root), runnerPanel());
  setHTML($("#permPanel", root), permissions());
  setHTML($("#linksPanel", root), linksPanel());
}

async function saveRunner(enabled, port, bind) {
  const st = await api("/api/status", undefined, { local: true });
  await api("/api/settings", { settings: Object.assign({}, st.settings, { runner_enabled: enabled, runner_port: Number(port) || 8766, runner_bind: bind }) }, { local: true });
  emit("refresh");
  refresh();
}

export default {
  id: "devices", title: "Devices", icon: "devices", scope: "local", interval: 8000,
  subtitle: () => "Link your machines: one runs the models, another controls it",
  mount(el) {
    root = el;
    el.innerHTML = `<div class="row"><section class="glass panel" id="macPanel"><div class="empty">Loading…</div></section>
        <section class="glass panel" id="runnerPanel"></section></div>
      <section class="glass panel" id="linksPanel"></section>
      <section class="glass panel" id="permPanel"></section>`;
    el.addEventListener("change", async (e) => {
      if (["runnerOn", "runnerPort", "runnerBind"].includes(e.target.id)) {
        try { await saveRunner($("#runnerOn", el).checked, $("#runnerPort", el).value, $("#runnerBind", el).value.trim()); } catch (err) { toast(err.message); }
      }
    });
    el.addEventListener("click", async (e) => {
      if (e.target.closest("#keyReveal")) { reveal = !reveal; return refresh(); }
      const nk = e.target.closest("#keyNew");
      if (nk) {
        if (!armed(nk, "Linked machines must re-pair: confirm")) return;
        await api("/api/devices/key/new", {}, { local: true }).catch((err) => toast(err.message));
        reveal = true; return refresh();
      }
      if (e.target.closest("#linkAdd")) {
        const f = $("#linkForm", el);
        try {
          const r = await api("/api/devices/link", { url: f.url.value, key: f.key.value, name: f.name.value }, { local: true });
          toast(`Linked ${r.machine} (${r.ms} ms).`, "ok");
          f.reset(); emit("refresh"); refresh();
        } catch (err) { toast(err.message); }
        return;
      }
      const t = e.target.closest("[data-link-test]");
      if (t) {
        const cell = $(`[data-link-status="${CSS.escape(t.dataset.linkTest)}"]`, el);
        cell.textContent = "Testing…";
        try { const r = await api("/api/devices/test", { id: t.dataset.linkTest }, { local: true });
          cell.innerHTML = `<span style="color:var(--ok)">${esc(r.machine)} · v${esc(r.version)} · ${r.ms} ms</span>`; }
        catch (err) { cell.innerHTML = `<span style="color:var(--bad)">${esc(err.message)}</span>`; }
        return;
      }
      const u = e.target.closest("[data-unlink]");
      if (u) {
        if (!armed(u, "Confirm remove")) return;
        await api("/api/devices/unlink", { id: u.dataset.unlink }, { local: true }).catch((err) => toast(err.message));
        emit("refresh"); refresh();
      }
    });
  },
  unmount() { root = null; },
  refresh,
};
