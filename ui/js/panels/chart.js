// {unit, ranges: [{label, from, to, step, times, series: [{name, values}]}], min, max, limit, empty}
// Lines over time. times and values run in parallel; times are epoch seconds, a missing value is null.
// limit draws one line across: the value that alerts. The words are HTML over the drawing, so they
// keep their size at any width.
import { esc } from "../core.js";
import { list } from "./common.js";

let chosen = 0;              // which range: one choice for every chart on the page
const drawn = new Map();     // panel id -> its data, for the readout under the pointer
const COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];

const num = (v) => typeof v === "number" && Number.isFinite(v);
const show = (v, unit) => `${v < 10 && unit === "GB" ? v.toFixed(1) : Math.round(v)} ${unit}`;
const rangeOf = (d) => list(d.ranges)[Math.min(chosen, list(d.ranges).length - 1)];
const x = (r, t) => ((t - r.from) / (r.to - r.from)) * 100;

// Round numbers around the values: at most five lines.
export function scale(lo, hi) {
  const span = Math.max(hi - lo, 1e-6);
  const step = [0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000].find((s) => span / s <= 4) || span / 4;
  const from = Math.floor(lo / step) * step, to = Math.max(Math.ceil(hi / step) * step, from + step);
  const ticks = [];
  for (let v = from; v <= to + step / 1e3; v += step) ticks.push(v);
  return { from, to, ticks };
}

// Whole hours (every 4) for a day, midnights for a week, in the reader's own time zone.
export function timeTicks(from, to) {
  const days = (to - from) / 86400, out = [];
  const d = new Date(from * 1000);
  d.setMinutes(0, 0, 0);
  while (d.getTime() / 1000 < to) {
    const t = d.getTime() / 1000, h = d.getHours();
    if (t >= from && (days > 2 ? h === 0 : h % 4 === 0)) {
      out.push({ t, text: days > 2 ? d.toLocaleDateString(undefined, { weekday: "short" }) : `${String(h).padStart(2, "0")}:00` });
    }
    d.setTime(d.getTime() + 3600e3);
  }
  return out;
}

// One path per stretch without a gap: a line across the hours the machine was off would be made up.
export function paths(r, values, y) {
  let d = "", last = null;
  list(r.times).forEach((t, i) => {
    if (!num(values[i])) return;
    d += `${last !== null && t - last <= r.step * 2.5 ? "L" : "M"}${(x(r, t) * 10).toFixed(1)} ${y(values[i]).toFixed(1)}`;
    if (last === null || t - last > r.step * 2.5) d += "h0.01";  // a lone reading still shows, as a point
    last = t;
  });
  return d;
}

export default function chart(d, panel) {
  const r = rangeOf(d), series = r ? list(r.series).slice(0, COLORS.length) : [];
  drawn.set(panel.id, d);
  const tabs = list(d.ranges).length > 1 ? `<div class="tabs tline-tabs">${d.ranges.map((o, i) =>
    `<button type="button" data-range="${i}" class="${o === r ? "sel" : ""}" aria-pressed="${o === r}">${esc(o.label)}</button>`).join("")}</div>` : "";
  const all = series.flatMap((s) => list(s.values).filter(num));
  if (!all.length) return `${tabs}<div class="empty">${esc(d.empty || "No readings yet.")}</div>`;
  const s = scale(num(d.min) ? d.min : Math.min(...all), num(d.max) ? d.max : Math.max(...all));
  const pct = (v) => 100 - ((v - s.from) / (s.to - s.from)) * 100;
  const limit = num(d.limit) && d.limit > s.from && d.limit < s.to ? d.limit : null;
  const facts = series.map((l) => {
    const v = list(l.values).filter(num);
    return { name: l.name, now: v[v.length - 1], peak: Math.max(...v) };
  });
  const words = facts.map((f) => `${f.name}: latest ${show(f.now, d.unit)}, highest ${show(f.peak, d.unit)}`).join(". ");
  return `${tabs}<div class="chart-card viz tline" data-chart="${esc(panel.id)}" tabindex="0" role="img"
      aria-label="${esc(`${panel.title}, ${r.label}. ${words}.`)}">
    <div class="tline-plot">
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
        ${s.ticks.map((v) => `<path class="grid" d="M0 ${pct(v).toFixed(2)}H1000"/>`).join("")}
        ${limit === null ? "" : `<path class="limit" d="M0 ${pct(limit).toFixed(2)}H1000"/>`}
        ${series.map((l, i) => `<path class="ln" style="stroke:${COLORS[i]}" d="${paths(r, list(l.values), pct)}"/>`).join("")}
      </svg>
      ${s.ticks.map((v) => `<span class="ytick" style="top:${pct(v).toFixed(2)}%">${Number(v.toFixed(2))}</span>`).join("")}
      ${limit === null ? "" : `<span class="limit-text" style="top:${pct(limit).toFixed(2)}%">alert at ${esc(show(limit, d.unit))}</span>`}
      ${timeTicks(r.from, r.to).filter((k) => x(r, k.t) > 2 && x(r, k.t) < 97).map((k) => `<span class="xtick" style="left:${x(r, k.t).toFixed(2)}%">${esc(k.text)}</span>`).join("")}
      <i class="cross" hidden></i><div class="tip" hidden></div>
    </div>
    <div class="legend">${facts.map((f, i) => `<span><i style="background:${COLORS[i]}"></i>${esc(f.name)}
      <b>${esc(show(f.now, d.unit))}</b> highest ${esc(show(f.peak, d.unit))}</span>`).join("")}</div></div>`;
}

const plain = (box) => { for (const n of box.querySelectorAll(".cross, .tip")) n.hidden = true; };

// The reading at index i, for every line. Names come from the machine, so they are set as text.
function readout(box, i) {
  const d = drawn.get(box.dataset.chart), r = d && rangeOf(d);
  if (!r || !(i >= 0 && i < r.times.length)) return;
  box.dataset.at = i;
  const at = x(r, r.times[i]), cross = box.querySelector(".cross"), tip = box.querySelector(".tip");
  const row = (tag, text, cls = "") => { const n = document.createElement(tag); n.textContent = text; n.className = cls; return n; };
  tip.replaceChildren(row("div", new Date(r.times[i] * 1000).toLocaleString(undefined,
    { weekday: "short", hour: "2-digit", minute: "2-digit" }), "faint"));
  list(r.series).slice(0, COLORS.length).forEach((l, n) => {
    const line = row("div", "", "tip-row"), key = document.createElement("i");
    key.style.background = COLORS[n];
    line.append(key, row("b", num(l.values[i]) ? show(l.values[i], d.unit) : "–"), row("span", l.name));
    tip.append(line);
  });
  cross.style.left = `${at}%`;
  cross.hidden = tip.hidden = false;
  tip.style.left = at < 50 ? `calc(${at}% + 12px)` : "auto";
  tip.style.right = at < 50 ? "auto" : `calc(${100 - at}% + 12px)`;
}

function nearest(r, share) {
  const t = r.from + share * (r.to - r.from);
  return r.times.reduce((best, v, i) => (Math.abs(v - t) < Math.abs(r.times[best] - t) ? i : best), 0);
}

export function wire(el, redraw) {
  const boxAt = (e) => e.target.closest("[data-chart]");
  el.addEventListener("click", (e) => {
    const b = e.target.closest("[data-range]");
    if (b) { chosen = Number(b.dataset.range); redraw(); }
  });
  el.addEventListener("pointermove", (e) => {
    const box = boxAt(e), d = box && drawn.get(box.dataset.chart), r = d && rangeOf(d);
    if (!r || !r.times.length) return;
    const b = box.querySelector(".tline-plot").getBoundingClientRect();
    readout(box, nearest(r, (e.clientX - b.left) / b.width));
  });
  el.addEventListener("pointerout", (e) => { const box = boxAt(e); if (box && !box.contains(e.relatedTarget)) plain(box); });
  el.addEventListener("focusout", (e) => { const box = boxAt(e); if (box) plain(box); });
  el.addEventListener("keydown", (e) => {
    const box = boxAt(e), d = box && drawn.get(box.dataset.chart), r = d && rangeOf(d);
    if (!r || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const last = r.times.length - 1, at = box.dataset.at === undefined ? last + 1 : Number(box.dataset.at);
    readout(box, Math.max(0, Math.min(last, at + (e.key === "ArrowLeft" ? -1 : 1))));
  });
}
