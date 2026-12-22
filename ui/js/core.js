// Shared state and helpers for every page.

export const TOKEN = document.querySelector('meta[name="hm-token"]').content;

export const state = {
  status: null,        // status of the machine being controlled (this machine or a linked one)
  local: null,         // status of this machine (for local-only pages)
  target: "local",     // "local" or a link id
  links: [],
  page: "overview",
};

export const bus = new EventTarget();
export const emit = (name, detail) => bus.dispatchEvent(new CustomEvent(name, { detail }));
// on(name, fn) returns a function that removes the listener again.
export const on = (name, fn) => {
  const h = (e) => fn(e.detail);
  bus.addEventListener(name, h);
  return () => bus.removeEventListener(name, h);
};

export const isRemote = () => state.target !== "local";
export const targetName = () => isRemote() ? (state.links.find((l) => l.id === state.target) || {}).name || "linked machine" : "this machine";

// api(path)            -> the machine being controlled (through this machine's manager when it's a linked one)
// api(path, body, {local: true}) -> always this machine
export async function api(path, body, opts = {}) {
  const prefix = !opts.local && isRemote() ? `/api/link/${encodeURIComponent(state.target)}` : "";
  const init = { headers: { "X-Token": TOKEN, "Content-Type": "application/json" } };
  if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); }
  const r = await fetch(prefix + path, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(data.error || r.statusText);
    err.status = r.status; err.unreachable = !!data.unreachable;
    throw err;
  }
  return data;
}

export const $ = (sel, root = document) => root.querySelector(sel);
// Only touch the DOM when the markup changed, so a refresh never swallows a click in progress.
export function setHTML(node, html) {
  if (node && node._html !== html) { node.innerHTML = html; node._html = html; }
}
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const gb = (mb) => (mb / 1024).toFixed(1) + " GB";
export const k = (n) => n ? (n >= 1024 ? Math.round(n / 1024) + "k" : String(n)) : "?";
export const busy = () => !!(state.status && state.status.job && state.status.job.running);
export const can = (action) => !!(state.status && state.status.caps && state.status.caps.includes(action));

const P = (d) => `<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
export const ICONS = {
  grid: P('<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>'),
  chip: P('<rect x="6" y="6" width="12" height="12" rx="2.5"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 2.5v3M15 2.5v3M9 18.5v3M15 18.5v3M2.5 9h3M2.5 15h3M18.5 9h3M18.5 15h3"/>'),
  cube: P('<path d="M12 2.8l8 4.4v9.6l-8 4.4-8-4.4V7.2z"/><path d="M12 12l8-4.6M12 12v9M12 12L4 7.4"/>'),
  ollama: P('<rect x="3.5" y="4" width="17" height="6.5" rx="2"/><rect x="3.5" y="13.5" width="17" height="6.5" rx="2"/><path d="M7.5 7.25h.01M7.5 16.75h.01"/>'),
  gateway: P('<circle cx="12" cy="12" r="2"/><path d="M8.5 15.5a5 5 0 0 1 0-7M15.5 8.5a5 5 0 0 1 0 7M5.6 18.4a9 9 0 0 1 0-12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>'),
  window: P('<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M3 9h18M6.5 6.8h.01M9 6.8h.01"/>'),
  plug: P('<path d="M9 2.5v5M15 2.5v5M6.5 7.5h11v3.5a5.5 5.5 0 0 1-11 0z"/><path d="M12 16.5v5"/>'),
  devices: P('<rect x="2.5" y="5" width="13" height="9.5" rx="1.8"/><path d="M1.5 17.5h16"/><rect x="17" y="8" width="5" height="11" rx="1.5"/>'),
  sliders: P('<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>'),
  logs: P('<rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M8 8h8M8 12h8M8 16h5"/>'),
  chat: P('<path d="M4 5.5h16a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5H9l-4.5 3.5V17.5H4A1.5 1.5 0 0 1 2.5 16V7A1.5 1.5 0 0 1 4 5.5z"/><path d="M7.5 10h9M7.5 13h5.5"/>'),
  play: P('<path d="M8 5.5v13l10-6.5z" fill="currentColor" stroke="none"/>'),
  stop: P('<rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none"/>'),
  restart: P('<path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/>'),
  copy: P('<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2.5"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/>'),
  bolt: P('<path d="M13 2.5L4.5 13.5h6.5l-1 8 8.5-11h-6.5z"/>'),
  lock: P('<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>'),
  check: P('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
  x: P('<path d="M6 6l12 12M18 6L6 18"/>'),
  alert: P('<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4.5M12 17.5h.01"/>'),
  info: P('<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5h.01"/>'),
  sun: P('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6l1.4 1.4M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4L6 18M18 6l1.4-1.4"/>'),
  link: P('<path d="M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1"/><path d="M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1"/>'),
  plus: P('<path d="M12 5v14M5 12h14"/>'),
  fan: P('<circle cx="12" cy="12" r="1.8"/><path d="M12 10.2C11 6 12.5 3.5 15 3.8s3 3.6.4 5.6c-1.3 1-2.6 1.2-3.4.8M13.8 12c4.2-1 6.7.5 6.4 3s-3.6 3-5.6.4c-1-1.3-1.2-2.6-.8-3.4M12 13.8c1 4.2-.5 6.7-3 6.4s-3-3.6-.4-5.6c1.3-1 2.6-1.2 3.4-.8M10.2 12C6 13 3.5 11.5 3.8 9s3.6-3 5.6-.4c1 1.3 1.2 2.6.8 3.4"/>'),
  thermo: P('<path d="M14 14.6V5.5a2 2 0 0 0-4 0v9.1a4 4 0 1 0 4 0z"/><path d="M12 10v7"/>'),
  gauge: P('<path d="M4.5 17a8.5 8.5 0 1 1 15 0"/><path d="M12 13l4-4.5"/>'),
  download: P('<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14"/>'),
  key: P('<circle cx="8" cy="14" r="4"/><path d="M11 11l8.5-8.5M16 6l3 3M14 8l2 2"/>'),
  edit: P('<path d="M4 20l1-4.5L16.5 4a2 2 0 0 1 2.8 0l.7.7a2 2 0 0 1 0 2.8L8.5 19z"/><path d="M14.5 6l3.5 3.5"/>'),
  disk: P('<rect x="3.5" y="5" width="17" height="14" rx="2.5"/><path d="M3.5 13h17"/><circle cx="16.5" cy="16" r=".8"/>'),
};
// Pages and panels from a linked machine may only name icons in this list (icon() falls back to cube).
export const icon = (name) => ICONS[name] || ICONS.cube;

export function toast(msg, kind = "bad") {
  const t = document.createElement("div");
  t.className = `toast glass strong ${kind}`;
  t.innerHTML = `${icon(kind === "ok" ? "check" : kind === "bad" ? "alert" : "info")}<div>${esc(msg)}</div>`;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), kind === "bad" ? 7000 : 3500);
}

// Two-step confirm: the first click arms the button for 4 s, the second click runs it.
export function armed(b, confirmText) {
  if (b.classList.contains("armed")) { b.classList.remove("armed"); b.innerHTML = b.dataset.html; return true; }
  $$(".btn.armed").forEach((x) => { x.classList.remove("armed"); x.innerHTML = x.dataset.html; });
  b.dataset.html = b.dataset.html || b.innerHTML;
  b.classList.add("armed");
  b.textContent = confirmText;
  setTimeout(() => { if (b.isConnected && b.classList.contains("armed")) { b.classList.remove("armed"); b.innerHTML = b.dataset.html; } }, 4000);
  return false;
}

const copied = new WeakMap();  // button -> {html, timer} while it says Copied

export async function copyText(text, b) {
  const before = document.activeElement;
  const ta = document.createElement("textarea");
  ta.value = text; document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  ta.remove();
  if (before && before.focus) before.focus({ preventScroll: true });  // selecting took it away
  if (!ok) {
    try { await navigator.clipboard.writeText(text); }
    catch (e) { return toast("Couldn't copy that. Select the text and copy it by hand."); }
  }
  if (!b) return;
  // A second click while it says Copied must not make that the label it goes back to.
  const was = copied.get(b), html = was ? was.html : b.innerHTML;
  if (was) clearTimeout(was.timer);
  else b.innerHTML = icon("check") + (b.textContent.trim() ? " Copied" : "");
  copied.set(b, { html, timer: setTimeout(() => { copied.delete(b); b.innerHTML = html; }, 1200) });
}

// Hands {badge, notes: [{title, text}]} to the Mac app, which shows a count in the menu bar and
// notifications. In a plain browser there is nobody to tell.
export function tellApp(message) {
  const app = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.brumesse;
  if (app) app.postMessage(message);
}

export async function act(name) {
  try { await api("/api/action", { name }); }
  catch (e) { toast(e.message); }
  emit("refresh");
}

export async function doAct(name, arg) {
  try { await api("/api/do", { name, arg }); }
  catch (e) { toast(e.message); }
  emit("refresh");
}

export const store = {
  get(key, fallback) { try { const v = localStorage.getItem("hm." + key); return v === null ? fallback : JSON.parse(v); } catch (e) { return fallback; } },
  set(key, value) { try { localStorage.setItem("hm." + key, JSON.stringify(value)); } catch (e) { /* storage unavailable */ } },
};

// A button that runs an action, disabled when it isn't allowed or something is running.
export function actionBtn(name, label, cls = "", ico = null) {
  const allowed = can(name);
  return `<button class="btn ${cls}" data-action="${esc(name)}" ${!allowed || busy() ? "disabled" : ""}
    ${!allowed ? `title="Only on ${esc(targetName())} itself"` : ""}>${ico ? icon(ico) : ""}${esc(label)}</button>`;
}

export function copyBtn(text, label = "") {
  return `<button class="btn small ${label ? "" : "icon ghost"}" data-copy="${esc(text)}" title="Copy">${icon("copy")}${esc(label)}</button>`;
}

export function lockedNote(what) {
  return `<div class="notice">${icon("lock")}<div>${esc(what)} can only be changed on that machine itself. Linked machines control engines, presets and models, not system settings.</div></div>`;
}
