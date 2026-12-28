import { api, $, esc, icon, busy, toast, emit, on, armed, copyText, store, isRemote, targetName, setHTML } from "../core.js";

// Benchmark: run the same tests on llama.cpp presets and Ollama models, then compare them.
// Charts: generation speed (ranked bars) and prompt speed by prompt length (one line per run).

let root = null, data = null, plan = store.get("benchPlan", { suite: "quick", presets: [], ollama: [] });
let selected = null;            // run ids shown in the charts
const slot = new Map();         // run id -> its grey and its kind of line, kept while the run stays selected
let best = null;                // the fastest of them: the one that is lit, in the bars, the lines and the table
const SIZES = [512, 4096, 16384];
const MAX_SERIES = 8;

const tk = (n) => n >= 1024 ? Math.round(n / 1024) + "k" : String(n);
const num = (v, d = 1) => v == null ? "–" : (Math.round(v * 10 ** d) / 10 ** d).toLocaleString();
const pf = (r, size) => (r.prefill || []).find((p) => p.size === size) || (size === 512 ? (r.prefill || []).find((p) => p.size === null) : null);
const name = (r) => r.label || r.model || "?";
const storeKey = () => "benchSel." + (data ? data.machine : "");

function pickSlot(id) {
  if (slot.has(id)) return slot.get(id);
  const used = new Set(slot.values());
  for (let i = 0; i < MAX_SERIES; i++) if (!used.has(i)) { slot.set(id, i); return i; }
  return 0;
}

function syncSelection() {
  const ok = new Map(data.results.filter((r) => !r.error).map((r) => [r.id, r]));
  if (selected === null) {
    const saved = store.get(storeKey(), null);
    if (saved) selected = saved.filter((id) => ok.has(id));
    else {
      // newest run of each model, up to six
      const seen = new Set(); selected = [];
      for (const r of [...ok.values()].reverse()) {
        if (seen.has(r.engine + name(r)) || selected.length >= 6) continue;
        seen.add(r.engine + name(r)); selected.push(r.id);
      }
      selected.reverse();
    }
  }
  selected = selected.filter((id) => ok.has(id));
  for (const id of [...slot.keys()]) if (!selected.includes(id)) slot.delete(id);
  selected.forEach(pickSlot);
  best = selected.reduce((top, id) => (ok.get(id).gen_tps ?? 0) > (top ? ok.get(top).gen_tps : 0) ? id : top, null);
}

const tone = (r) => r.id === best ? "var(--s1)" : `var(--s${slot.get(r.id) + 2})`;

// ---------------------------------------------------------------- run panel

function estimate() {
  const n = plan.presets.length + plan.ollama.length + (plan.current ? 1 : 0);
  if (!n) return "";
  const per = plan.suite === "full" ? [2, 5] : [0.5, 1.5];
  return `about ${Math.max(1, Math.round(n * per[0]))}–${Math.round(n * per[1]) + 1} min for ${n} model${n > 1 ? "s" : ""}`;
}

function runPanel() {
  const p = data.progress || {}, running = p.running;
  const presets = data.presets, olla = data.ollama;
  const live = data.llama.running && !data.llama.preset;
  const check = (kind, value, checked, label, sub, extra = "") => `<label class="pick ${checked ? "on" : ""}">
      <input type="checkbox" data-pick="${kind}" value="${esc(value)}" ${checked ? "checked" : ""} ${running || busy() ? "disabled" : ""}>
      <span><b>${esc(label)}</b>${extra}<small>${sub}</small></span></label>`;
  return `<div class="panel-head"><h2>Run a benchmark</h2><span class="hint">on ${esc(isRemote() ? targetName() : data.machine)}</span><div class="spacer"></div>
      <div class="tabs" id="suite">
        <button data-suite="quick" class="${plan.suite === "quick" ? "sel" : ""}">Quick</button>
        <button data-suite="full" class="${plan.suite === "full" ? "sel" : ""}">Full</button></div></div>
    <p class="hint" style="margin:0 0 14px">${plan.suite === "full"
      ? "Load time, prompt speed at 512, 4k and 16k tokens (real source code, like a coding agent sends), generation over 512 tokens, MTP acceptance, memory, and whether tool calls and JSON replies come back right."
      : "Load time, prompt speed at 512 tokens, generation over 256 tokens, MTP acceptance and memory."}</p>
    <div class="row">
      <div><h3 class="pick-title">llama.cpp presets <span class="faint">each one restarts the server</span></h3>
        <div class="picks">${presets.length ? presets.map((x) => check("preset", x.name, plan.presets.includes(x.name), x.name,
          `${esc(x.file || "no model file")} · ${tk(x.ctx)} · ${esc(x.kv)}${x.mtp ? " · MTP " + x.mtp : ""}`,
          x.running ? ' <span class="pill ok">running</span>' : "")).join("")
          : `<div class="empty">${data.llama.installed ? "No presets yet: make one on the llama.cpp page." : "llama.cpp isn't installed here."}</div>`}
          ${live ? check("current", "current", !!plan.current, "The server running now", "started outside Brumesse; it isn't restarted") : ""}</div></div>
      <div><h3 class="pick-title">Ollama models <span class="faint">loaded one at a time</span></h3>
        <div class="picks">${!data.ollama_up ? '<div class="empty">Start Ollama to benchmark its models.</div>'
          : olla.length ? olla.map((m) => check("ollama", m.name, plan.ollama.includes(m.name), m.name,
            `${m.size_gb != null ? m.size_gb + " GB" : ""}${m.format ? " · " + esc(m.format) : ""}`,
            m.loaded ? ' <span class="pill ok">loaded</span>' : "")).join("")
          : '<div class="empty">Ollama has no models yet.</div>'}</div></div>
    </div>
    ${running ? `<div class="progress-line"><div class="spinner"></div><div><b>${p.index} of ${p.total}: ${esc(p.label || "")}</b>
        <span class="faint">${esc(p.step || "")}</span>
        <div class="meter" style="margin-top:6px"><i style="width:${Math.round(((p.index - 1) / p.total) * 100)}%"></i></div></div>
        <button class="btn danger" id="benchStop">${icon("stop")}Stop</button></div>`
      : `<div class="btns" style="margin-top:14px">
        <button class="btn primary" id="benchRun" ${busy() || !(plan.presets.length + plan.ollama.length + (plan.current ? 1 : 0)) ? "disabled" : ""}>${icon("gauge")}Run benchmark</button>
        <span class="hint">${estimate()}</span><div class="spacer"></div>
        <span class="hint">Whatever runs now is put back afterwards.</span></div>`}`;
}

// ---------------------------------------------------------------- charts

function genChart(rows) {
  const rs = rows.filter((r) => r.gen_tps != null).sort((a, b) => b.gen_tps - a.gen_tps);
  if (!rs.length) return '<div class="empty">No generation results in the selection.</div>';
  const max = Math.max(...rs.map((r) => r.gen_tps));
  return `<div class="hbars">${rs.map((r) => `<div class="hbar-row" tabindex="0" data-tip="${esc(r.id)}">
      <span class="hbar-name" title="${esc(name(r))}">${esc(name(r))}</span>
      <span class="hbar-track"><span class="hbar" style="width:${Math.max(1, (r.gen_tps / max) * 100)}%"></span>
        <span class="hbar-val">${num(r.gen_tps)}</span></span></div>`).join("")}</div>`;
}

function niceMax(v) {
  const p = 10 ** Math.floor(Math.log10(v || 1)), m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
}

function promptChart(rows, width) {
  const series = rows.map((r) => ({ r, pts: SIZES.map((s) => pf(r, s)).map((p, i) => p && p.size !== null && p.tps != null ? { i, v: p.tps, p } : null).filter(Boolean) }))
    .filter((s) => s.pts.length);
  if (!series.length) return '<div class="empty">No prompt-speed results in the selection.</div>';
  const W = Math.max(280, width), H = 230, L = 52, R = 16, T = 12, B = 30;
  const top = niceMax(Math.max(...series.flatMap((s) => s.pts.map((p) => p.v))) * 1.05);
  const x = (i) => L + (i + 0.5) * ((W - L - R) / SIZES.length);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * top);
  let g = ticks.map((t) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/>
      <text class="tick" x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${Math.round(t).toLocaleString()}</text>`).join("");
  g += SIZES.map((s, i) => `<text class="tick" x="${x(i)}" y="${H - 8}" text-anchor="middle">${tk(s)} tokens</text>`).join("");
  g += `<line class="axis" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/>`;
  const lit = (s) => s.r.id === best;
  for (const s of [...series.filter((s) => !lit(s)), ...series.filter(lit)]) {  // the lit line lies on top
    const c = tone(s.r);
    if (s.pts.length > 1) g += `<polyline class="ln" stroke="${c}" points="${s.pts.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")}"/>`;
    g += s.pts.map((p) => `<circle class="dot" cx="${x(p.i)}" cy="${y(p.v)}" r="4.5" fill="${c}"/>`).join("");
  }
  return `<svg class="lchart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" data-l="${L}" data-r="${R}" role="img"
      aria-label="Prompt processing speed by prompt length">${g}<line class="xhair" x1="0" x2="0" y1="${T}" y2="${H - B}" style="display:none"/></svg>`;
}

function legend(rows) {
  return rows.length > 1 ? `<div class="legend">${rows.map((r) => `<span><i style="background:${tone(r)}"></i>${esc(name(r))}</span>`).join("")}</div>` : "";
}

function charts() {
  const rows = selected.map((id) => data.results.find((r) => r.id === id)).filter(Boolean);
  if (!rows.length) return '<div class="empty">Tick runs in the table to compare them here.</div>';
  const w = ($("#benchCharts", root) || {}).clientWidth || 900;
  const half = w > 820 ? (w - 16) / 2 : w;
  return `<div class="row viz">
      <div class="chart-card"><div class="chart-title">Generation speed <span class="faint">tokens per second, higher is better</span></div>${genChart(rows)}</div>
      <div class="chart-card"><div class="chart-title">Prompt processing <span class="faint">tokens per second, by prompt length</span></div>
        <div class="lwrap">${promptChart(rows, Math.floor(half - 34))}<div class="tip" style="display:none"></div></div>${legend(rows)}</div>
    </div>`;
}

// ---------------------------------------------------------------- results table

function cell(p) {
  if (!p || p.tps == null) return '<td class="num faint">–</td>';
  return `<td class="num" title="${p.tokens ? p.tokens.toLocaleString() + " tokens" : ""}${p.seconds != null ? ", first token after " + p.seconds + " s" : ""}">${num(p.tps)}
    ${p.seconds != null ? `<small class="faint">${num(p.seconds, p.seconds < 10 ? 1 : 0)} s</small>` : ""}</td>`;
}

const check = (c) => !c ? '<td class="faint">–</td>' : `<td title="${esc(c.note || "")}" class="${c.ok ? "okc" : "badc"}">${icon(c.ok ? "check" : "x")}${c.ok ? "works" : "fails"}
  <small class="faint">${num(c.seconds)} s</small></td>`;

function table() {
  const rows = data.results.slice().reverse();
  if (!rows.length) return '<div class="empty">No results yet. Pick models above and run a benchmark.</div>';
  const full = selected.length >= MAX_SERIES;
  return `<div class="table-wrap"><table class="bench"><thead><tr><th></th><th>Model</th><th>Settings</th>
      <th class="num">Load</th><th class="num">Memory</th><th class="num">Prompt 512</th><th class="num">4k</th><th class="num">16k</th>
      <th class="num">Generate</th><th class="num">MTP</th><th>Tool call</th><th>JSON</th><th></th></tr></thead><tbody>
    ${rows.map((r) => {
      const on = selected.includes(r.id), st = r.settings || {};
      const head = `<td>${r.error ? "" : `<input type="checkbox" data-sel="${esc(r.id)}" ${on ? "checked" : ""} ${!on && full ? "disabled" : ""}
          title="Show in the charts">${on ? `<i class="key" style="background:${tone(r)}"></i>` : ""}`}</td>
        <td><b>${esc(name(r))}</b> <span class="pill">${esc(r.engine || "")}</span>
          <small class="faint">${esc(r.time || "")} · ${esc(r.suite || "")}${r.machine && r.machine !== data.machine ? " · " + esc(r.machine) : ""}</small></td>
        <td class="faint">${st.ctx ? tk(st.ctx) : "–"}${st.kv ? " · " + esc(st.kv) : ""}${st.mtp ? " · MTP " + esc(st.mtp) : ""}</td>`;
      const del = `<td><button class="btn small ghost icon" data-del="${esc(r.id)}" title="Delete this result">${icon("x")}</button></td>`;
      if (r.error) return `<tr class="err">${head}<td colspan="9"><span class="badc">${icon("alert")}</span> ${esc(r.error)}</td>${del}</tr>`;
      return `<tr>${head}<td class="num">${r.load_s != null ? num(r.load_s) + " s" : "–"}</td>
        <td class="num">${r.mem_gb != null ? num(r.mem_gb) + " GB" : "–"}${r.swap_gb ? `<small class="faint">swap ${num(r.swap_gb)} GB</small>` : ""}</td>
        ${cell(pf(r, 512))}${cell(pf(r, 4096))}${cell(pf(r, 16384))}
        <td class="num"><b>${num(r.gen_tps)}</b></td>
        <td class="num">${r.accept != null ? Math.round(r.accept * 100) + "%" : "–"}</td>
        ${check(r.tools)}${check(r.json)}${del}</tr>`;
    }).join("")}</tbody></table></div>`;
}

function csv() {
  const head = ["time", "mac", "engine", "model", "suite", "context", "kv", "mtp", "load_s", "memory_gb", "swap_gb",
    "prompt512_tps", "prompt512_s", "prompt4k_tps", "prompt4k_s", "prompt16k_tps", "prompt16k_s", "gen_tps", "mtp_accept", "tool_call", "json", "error"];
  const q = (v) => v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const rows = data.results.map((r) => {
    const st = r.settings || {}, p = (s) => pf(r, s) || {};
    return [r.time, r.machine, r.engine, name(r), r.suite, st.ctx, st.kv, st.mtp, r.load_s, r.mem_gb, r.swap_gb,
      p(512).tps, p(512).seconds, p(4096).tps, p(4096).seconds, p(16384).tps, p(16384).seconds, r.gen_tps, r.accept,
      r.tools ? r.tools.ok : "", r.json ? r.json.ok : "", r.error].map(q).join(",");
  });
  return [head.join(","), ...rows].join("\n");
}

// ---------------------------------------------------------------- tooltips (hover and keyboard focus)

function showBarTip(row) {
  const r = data.results.find((x) => x.id === row.dataset.tip);
  const tip = $("#barTip", root);
  if (!r || !tip) return;
  tip.replaceChildren();
  const v = document.createElement("b"); v.textContent = `${num(r.gen_tps)} tok/s`;
  const n = document.createElement("div"); n.className = "faint"; n.textContent = `${name(r)} · ${r.engine}`;
  const extra = document.createElement("div"); extra.className = "faint";
  extra.textContent = `${r.gen_tokens || "?"} tokens generated${r.accept != null ? ` · ${Math.round(r.accept * 100)}% MTP drafts accepted` : ""}`;
  tip.append(v, n, extra);
  const box = row.getBoundingClientRect(), host = tip.parentElement.getBoundingClientRect();
  tip.style.display = "block";
  tip.style.left = `${Math.min(box.right - host.left - tip.offsetWidth, Math.max(0, box.left - host.left + 140))}px`;
  tip.style.top = `${box.bottom - host.top + 4}px`;
}

function showLineTip(svg, clientX) {
  const rows = selected.map((id) => data.results.find((r) => r.id === id)).filter(Boolean);
  const bb = svg.getBoundingClientRect(), W = svg.viewBox.baseVal.width, L = +svg.dataset.l, R = +svg.dataset.r;
  const px = (clientX - bb.left) * (W / bb.width);
  const band = (W - L - R) / SIZES.length;
  const i = Math.max(0, Math.min(SIZES.length - 1, Math.floor((px - L) / band)));
  const xh = svg.querySelector(".xhair"), cx = L + (i + 0.5) * band;
  xh.setAttribute("x1", cx); xh.setAttribute("x2", cx); xh.style.display = "";
  const tip = svg.parentElement.querySelector(".tip");
  tip.replaceChildren();
  const h = document.createElement("div"); h.className = "faint"; h.textContent = `${tk(SIZES[i])}-token prompt`;
  tip.append(h);
  rows.map((r) => ({ r, p: pf(r, SIZES[i]) })).filter((x) => x.p && x.p.size !== null && x.p.tps != null)
    .sort((a, b) => b.p.tps - a.p.tps).forEach(({ r, p }) => {
      const line = document.createElement("div"); line.className = "tip-row";
      const key = document.createElement("i"); key.style.background = tone(r);
      const v = document.createElement("b"); v.textContent = `${num(p.tps)} tok/s`;
      const n = document.createElement("span"); n.className = "faint"; n.textContent = ` ${name(r)} · first token ${num(p.seconds)} s`;
      line.append(key, v, n); tip.append(line);
    });
  if (tip.childElementCount === 1) { const e = document.createElement("div"); e.textContent = "no runs measured this length"; tip.append(e); }
  tip.style.display = "block";
  const left = (cx / W) * bb.width;
  tip.style.left = `${left + 12 + tip.offsetWidth > bb.width ? left - tip.offsetWidth - 12 : left + 12}px`;
  tip.style.top = "8px";
}

// ---------------------------------------------------------------- page

function render() {
  if (!root || !data) return;
  syncSelection();
  setHTML($("#runPanel", root), runPanel());
  setHTML($("#benchCharts", root), charts());
  setHTML($("#benchTable", root), table());
}

async function refresh() {
  if (!root) return;
  const el = root;
  let answer;
  try { answer = await api("/api/bench"); }
  catch (e) { if (root === el) setHTML($("#runPanel", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (root !== el) return;  // the page was left or shows another machine now
  data = answer;
  // drop picks that no longer exist
  plan.presets = plan.presets.filter((n) => data.presets.some((p) => p.name === n));
  plan.ollama = plan.ollama.filter((n) => data.ollama.some((m) => m.name === n));
  render();
}

function savePlan() { store.set("benchPlan", plan); }
function saveSel() { store.set(storeKey(), selected); }

let resizeObs = null;

export default {
  id: "bench", title: "Benchmark", icon: "gauge", scope: "target", interval: 4000,
  subtitle: () => "Compare llama.cpp presets and Ollama models on the same tests",
  mount(el) {
    root = el; data = selected = null; slot.clear();  // the last visit may have shown another machine
    el.innerHTML = `<section class="glass panel" id="runPanel"><div class="empty">Loading…</div></section>
      <section class="glass panel">
        <div class="panel-head"><h2>Results</h2><span class="hint">tick up to ${MAX_SERIES} runs to chart them</span><div class="spacer"></div>
          <button class="btn small" id="benchCsv">${icon("copy")}Copy as CSV</button>
          <button class="btn small ghost danger" id="benchClearAll">Clear all</button></div>
        <div id="benchCharts"></div><div style="position:relative"><div class="tip" id="barTip" style="display:none"></div></div>
        <div id="benchTable" style="margin-top:14px"></div></section>`;
    el.addEventListener("change", (e) => {
      const p = e.target.closest("[data-pick]");
      if (p) {
        const kind = p.dataset.pick, v = p.value;
        if (kind === "current") plan.current = p.checked;
        else {
          const list = kind === "preset" ? plan.presets : plan.ollama;
          if (p.checked && !list.includes(v)) list.push(v);
          if (!p.checked) list.splice(list.indexOf(v), 1);
        }
        savePlan(); render(); return;
      }
      const s = e.target.closest("[data-sel]");
      if (s) {
        if (s.checked && !selected.includes(s.dataset.sel)) selected.push(s.dataset.sel);
        if (!s.checked) selected = selected.filter((id) => id !== s.dataset.sel);
        saveSel(); render();
      }
    });
    el.addEventListener("click", async (e) => {
      const su = e.target.closest("[data-suite]");
      if (su) { plan.suite = su.dataset.suite; savePlan(); return render(); }
      if (e.target.closest("#benchRun")) {
        const targets = [...plan.presets.map((n) => ({ kind: "llama", preset: n })), ...plan.ollama.map((n) => ({ kind: "ollama", model: n }))];
        if (plan.current) targets.unshift({ kind: "current" });
        try { await api("/api/bench/run", { suite: plan.suite, targets }); emit("refresh"); setTimeout(refresh, 600); }
        catch (err) { toast(err.message); }
        return;
      }
      if (e.target.closest("#benchStop")) { await api("/api/bench/cancel", {}).catch((err) => toast(err.message)); return refresh(); }
      const d = e.target.closest("[data-del]");
      if (d) {
        if (!armed(d, "Delete")) return;
        await api("/api/bench/delete", { ids: [d.dataset.del] }).catch((err) => toast(err.message));
        return refresh();
      }
      const all = e.target.closest("#benchClearAll");
      if (all) { if (!armed(all, "Delete every result")) return; await api("/api/bench/clear", {}).catch((err) => toast(err.message)); return refresh(); }
      const c = e.target.closest("#benchCsv");
      if (c && data) copyText(csv(), c);
    });
    const barTipOn = (e) => { const row = e.target.closest(".hbar-row"); if (row) showBarTip(row); };
    const barTipOff = () => { const t = $("#barTip", el); if (t) t.style.display = "none"; };
    el.addEventListener("pointerover", barTipOn);
    el.addEventListener("focusin", barTipOn);
    el.addEventListener("pointerout", (e) => { if (e.target.closest(".hbar-row")) barTipOff(); });
    el.addEventListener("focusout", barTipOff);
    el.addEventListener("pointermove", (e) => { const svg = e.target.closest(".lchart"); if (svg) showLineTip(svg, e.clientX); });
    el.addEventListener("pointerout", (e) => {
      const svg = e.target.closest(".lchart");
      if (svg && !svg.contains(e.relatedTarget)) {
        svg.querySelector(".xhair").style.display = "none";
        svg.parentElement.querySelector(".tip").style.display = "none";
      }
    });
    resizeObs = new ResizeObserver(() => { if (data) setHTML($("#benchCharts", el), charts()); });
    resizeObs.observe($("#benchCharts", el));
    refresh();
  },
  unmount() { root = null; if (resizeObs) resizeObs.disconnect(); },
  refresh,
};

on("job-finished", () => { if (root) refresh(); });
