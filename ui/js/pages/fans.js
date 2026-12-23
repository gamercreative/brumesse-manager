import { api, $, esc, icon, busy, toast, emit, on, isRemote, targetName, setHTML, lockedNote, can } from "../core.js";

// Fans and temperatures. Reading works for linked Macs too; changing the fans only on the Mac itself.

let root = null, data = null, pending = 75;
const history = new Map();      // per Mac: [{t, cpu, rpm}], last few minutes of this session
const KEEP = 90;                // samples (3 s apart: 4.5 minutes)

const machineKey = () => isRemote() ? "remote:" + targetName() : "local";

function heat(c) { return c >= 90 ? "crit" : c >= 75 ? "hot" : ""; }
const SCALE = [30, 105];        // °C range the temperature meters show
const pctOf = (c) => Math.max(2, Math.min(100, ((c - SCALE[0]) / (SCALE[1] - SCALE[0])) * 100));

function fanTiles() {
  if (!data.fans.length) return `<div class="notice">${icon("info")}<div>${esc(isRemote() ? targetName() : "This Mac")} has no fans (a MacBook Air cools passively), so there's nothing to control. Temperatures are below.</div></div>`;
  return `<div class="tiles">${data.fans.map((f) => `<div class="tile-stat">
      <div class="lbl">${icon("fan")}${esc(f.name)}<span class="spacer"></span>${f.manual ? '<span class="pill accent">manual</span>' : '<span class="pill">automatic</span>'}</div>
      <div class="val">${f.rpm != null ? f.rpm.toLocaleString() : "–"}<small>rpm</small></div>
      <div class="meter"><i style="width:${f.percent != null ? Math.max(2, f.percent) : 0}%"></i></div>
      <div class="sub">${f.percent != null ? f.percent + "% of its range · " : ""}${f.min != null ? f.min.toLocaleString() : "?"}–${f.max != null ? f.max.toLocaleString() : "?"} rpm${f.manual && f.target != null ? " · target " + f.target.toLocaleString() : ""}</div>
    </div>`).join("")}</div>`;
}

function tempTiles() {
  if (!data.groups.length) return '<div class="empty">No temperature sensors answered.</div>';
  return `<div class="tiles">${data.groups.map((g) => `<div class="tile-stat">
      <div class="lbl">${icon("thermo")}${esc(g.name)}</div>
      <div class="val">${g.max.toFixed(0)}<small>°C hottest</small></div>
      <div class="meter ${heat(g.max)}"><i style="width:${pctOf(g.max)}%"></i></div>
      <div class="sub">average ${g.avg.toFixed(0)} °C · ${g.count} sensor${g.count > 1 ? "s" : ""}${heat(g.max) === "crit" ? " · very hot: the chip slows itself down" : ""}</div>
    </div>`).join("")}</div>`;
}

function trend(points, key, unit, label) {
  const vals = points.map((p) => p[key]).filter((v) => v != null);
  if (vals.length < 2) return `<div class="chart-card"><div class="chart-title">${esc(label)}</div><div class="empty">Collecting… (one reading every 3 seconds while this page is open)</div></div>`;
  const W = 420, H = 150, L = 40, R = 10, T = 10, B = 22;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = Math.max(1, (hi - lo) * 0.15); lo = Math.max(0, Math.floor(lo - pad)); hi = Math.ceil(hi + pad);
  const n = points.length, x = (i) => L + (i / Math.max(1, KEEP - 1)) * (W - L - R) + (KEEP - n) * ((W - L - R) / Math.max(1, KEEP - 1));
  const y = (v) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const ticks = [lo, (lo + hi) / 2, hi];
  const pts = points.map((p, i) => p[key] != null ? `${x(i).toFixed(1)},${y(p[key]).toFixed(1)}` : null).filter(Boolean).join(" ");
  const last = points[n - 1][key];
  return `<div class="chart-card trend"><div class="chart-title">${esc(label)} <span class="faint">last ${Math.round((n * 3) / 60) || 1} min · now ${last != null ? Math.round(last).toLocaleString() + " " + unit : "–"}</span></div>
    <div class="lwrap"><svg class="lchart" viewBox="0 0 ${W} ${H}" data-key="${key}" data-unit="${unit}" role="img" aria-label="${esc(label)} over the last minutes">
      ${ticks.map((t) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text class="tick" x="${L - 6}" y="${y(t) + 4}" text-anchor="end">${Math.round(t).toLocaleString()}</text>`).join("")}
      <polyline class="ln" stroke="var(--s1)" points="${pts}"/>
      <circle class="dot" cx="${x(n - 1)}" cy="${y(last ?? lo)}" r="4" fill="var(--s1)"/>
      <line class="xhair" x1="0" x2="0" y1="${T}" y2="${H - B}" style="display:none"/></svg><div class="tip" style="display:none"></div></div></div>`;
}

function controls() {
  if (!data.fans.length) return "";
  if (isRemote()) return lockedNote("Fan speed");
  const manual = data.fans.some((f) => f.manual);
  const last = data.last_set;
  const cur = manual && last && last.mode === "manual" ? last.percent : null;
  const b = busy() || !can("fans:auto");
  const opt = (label, pct) => `<button class="btn ${pct === null ? (!manual ? "sel" : "") : cur === pct ? "sel" : ""}" ${b ? "disabled" : ""}
      ${pct === null ? 'data-action="fans:auto"' : `data-fan="${pct}"`}>${esc(label)}</button>`;
  return `<div class="choice">${opt("Automatic", null)}${opt("Boost 50%", 50)}${opt("Boost 75%", 75)}${opt("Max", 100)}
      <div class="slider"><span class="hint">Custom</span><input type="range" id="fanPct" min="30" max="100" step="5" value="${pending}">
        <b id="fanPctVal" style="width:42px">${pending}%</b><button class="btn" id="fanApply" ${b ? "disabled" : ""}>Apply</button></div></div>
    <p class="hint" style="margin:10px 0 0">Each change asks for your password. A manual speed is a share of each fan's own range, so it never
      goes below Apple's minimum, and it stays until you choose Automatic or the Mac restarts or sleeps. Under heavy load macOS may want more
      than you set; the chips then slow down to stay safe. Handy before a long benchmark or a big model run.
      ${last ? `<br>Last change here: ${esc(last.mode === "auto" ? "Automatic" : last.percent + "%")} at ${esc(last.time)}.` : ""}</p>`;
}

function sensorTable() {
  if (!data.sensors.length) return "";
  const rows = data.sensors.slice().sort((a, b) => a.group.localeCompare(b.group) || b.c - a.c);
  return `<details><summary class="hint" style="cursor:pointer">All ${rows.length} sensors</summary>
    <div class="table-wrap" style="margin-top:8px;max-height:320px;overflow:auto"><table><thead><tr><th>Sensor</th><th>Group</th><th class="num">°C</th></tr></thead><tbody>
    ${rows.map((s) => `<tr><td class="mono">${esc(s.key)}</td><td>${esc(s.group)}</td><td class="num">${s.c.toFixed(1)}</td></tr>`).join("")}</tbody></table></div></details>`;
}

function render() {
  if (!root || !data) return;
  if (!data.available) {
    setHTML($("#fanMain", root), `<div class="notice warn">${icon("alert")}<div>Can't read the fans and sensors: ${esc(data.error || "unknown error")}</div></div>`);
    return;
  }
  const pts = history.get(machineKey()) || [];
  setHTML($("#fanMain", root), `<div class="panel-head"><h2>Fans</h2><span class="hint">${esc(isRemote() ? targetName() : "this Mac")}</span></div>${fanTiles()}
    ${data.fans.length ? `<div style="margin-top:16px">${controls()}</div>` : ""}`);
  setHTML($("#tempMain", root), `<div class="panel-head"><h2>Temperatures</h2></div>${tempTiles()}
    <div class="row viz" style="margin-top:14px">${trend(pts, "cpu", "°C", "CPU, hottest sensor")}${data.fans.length ? trend(pts, "rpm", "rpm", "Fan speed, average") : ""}</div>
    <div style="margin-top:12px">${sensorTable()}</div>`);
}

async function refresh() {
  if (!root) return;
  const el = root;
  let answer;
  try { answer = await api("/api/fans"); }
  catch (e) { if (root === el) setHTML($("#fanMain", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (root !== el) return;  // the page was left or shows another machine now
  data = answer;
  if (data.available) {
    const cpu = (data.groups.find((g) => g.name === "CPU") || {}).max;
    const rpms = data.fans.map((f) => f.rpm).filter((v) => v != null);
    const list = history.get(machineKey()) || [];
    list.push({ t: Date.now(), cpu: cpu ?? null, rpm: rpms.length ? rpms.reduce((a, b) => a + b, 0) / rpms.length : null });
    while (list.length > KEEP) list.shift();
    history.set(machineKey(), list);
  }
  render();
}

function trendTip(svg, clientX) {
  const pts = history.get(machineKey()) || [];
  const bb = svg.getBoundingClientRect(), W = svg.viewBox.baseVal.width, L = 40, R = 10;
  const px = (clientX - bb.left) * (W / bb.width);
  const n = pts.length, step = (W - L - R) / (KEEP - 1), first = L + (KEEP - n) * step;
  const i = Math.max(0, Math.min(n - 1, Math.round((px - first) / step)));
  const p = pts[i], v = p && p[svg.dataset.key];
  if (v == null) return;
  const cx = first + i * step, xh = svg.querySelector(".xhair");
  xh.setAttribute("x1", cx); xh.setAttribute("x2", cx); xh.style.display = "";
  const tip = svg.parentElement.querySelector(".tip");
  tip.replaceChildren();
  const b = document.createElement("b"); b.textContent = `${Math.round(v).toLocaleString()} ${svg.dataset.unit}`;
  const s = document.createElement("div"); s.className = "faint"; s.textContent = `${Math.round((Date.now() - p.t) / 1000)} s ago`;
  tip.append(b, s); tip.style.display = "block";
  const left = (cx / W) * bb.width;
  tip.style.left = `${left + 12 + tip.offsetWidth > bb.width ? left - tip.offsetWidth - 12 : left + 12}px`;
  tip.style.top = "8px";
}

export default {
  id: "fans", title: "Fans", icon: "fan", scope: "target", needs: "fans", interval: 3000,
  subtitle: () => "Fan speeds, temperatures, and manual fan control",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel" id="fanMain"><div class="empty">Reading the sensors…</div></section>
      <section class="glass panel" id="tempMain"></section>`;
    el.addEventListener("input", (e) => {
      if (e.target.id === "fanPct") { pending = +e.target.value; $("#fanPctVal", el).textContent = pending + "%"; }
    });
    el.addEventListener("click", async (e) => {
      const f = e.target.closest("[data-fan]");
      const apply = e.target.closest("#fanApply");
      if (!f && !apply) return;
      const pct = f ? +f.dataset.fan : pending;
      try { await api("/api/do", { name: "fans:set", arg: String(pct) }); emit("refresh"); }
      catch (err) { toast(err.message); }
    });
    el.addEventListener("pointermove", (e) => { const svg = e.target.closest(".lchart"); if (svg) trendTip(svg, e.clientX); });
    el.addEventListener("pointerout", (e) => {
      const svg = e.target.closest(".lchart");
      if (svg && !svg.contains(e.relatedTarget)) { svg.querySelector(".xhair").style.display = "none"; svg.parentElement.querySelector(".tip").style.display = "none"; }
    });
    refresh();
  },
  unmount() { root = null; },
  refresh,
};

on("job-finished", () => { if (root) refresh(); });
