// A page described by a manifest: a column of panels, each drawn by a generic renderer from data
// fetched from its machine. Only the renderers below can run; an unknown type asks for an update.
import { api, esc, icon, setHTML, toast, emit, on, can } from "../core.js";
import meter from "./meter.js";
import stats from "./stats.js";
import cards from "./cards.js";
import table from "./table.js";
import form, { values as formValues } from "./form.js";
import log from "./log.js";
import actions from "./actions.js";
import chart, { wire as wireCharts } from "./chart.js";

const RENDERERS = { meter, stats, cards, table, form, log, actions, chart };
const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const ID = /^[A-Za-z0-9_.:-]{1,64}$/;

export const UPDATE_NOTE = (what) => `<div class="notice warn">${icon("alert")}<div>${esc(what)} needs a newer Brumesse in this window.
  Update Brumesse on this machine (git pull, then restart it).</div></div>`;

// Panels that fill a whole section (cards, alerts) draw without the glass box around them.
const BARE = new Set(["cards"]);

export function makePage(desc, scope) {
  const panels = (Array.isArray(desc.panels) ? desc.panels : []).filter((p) => p && ID.test(String(p.id)));
  const local = () => ({ local: scope === "local" });
  let root = null, timers = [], data = {}, offEvents = [];

  const boxOf = (p) => root && root.querySelector(`[data-panel="${CSS.escape(p.id)}"]`);

  function draw(p) {
    const box = boxOf(p);
    if (!box) return;
    const d = data[p.id];
    if (!has(RENDERERS, p.type)) { box.hidden = false; return setHTML(box, UPDATE_NOTE(`The “${p.title || p.id}” panel (${p.type})`)); }
    if (d === undefined) return;
    if (d === null) { box.hidden = true; return; }  // nothing to say right now
    box.hidden = false;
    const head = p.title ? `<div class="panel-head"><h2>${esc(p.title)}</h2>${d.hint ? `<span class="hint">${esc(d.hint)}</span>` : ""}
      ${d.link ? `<div class="spacer"></div><button class="btn small ghost" data-page="${esc(d.link.page)}">${esc(d.link.label)}</button>` : ""}</div>` : "";
    setHTML(box, head + (d.error ? `<div class="notice warn">${icon("alert")}<div>${esc(d.error)}</div></div>` : RENDERERS[p.type](d, p)));
  }

  let out = new Set();  // panels with a request out: a slow machine never gets a pile of them

  async function load(p) {
    if (!has(RENDERERS, p.type)) return draw(p);
    const el = root, asked = out;
    if (asked.has(p.id)) return;
    asked.add(p.id);
    let d;
    try {
      const v = (await api("/api/panel?id=" + encodeURIComponent(p.id), undefined, local())).data;
      d = v === null || (typeof v === "object" && !Array.isArray(v)) ? v : { error: "This panel sent data this window can't draw." };
    } catch (e) { d = { error: `Couldn't load this panel: ${e.message}` }; }
    finally { asked.delete(p.id); }
    if (root !== el || !root) return;  // the page was left or shows another machine now
    data[p.id] = d;
    draw(p);
  }

  const reloadAll = () => panels.filter((p) => p.type !== "form").forEach(load);

  async function submit(b) {
    const p = panels.find((x) => x.id === b.dataset.submit), d = p && data[p.id];
    if (!d) return;
    const choice = (d.buttons || [])[Number(b.dataset.index)] || {};
    // Written after the reload below, which redraws the form.
    const say = (html) => { const m = boxOf(p) && boxOf(p).querySelector("[data-msg]"); if (m) m.innerHTML = html; };
    try {
      const r = await api("/api/form", { panel: p.id, values: formValues(boxOf(p), d) }, local());
      if (choice.then && can(choice.then)) await api("/api/action", { name: choice.then }, local()).catch((e) => toast(e.message));
      emit("refresh");
      await load(p);
      say(esc(r.message || "Saved."));
    } catch (e) { say(`<span style="color:var(--bad)">${esc(e.message)}</span>`); }
  }

  return {
    id: desc.id, title: desc.title, icon: desc.icon, scope, panels,
    mount(el) {
      root = el;
      data = {};
      out = new Set();  // what the last visit still waits for may be another machine's
      el.innerHTML = panels.length ? panels.map((p) =>
        `<section class="${BARE.has(p.type) ? "" : "glass panel"}" data-panel="${esc(p.id)}" hidden></section>`).join("")
        : `<div class="empty">Nothing to show here.</div>`;
      el.onclick = (e) => { const b = e.target.closest("[data-submit]"); if (b && !b.disabled) submit(b); };
      wireCharts(el, () => panels.filter((p) => p.type === "chart").forEach(draw));
      panels.forEach((p) => {
        load(p);
        const every = Number(p.refresh);
        if (every > 0) timers.push(setInterval(() => load(p), Math.max(1, every) * 1000));
      });
      offEvents = [on("job-finished", reloadAll)];
    },
    unmount() { timers.forEach(clearInterval); timers = []; offEvents.forEach((off) => off()); offEvents = []; if (root) root.onclick = null; root = null; },
    // A new status means busy() may have changed: redraw so buttons enable and disable with it.
    // (Forms are left alone: their data doesn't change with status, and a redraw would lose edits.)
    update() { panels.filter((p) => p.type !== "form").forEach(draw); },
  };
}
