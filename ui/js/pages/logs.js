import { api, $, esc, isRemote, store, on } from "../core.js";

const ALL = ["llama", "ollama", "gateway", "gateway-errors", "hermes-errors", "desktop", "manager"];
const REMOTE = ["llama", "ollama"];
let root = null, name = store.get("log", "llama"), follow = true;

function tabs() {
  const list = isRemote() ? REMOTE : ALL;
  if (!list.includes(name)) name = "llama";
  $("#logTabs", root).innerHTML = list.map((n) => `<button data-log="${n}" class="${n === name ? "sel" : ""}">${esc(n)}</button>`).join("");
}

async function refresh() {
  if (!root) return;
  const el = root, log = name, pre = $("#logText", root);
  try {
    const d = await api(`/api/logs?name=${encodeURIComponent(name)}&lines=800`);
    if (root !== el || name !== log) return;  // another page, machine or log is open now
    const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
    pre.textContent = d.text || `(empty: ${d.path})`;
    $("#logPath", root).textContent = d.path;
    if (follow && atEnd) pre.scrollTop = 1e9;
  } catch (e) { if (root === el && name === log) pre.textContent = e.message; }
}

export default {
  id: "logs", title: "Logs", icon: "logs", scope: "target", interval: 3000,
  subtitle: () => isRemote() ? "llama.cpp and Ollama logs of the linked machine" : "Live logs from every part of the stack",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel">
        <div class="panel-head"><div class="tabs" id="logTabs"></div><div class="spacer"></div>
          <span class="hint mono" id="logPath"></span>
          <label class="switch"><input type="checkbox" id="follow" checked><span class="text">Follow</span></label></div>
        <pre id="logText" style="max-height:calc(100vh - 230px);min-height:300px">Loading…</pre></section>`;
    tabs();
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-log]");
      if (!b) return;
      name = b.dataset.log; store.set("log", name); tabs();
      $("#logText", root).textContent = "Loading…";
      refresh().then(() => { if (root) $("#logText", root).scrollTop = 1e9; });
    });
    $("#follow", el).onchange = (e) => { follow = e.target.checked; };
    refresh().then(() => { if (root) $("#logText", root).scrollTop = 1e9; });
  },
  unmount() { root = null; },
  refresh,
};

on("job-finished", () => { if (root) refresh(); });
