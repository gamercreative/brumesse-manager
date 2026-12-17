// {value: 0-100 or null, label, hot, stats: [{label, value}], tags: [{text, icon, accent}], empty, note}
import { esc } from "../core.js";
import { list, pills } from "./common.js";

export default function meter(d) {
  const v = Number.isFinite(d.value) ? Math.max(0, Math.min(100, d.value)) : 0;
  return `<div class="meter ${d.hot ? "hot" : ""}"><i style="width:${v}%"></i></div>
    ${d.label ? `<div class="hint" style="margin-top:6px">${esc(d.label)}</div>` : ""}
    <div class="stats" style="margin-top:14px">${list(d.stats).map((s) => `<div><b>${esc(s.value)}</b><span>${esc(s.label)}</span></div>`).join("")}</div>
    <div class="btns" style="margin-top:12px">${pills(d.tags) || `<span class="hint">${esc(d.empty)}</span>`}</div>
    ${d.note ? `<div class="hint" style="margin-top:10px">${esc(d.note)}</div>` : ""}`;
}
