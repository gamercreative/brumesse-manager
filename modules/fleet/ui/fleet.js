import { api, $, esc, setHTML } from "../core.js";

let root = null;

function pill(ok, text) {
  return ok ? `<span class="pill ok"><span class="dot on"></span>${esc(text)}</span>`
    : `<span class="pill bad">${esc(text)}</span>`;
}

function table(rows) {
  return `<div class="table-wrap"><table><thead><tr><th>Mac</th><th>Address</th><th>Reachability</th><th>Engine</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td><b>${esc(r.link.name)}</b><div class="faint">linked ${esc(r.link.added || "")}</div></td>
      <td><code>${esc(r.link.url)}</code></td>
      <td>${pill(r.reachable, r.reachable ? "reachable" : "unreachable")}</td>
      <td>${r.reachable ? esc(r.engine) : `<span class="hint">${esc(r.error || "offline")}</span>`}</td></tr>`).join("")}
    </tbody></table></div>`;
}

async function refresh() {
  if (!root) return;
  let st;
  try { st = await api("/api/status", undefined, { local: true }); }
  catch (e) { setHTML($("#fleetPanel", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  const links = st.links || [];
  if (!links.length) {
    setHTML($("#fleetPanel", root), '<div class="empty">No linked Macs yet. Add one from the Devices page.</div>');
    return;
  }
  const rows = await Promise.all(links.map(async (link) => {
    try {
      const s = await api("/api/link/" + encodeURIComponent(link.id) + "/api/status", undefined, { local: true });
      const engines = [];
      if (s.llama && s.llama.running) engines.push("llama.cpp");
      if (s.loaded && s.loaded.length) engines.push("Ollama");
      return { link, reachable: true, engine: engines.join(" + ") || "no engine", error: null };
    } catch (e) {
      return { link, reachable: false, engine: null, error: e.message };
    }
  }));
  const up = rows.filter((r) => r.reachable).length;
  setHTML($("#fleetPanel", root),
    `<div class="panel-head"><h2>Fleet</h2><span class="pill">${up}/${rows.length} reachable</span>
      <span class="hint" style="margin-left:8px">read-only — control each Mac from Devices</span></div>
      ${table(rows)}`);
}

export default {
  id: "fleet", title: "Fleet", icon: "devices", scope: "local", interval: 10000,
  subtitle: () => "A read-only look at every linked Mac",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel" id="fleetPanel"><div class="empty">Loading…</div></section>`;
    refresh();
  },
  unmount() { root = null; },
  refresh,
};