import { api, $, $$, esc, icon, toast, emit, armed, copyBtn, setHTML } from "../core.js";

let root = null, data = null;
let fresh = null;  // {device, code}: the pairing code just made. Only here, and gone when the page closes.

const RIGHTS = [["view", "Look", "See status, models, logs and benchmarks"],
  ["engine", "Engines", "Start and stop engines, edit presets, run benchmarks"],
  ["chat", "Chat", "Use the chat here, once remote chat is on"]];
const ago = (s) => s === null || s === undefined ? "not since Brumesse started" : s < 60 ? "now" : s < 5400 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago";
const rightBoxes = (may, id) => RIGHTS.map(([r, label, hint]) => `<label title="${esc(hint)}"><input type="checkbox" value="${r}"
  ${id ? `data-right="${esc(id)}"` : `name="may"`} ${may.includes(r) ? "checked" : ""} ${r === "view" ? "disabled" : ""}> ${label}</label>`).join("");

function thisMac() {
  return `<div class="panel-head"><h2>This machine</h2><span class="pill">${esc(data.machine)}</span></div>
    <dl class="kv" style="grid-template-columns:110px 1fr">${data.addresses.map((a) => `<dt>${esc(a.kind)}</dt>
      <dd style="flex-direction:column;align-items:flex-start;gap:2px"><div class="btns"><code>${esc(a.host)}</code>${copyBtn(a.host)}</div>
        <small class="faint">${esc(a.note)}</small></dd>`).join("")}</dl>`;
}

function runnerPanel() {
  const r = data.runner, on = data.runner_enabled;
  return `<div class="panel-head"><h2>Let other machines control this one</h2><span class="hint">runner</span><div class="spacer"></div>
      ${on ? (r.listening ? `<span class="pill ok"><span class="dot on"></span>listening on ${esc(r.host === "0.0.0.0" ? "" : r.host)}:${r.port}</span>` : `<span class="pill bad">${esc(r.error || "not listening")}</span>`) : '<span class="pill">off</span>'}</div>
    <div class="btns" style="margin-bottom:12px;align-items:flex-end;flex-wrap:wrap">
      <label class="switch"><input type="checkbox" id="runnerOn" ${on ? "checked" : ""}>
        <span class="text">Answer linked machines<small>Off by default. Only the devices below are answered, over an encrypted link.</small></span></label>
      <div class="spacer"></div>
      <label class="field" style="width:130px" title="An address, lan for this machine's address on the local network, or tailscale for its Tailscale address. Empty: ${esc(data.runner_bind_default)}.">Listen on<input id="runnerBind" class="mono" value="${esc(data.runner_bind)}" placeholder="${esc(data.runner_bind_default)}"></label>
      <label class="field" style="width:96px">Port<input id="runnerPort" type="number" value="${data.runner_port}" min="1024" max="65535"></label></div>
    ${on ? `<dl class="kv">
      <dt>Address to enter</dt><dd><div class="btns" style="flex-wrap:wrap">${(r.host && r.host !== "0.0.0.0" ? [r.host] : data.addresses.map((a) => a.host)).map((h) => `<code>${esc(h)}:${data.runner_port}</code>`).join("")}</div></dd>
    </dl>
    <div class="hint" style="margin-top:12px">macOS may ask whether Python can accept incoming connections: allow it.</div>` : ""}`;
}

function devicesPanel() {
  const row = (d) => `<tr><td><b>${esc(d.name)}</b><div class="faint">${d.shared ? "linked before 2.7, all with one key" : "added " + esc(d.added || "")}</div></td>
    <td>${d.shared ? '<span class="hint">Look, Engines</span>' : `<div class="checks">${rightBoxes(d.may, d.id)}</div>`}</td>
    <td class="hint">${esc(ago(d.seen_ago))}${d.addr ? `<div class="faint">${esc(d.addr)}</div>` : ""}</td>
    <td><div class="btns" style="justify-content:flex-end"><button class="btn small danger" data-revoke="${esc(d.id)}">Revoke</button></div></td></tr>`;
  return `<div class="panel-head"><h2>Devices that may control this one</h2><span class="hint">each has its own key</span></div>
    ${data.devices.length ? `<div class="table-wrap" style="margin-bottom:14px"><table><thead><tr><th>Device</th><th>May use</th><th>Last seen</th><th></th></tr></thead>
      <tbody>${data.devices.map(row).join("")}</tbody></table></div>` : '<div class="hint" style="margin-bottom:12px">No device yet.</div>'}
    ${data.runner_enabled ? "" : '<div class="hint" style="margin-bottom:12px">None of them gets an answer while “Answer linked machines” is off.</div>'}
    ${fresh ? `<div class="notice" style="margin-bottom:14px">${icon("key")}<div style="min-width:0"><b>Pairing code for ${esc(fresh.device.name)}</b>
      <div style="margin:6px 0"><code style="overflow-wrap:anywhere">${esc(fresh.code)}</code></div>
      <div class="btns">${copyBtn(fresh.code, " Copy")}<button class="btn small ghost" id="codeDone">Done</button></div>
      <div class="hint" style="margin-top:6px">On ${esc(fresh.device.name)}: Devices → Control another machine. Enter this machine's address and this code.
        It works like a password, and it isn't shown again.</div></div></div>` : ""}`;
}

const addForm = `<form class="fields" id="deviceForm">
    <label class="field">Name of the new device <input name="name" placeholder="Air" maxlength="40"></label>
    <div class="field">It may use <div class="checks" style="min-height:28px;align-items:center">${rightBoxes(["view", "engine"])}</div></div>
    <div class="field" style="justify-content:flex-end"><button class="btn primary" id="deviceAdd">${icon("plus")}Add a device</button></div>
  </form>`;

function permissions() {
  const li = (a) => `<li>${esc(a.label)}</li>`;
  return `<div class="panel-head"><h2>What a linked machine can do here</h2><span class="hint">with the Engines right</span></div>
    <div class="row">
      <div><h3 style="color:var(--ok);margin-bottom:6px">${icon("check")} Allowed</h3><ul class="hint" style="margin:0;padding-left:18px;columns:2">${data.remote_actions.map(li).join("")}
        <li>Create, edit and delete llama.cpp presets</li><li>Benchmarks, model lists, llama and Ollama logs</li></ul></div>
      <div><h3 style="color:var(--bad);margin-bottom:6px">${icon("lock")} Only on this machine</h3><ul class="hint" style="margin:0;padding-left:18px;columns:2">${data.local_actions.map(li).join("")}
        <li>Settings (Ollama, Hermes, GPU, startup)</li><li>Killing processes</li><li>Linking devices and their rights</li><li>Client setup</li></ul></div>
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
    <form class="fields" id="linkForm">
      <label class="field">Address of the other machine <input name="url" placeholder="100.x.y.z (Tailscale) or name.local" class="mono"></label>
      <label class="field">Pairing code <input name="code" type="password" autocomplete="off" placeholder="from its Devices page: Add a device"></label>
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
  setHTML($("#devicesList", root), devicesPanel());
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
      <section class="glass panel"><div id="devicesList"></div>${addForm}</section>
      <section class="glass panel" id="linksPanel"></section>
      <section class="glass panel" id="permPanel"></section>`;
    el.addEventListener("change", async (e) => {
      const id = e.target.dataset && e.target.dataset.right;
      if (id) {
        const may = $$(`[data-right="${CSS.escape(id)}"]`, el).filter((b) => b.checked).map((b) => b.value);
        try { await api("/api/devices/rights", { id, may }, { local: true }); }
        catch (err) { toast(err.message); e.target.checked = !e.target.checked; }
        return refresh();
      }
      if (["runnerOn", "runnerPort", "runnerBind"].includes(e.target.id)) {
        try { await saveRunner($("#runnerOn", el).checked, $("#runnerPort", el).value, $("#runnerBind", el).value.trim()); } catch (err) { toast(err.message); }
      }
    });
    el.addEventListener("click", async (e) => {
      if (e.target.closest("#deviceAdd")) {
        const f = $("#deviceForm", el);
        try {
          const made = await api("/api/devices/add", { name: f.name.value, may: $$('[name="may"]', f).filter((b) => b.checked).map((b) => b.value) }, { local: true });
          if (root === el) fresh = made;  // the page was left meanwhile: don't show the code on the next visit
          f.reset();
        } catch (err) { toast(err.message); }
        return refresh();
      }
      if (e.target.closest("#codeDone")) { fresh = null; return refresh(); }
      const rv = e.target.closest("[data-revoke]");
      if (rv) {
        if (!armed(rv, "Confirm revoke")) return;
        if (fresh && fresh.device.id === rv.dataset.revoke) fresh = null;
        await api("/api/devices/revoke", { id: rv.dataset.revoke }, { local: true }).catch((err) => toast(err.message));
        return refresh();
      }
      if (e.target.closest("#linkAdd")) {
        const f = $("#linkForm", el);
        try {
          const r = await api("/api/devices/link", { url: f.url.value, code: f.code.value, name: f.name.value }, { local: true });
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
  unmount() { root = null; fresh = null; },
  refresh,
};
