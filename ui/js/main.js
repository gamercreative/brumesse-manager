// App shell: sidebar, device switcher, page router, polling, activity panel.
import { state, api, emit, on, $, $$, esc, icon, act, doAct, copyText, armed, toast, store, isRemote, targetName, actionBtn } from "./core.js";
import overview from "./pages/overview.js";
import llama from "./pages/llama.js";
import models from "./pages/models.js";
import bench from "./pages/bench.js";
import fans from "./pages/fans.js";
import clients from "./pages/clients.js";
import devices from "./pages/devices.js";
import settings from "./pages/settings.js";
import logs from "./pages/logs.js";

const PAGES = [overview, llama, models, bench, fans, clients, devices, settings, logs];
const native = new URLSearchParams(location.search).get("shell") === "glass";
if (native) document.body.classList.add("native");

let page = null, pageTimer = null, lastFinished = null, remoteError = null, activityOpen = false;

function buildNav() {
  $("#nav").innerHTML = PAGES.map((p) => `<button data-page="${p.id}">${icon(p.icon)}<span>${esc(p.title)}</span>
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

async function pollStatus() {
  try {
    state.status = await api("/api/status");
    remoteError = null;
  } catch (e) {
    if (e.message === "bad token") return location.reload();
    if (isRemote()) { remoteError = e.message; }
    else { $("#pageSub").textContent = "Lost connection to the manager: " + e.message; return; }
  }
  if (!isRemote()) { state.local = state.status; state.links = state.local.links || []; }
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
  try { state.local = await api("/api/status", undefined, { local: true }); state.links = state.local.links || []; renderDevices(); }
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
  const view = $("#view");
  view.innerHTML = "";
  view.scrollTop = 0;
  page.mount(view);
  renderChrome();
  if (page.update && statusFor(page)) page.update(statusFor(page));
  if (page.refresh) { page.refresh(); if (page.interval) pageTimer = setInterval(() => page.refresh(), page.interval); }
}

function switchTarget(id) {
  if (id === state.target) return;
  state.target = id;
  store.set("target", id);
  state.status = isRemote() ? null : state.local;
  remoteError = null;
  lastFinished = null;
  renderDevices();
  // pages about this machine only (Clients, Devices, Settings) don't change with the target
  showPage(page && (page.scope !== "local" || !isRemote()) ? page.id : "overview");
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

on("refresh", () => pollStatus());
on("goto", (id) => showPage(id));

buildNav();
state.target = store.get("target", "local");
showPage((location.hash || "#" + store.get("page", "overview")).slice(1));
(async () => {
  try { state.local = await api("/api/status", undefined, { local: true }); state.links = state.local.links || []; } catch (e) { /* retried below */ }
  if (isRemote() && !state.links.some((l) => l.id === state.target)) state.target = "local";
  renderDevices();
  pollStatus();
})();
setInterval(pollStatus, 2000);
setInterval(pollLocal, 5000);
// The app's menu-bar items call act('start:llama') and friends: always on this machine.
window.act = async (name) => {
  try { await api("/api/action", { name }, { local: true }); } catch (e) { toast(e.message); }
  emit("refresh");
};
