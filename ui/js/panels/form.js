// {title, groups: [{title, fields}], values, readonly, readonly_note, submit, buttons, saved_note}
// field: {key, label, type: text|number|select|toggle|checks, options: [{value, label}], hint,
//         placeholder, min, max, mono, wide}
// Option values travel as indexes, so a number stays a number when it comes back (values()).
import { esc, icon, $$ } from "../core.js";
import { list } from "./common.js";

const fields = (d) => list(d.groups).flatMap((g) => list(g.fields));

function input(f, v, off) {
  const dis = off ? " disabled" : "", name = esc(f.key);
  const opts = list(f.options);
  if (f.type === "toggle") {
    return `<label class="switch${f.wide ? " wide" : ""}"><input type="checkbox" name="${name}"${v ? " checked" : ""}${dis}>
      <span class="text">${esc(f.label)}${f.hint ? `<small>${esc(f.hint)}</small>` : ""}</span></label>`;
  }
  if (f.type === "checks") {
    const have = Array.isArray(v) ? v : [];
    return `<div class="field wide">${esc(f.label)}<div class="checks" style="margin-top:4px">${opts.map((o, i) =>
      `<label class="switch"><input type="checkbox" name="${name}" value="${i}"${have.includes(o.value) ? " checked" : ""}${dis}>
        <span class="text">${esc(o.label)}</span></label>`).join("")}</div></div>`;
  }
  let control;
  if (f.type === "select") {
    const all = opts.some((o) => o.value === v) || v === undefined || v === null ? opts : [...opts, { value: v, label: String(v) }];
    control = `<select name="${name}" data-extra="${all.length > opts.length ? 1 : 0}"${dis}>${all.map((o, i) =>
      `<option value="${i}"${o.value === v ? " selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
  } else {
    const num = f.type === "number";
    control = `<input name="${name}" type="${num ? "number" : "text"}"${f.mono ? ' class="mono"' : ""}
      value="${esc(v ?? "")}" placeholder="${esc(f.placeholder || "")}"${num && f.min != null ? ` min="${Number(f.min)}"` : ""}${num && f.max != null ? ` max="${Number(f.max)}"` : ""}${dis}>`;
  }
  return `<label class="field${f.wide ? " wide" : ""}">${esc(f.label)} ${control}${f.hint ? `<small class="faint">${esc(f.hint)}</small>` : ""}</label>`;
}

export default function form(d, panel) {
  const vals = d.values || {}, off = !!d.readonly;
  const groups = list(d.groups).map((g) => `<div class="group-title">${esc(g.title)}</div>${list(g.fields).map((f) => input(f, vals[f.key], off)).join("")}`).join("");
  const btns = off ? "" : list(d.buttons).map((b, i) =>
    `<button class="btn${b.primary ? " primary" : ""}" data-submit="${esc(panel.id)}" data-index="${i}">${b.icon ? icon(b.icon) : ""}${esc(b.label)}</button>`).join("");
  return `${d.title ? `<div class="panel-head"><h2>${esc(d.title)}</h2></div>` : ""}
    ${off && d.readonly_note ? `<div class="notice" style="margin-bottom:12px">${icon("lock")}<div>${esc(d.readonly_note)}</div></div>` : ""}
    <form class="fields" onsubmit="return false">${groups}</form>
    ${btns ? `<div class="btns" style="margin-top:16px">${btns}<span class="hint" data-msg></span></div>` : ""}`;
}

// The form's values, typed like the data it came from.
export function values(el, d) {
  const f = el.querySelector("form"), out = {};
  for (const field of fields(d)) {
    const opts = list(field.options);
    if (field.type === "checks") {
      out[field.key] = $$(`input[name="${CSS.escape(field.key)}"]:checked`, f).map((c) => (opts[Number(c.value)] || {}).value);
      continue;
    }
    const inp = f.elements[field.key];
    if (!inp) continue;
    if (field.type === "toggle") out[field.key] = inp.checked;
    else if (field.type === "number") out[field.key] = inp.value === "" ? null : Number(inp.value);
    else if (field.type === "select") {
      const i = Number(inp.value);
      out[field.key] = i < opts.length ? opts[i].value : (d.values || {})[field.key];  // the extra "current value" option
    } else out[field.key] = inp.value.trim();
  }
  return out;
}
