// App shell: sidebar, device switcher, page router, polling, activity panel.
// The sidebar comes from the controlled machine's manifest (GET /api/manifest): its own pages
// drawn by the generic panel renderers, plus the custom pages whose JS ships with this window.
import { state, api, emit, on, $, $$, esc, icon, act, doAct, copyText, armed, toast, store, isRemote, targetName, actionBtn, tellApp } from "./core.js";
import { chatNews, waitingCount } from "./lib/attention.js";
import { makePage, UPDATE_NOTE } from "./panels/page.js";
import overview from "./pages/overview.js";
import llama from "./pages/llama.js";
import models from "./pages/models.js";
import bench from "./pages/bench.js";
import fans from "./pages/fans.js";
import clients from "./pages/clients.js";
import devices from "./pages/devices.js";
import logs from "./pages/logs.js";
import chat from "./pages/chat.js";

const CUSTOM = { chat, llama, models, bench, fans, clients, devices, logs };
// A linked machine without a manifest (Brumesse before 2.5) gets the fixed pages it always had.
const LEGACY = [overview, llama, models, bench, fans, logs];
const ORDER = { overview: 10, chat: 15, llama: 20, models: 30, bench: 40, fans: 50, clients: 60, devices: 70, settings: 80, logs: 90 };
const PAGE_ID = /^[a-z][a-z0-9_-]{0,31}$/;

const manifests = {};  // "local" or link id -> manifest, or null for a machine that has none
const loading = {};    // the same, while the request is out
const versions = {};   // the Brumesse version each machine reported: a new one means a new manifest
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let switching = false;  // switchTarget shows the page itself
let PAGES = [];
const native = new URLSearchParams(location.search).get("shell") === "glass";
if (native) document.body.classList.add("native");

let page = null, pageTimer = null, lastFinished = null, remoteError = null, activityOpen = false;

// A custom page this window doesn't know (sent by a newer machine) says so instead of breaking.
const unknownPage = (d) => ({ id: d.id, title: String(d.title || d.id), icon: d.icon, scope: "target",
  mount(el) { el.innerHTML = UPDATE_NOTE(`The ${d.title || d.id} page`); } });

// New files on disk, old server still running (Brumesse was updated but not restarted).
const restartPage = { id: "settings", title: "Settings", icon: "sliders", scope: "local",
  mount(el) { el.innerHTML = `<div class="notice warn">${icon("alert")}<div>Brumesse was updated, but the old version is still running.
    Quit and reopen Brumesse (on Linux: systemctl --user restart brumesse) to finish the update.</div></div>`; } };

function pagesFrom(m, scopes) {
  return m.pages.filter((d) => d && PAGE_ID.test(d.id) && scopes.includes(d.scope === "local" ? "local" : "target"))
    .map((d) => {
      const pg = d.custom ? CUSTOM[d.id] || unknownPage(d) : makePage(d, d.scope === "local" ? "local" : "target");
      pg.order = Number(d.order) || ORDER[d.id] || 100;
      return pg;
    });
}

// This machine's manifest gives the pages about this machine (Clients, Devices); the controlled
// machine's gives the rest. Without one, the controlled machine gets LEGACY and Settings stays local.
function computePages() {
  const local = manifests.local, target = manifests[state.target];
  let list;
  if (local === undefined) list = [...LEGACY, CUSTOM.clients, CUSTOM.devices];  // until it answers
  else if (local === null) list = [...LEGACY, CUSTOM.clients, CUSTOM.devices, restartPage];
  else if (!isRemote()) list = pagesFrom(local, ["local", "target"]);
  else if (target) list = [...pagesFrom(target, ["target"]), ...pagesFrom(local, ["local"])];
  else {
    const settings = local.pages.filter((d) => d.id === "settings").map((d) => Object.assign(makePage(d, "local"), { order: 80 }));
    list = [...LEGACY, ...pagesFrom(local, ["local"]), ...settings];
  }
  list.forEach((p) => { if (!p.order) p.order = ORDER[p.id] || 100; });
  return list.sort((a, b) => a.order - b.order);
}

const valid = (m) => m && typeof m === "object" && Number(m.api) >= 1 && Array.isArray(m.pages);

// Fetches a machine's manifest once, then rebuilds the sidebar if it changed. A 404 means an older
// Brumesse (null: fixed pages); any other failure leaves it unknown, and pollStatus asks again
// once the machine answers. A machine that is off can take the link's whole timeout to fail, so
// callers wait for this only briefly (see settle).
function loadManifest(id) {
  if (manifests[id] !== undefined) return Promise.resolve();
  if (!loading[id]) {
    loading[id] = api("/api/manifest", undefined, { local: id === "local" })
      .then((m) => { manifests[id] = valid(m) ? m : null; },
        (e) => { if (e.status === 404 || e.status === 403) manifests[id] = null; })
      .finally(() => {
        delete loading[id];
        if (!switching && (id === "local" || id === state.target) && rebuild() && page) reshow();
      });
  }
  return loading[id];
}

const settle = (ids) => Promise.race([Promise.all(ids.map(loadManifest)), sleep(1500)]);

function rebuild() {
  const next = computePages();
  const sig = (l) => l.map((p) => p.id + ":" + (p.panels ? p.panels.map((x) => x.id + "/" + x.type).join(",") : "")).join("|");
  if (PAGES.length && sig(next) === sig(PAGES)) return false;
  PAGES = next;
  buildNav();
  return true;
}

// Show the current page again from the new list (same id if it still exists).
const reshow = () => showPage(page && PAGES.some((p) => p.id === page.id) ? page.id : "overview");

function buildNav() {
  $("#nav").innerHTML = PAGES.map((p) => `<button data-page="${esc(p.id)}">${icon(p.icon)}<span>${esc(p.title)}</span>
    ${p.scope === "local" ? '<span class="tag">this machine</span>' : ""}</button>`).join("");
}

function renderDevices() {
  const opts = [{ id: "local", name: "This machine" }, ...state.links];
  $("#deviceSeg").innerHTML = opts.map((o) => `<button data-target="${esc(o.id)}" class="${o.id === state.target ? "sel" : ""}"
    title="${esc(o.id === "local" ? "Control this machine" : "Control " + o.name + " (" + (o.url || "") + ")")}">
    <span class="dot ${o.id === state.target ? (o.id !== "local" && remoteError ? "bad" : "on") : ""}"></span>${esc(o.name)}</button>`).join("");
  $(".devices-switch").classList.toggle("hidden", state.links.length === 0);
}

function statusFor(p) { return p && p.scope === "local" ? state.local : state.status; }

// A page with `needs` shows only when the controlled machine lists that feature. A machine that
// sends no feature list (Brumesse before 2.4) gets every page, as before.
const hasFeature = (st, f) => !f || !st || !st.features || st.features.includes(f);

function renderChrome() {
  const st = state.status;
  for (const b of $$("#nav [data-page]")) {
    const p = PAGES.find((x) => x.id === b.dataset.page);
    b.classList.toggle("hidden", !hasFeature(statusFor(p), p.needs));
  }
  if (page && !hasFeature(statusFor(page), page.needs)) return showPage("overview");
  const title = page ? page.title : "";
  $("#pageTitle").textContent = title;
  const sub = page && page.subtitle ? page.subtitle(statusFor(page)) : "";
  $("#pageSub").innerHTML = remoteError && page.scope !== "local"
    ? `<span style="color:var(--bad)">Can't reach ${esc(targetName())}: ${esc(remoteError)}</span>`
    : esc(sub || (st ? (isRemote() ? `Controlling ${st.machine} over the network` : st.machine) : "Connecting…"));
  $("#topActions").innerHTML = isRemote()
    ? `<span class="pill accent">${icon("link")} ${esc(targetName())}</span><button class="btn" data-target="local">Back to this machine</button>`
    : (st ? actionBtn("up", "Start all", "primary", "play") + actionBtn("down", "Stop all", "", "stop") : "");
  const l = state.local;
  if (l) {
    const m = l.mac || {};
    $("#sideFoot").innerHTML = `<b>${esc(l.machine)}</b><br>${esc([m.cpu || m.chip, m.ram_gb ? m.ram_gb + " GB" : "", m.os || (m.macos ? "macOS " + m.macos : "")].filter(Boolean).join(" · "))}
      <br><span class="faint">Brumesse ${esc(l.version)}${l.runner && l.runner.listening ? " · runner on :" + l.runner.port : ""}</span>`;
    $("#brandSub").textContent = isRemote() ? "controlling " + targetName() : "local models";
  }
}

function renderActivity() {
  const st = state.status;
  if (!st) return;
  const j = st.job;
  const lead = j.running ? '<div class="spinner"></div>' : j.name ? `<span class="dot ${j.ok ? "on" : "bad"}"></span>` : `<span class="dot"></span>`;
  $("#activityBar").innerHTML = `${lead}<div class="title">${j.name ? esc(j.name) + (j.running ? "…" : j.ok ? " · done" : " · failed") : "Nothing running"}</div>
    <span class="faint">${isRemote() ? esc(targetName()) : ""}</span>${icon(activityOpen ? "x" : "logs")}`;
  $("#activityLog").textContent = j.lines.join("\n") || "No output yet.";
  $("#activityLog").scrollTop = 1e9;
  $("#activityHist").innerHTML = (j.history || []).slice().reverse().slice(0, 8)
    .map((h) => `<span class="pill ${h.ok ? "" : "bad"}">${esc(h.time)} ${esc(h.name)}</span>`).join("");
  $("#activity").classList.toggle("open", activityOpen);
  if (j.running && !j.lines.length) activityOpen = activityOpen || false;
}

const seenTurns = {};  // "local" or link id -> the chat turns at its last status
let lastBadge = null;

// Tells the Mac app what waits for you on the machine whose status just came in.
function report(id, st) {
  const { seen, notes } = chatNews(seenTurns[id] || null, st.chat_turns);
  seenTurns[id] = seen;
  const badge = waitingCount(state.local) + (isRemote() ? waitingCount(state.status, true) : 0);
  const news = document.hasFocus() ? [] : notes;  // you are looking at it already
  if (badge === lastBadge && !news.length) return;
  lastBadge = badge;
  tellApp({ badge, notes: news });
}

async function pollStatus() {
  const target = state.target;
  try {
    const st = await api("/api/status");
    if (target !== state.target) return;  // switched while this was out: it's the other machine's
    state.status = st;
    remoteError = null;
  } catch (e) {
    if (e.message === "bad token") return location.reload();
    if (target !== state.target) return;
    if (isRemote()) { remoteError = e.message; }
    else { $("#pageSub").textContent = "Lost connection to the manager: " + e.message; return; }
  }
  if (!isRemote()) { state.local = state.status; state.links = state.local.links || []; }
  if (!remoteError) report(target, state.status);
  const v = state.status && state.status.version;
  if (v && versions[state.target] && versions[state.target] !== v) delete manifests[state.target];
  if (v) versions[state.target] = v;
  if (manifests.local === undefined) loadManifest("local");
  if (manifests[state.target] === undefined && !remoteError) loadManifest(state.target);
  renderDevices(); renderChrome(); renderActivity();
  if (page && page.update && statusFor(page)) page.update(statusFor(page));
  const j = state.status && state.status.job;
  if (j && j.finished && j.finished !== lastFinished) {
    const first = lastFinished === null;
    lastFinished = j.finished;
    if (!first) emit("job-finished", j);
    if (!first && j.ok === false) { activityOpen = true; renderActivity(); }
  }
}

async function pollLocal() {
  if (!isRemote()) return;
  try { state.local = await api("/api/status", undefined, { local: true }); state.links = state.local.links || []; renderDevices(); report("local", state.local); }
  catch (e) { /* the remote poll reports problems */ }
}

function showPage(id) {
  const next = PAGES.find((p) => p.id === id) || PAGES[0];
  if (page && page.unmount) page.unmount();
  clearInterval(pageTimer);
  page = next;
  state.page = page.id;
  store.set("page", page.id);
  if (location.hash !== "#" + page.id) history.replaceState(null, "", "#" + page.id);
  $$("#nav [data-page]").forEach((b) => b.classList.toggle("sel", b.dataset.page === page.id));
  // A new element for every page, so the last page's listeners go away with the old one. With one element
  // for all, a page opened twice ran each click twice, and one click got past "click again to confirm".
  const view = $("#view").cloneNode(false);
  view.inert = false;  // see switchTarget
  $("#view").replaceWith(view);
  page.mount(view);
  renderChrome();
  if (page.update && statusFor(page)) page.update(statusFor(page));
  if (page.refresh) { page.refresh(); if (page.interval) pageTimer = setInterval(() => page.refresh(), page.interval); }
}

async function switchTarget(id) {
  if (id === state.target) return;
  state.target = id;
  store.set("target", id);
  state.status = isRemote() ? null : state.local;
  delete manifests[id];  // it may have been updated or restarted since: one small request
  switching = true;
  $("#view").inert = true;  // it still shows the last machine, but a click would already reach the new one
  await settle([id]);
  switching = false;
  if (id !== state.target) return;  // switched again while this one loaded
  rebuild();
  remoteError = null;
  lastFinished = null;
  renderDevices();
  // stay on the same page when the other machine has it too; pages about this machine
  // (Clients, Devices) don't follow the switch
  showPage(page && PAGES.some((p) => p.id === page.id) && (page.scope !== "local" || !isRemote()) ? page.id : "overview");
  pollStatus();
}

document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-target]");
  if (t) return switchTarget(t.dataset.target);
  const pg = e.target.closest("[data-page]");
  if (pg) return showPage(pg.dataset.page);
  const a = e.target.closest("[data-action]");
  if (a && !a.disabled) {
    if (a.dataset.confirm && !armed(a, a.dataset.confirm)) return;
    return act(a.dataset.action);
  }
  const d = e.target.closest("[data-do]");
  if (d && !d.disabled) {
    if (d.dataset.confirm && !armed(d, d.dataset.confirm)) return;
    return doAct(d.dataset.do, d.dataset.arg);
  }
  const c = e.target.closest("[data-copy]");
  if (c) return copyText(c.dataset.copy, c);
  if (e.target.closest("#activityBar")) { activityOpen = !activityOpen; renderActivity(); }
});

// A form only groups fields, and its buttons do the work. Submitting one would reload the window and put
// what was typed, such as a pairing key, into the address.
document.addEventListener("submit", (e) => e.preventDefault());

on("refresh", () => pollStatus());
on("goto", (id) => showPage(id));

(async () => {
  state.target = store.get("target", "local");
  try { state.local = await api("/api/status", undefined, { local: true }); state.links = state.local.links || []; } catch (e) { /* retried below */ }
  if (isRemote() && !state.links.some((l) => l.id === state.target)) state.target = "local";
  await settle(isRemote() ? ["local", state.target] : ["local"]);
  rebuild();
  showPage((location.hash || "#" + store.get("page", "overview")).slice(1));
  renderDevices();
  pollStatus();
})();
setInterval(pollStatus, 2000);
setInterval(pollLocal, 5000);
// A notification opens the page it is about.
window.openPage = (id) => showPage(id);
// The app's menu-bar items call act('start:llama') and friends: always on this machine.
window.act = async (name) => {
  try { await api("/api/action", { name }, { local: true }); } catch (e) { toast(e.message); }
  emit("refresh");
};
