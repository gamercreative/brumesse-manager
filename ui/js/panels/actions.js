// {items: [{title, text, lines, tone, on, buttons}]}: notices and switches with their buttons.
// An item with a tone renders as a banner (alerts); otherwise as a block inside the panel.
import { esc, icon } from "../core.js";
import { buttons, list } from "./common.js";

export default function actions(d) {
  return list(d.items).map((i) => {
    const body = `${i.text ? `<div class="hint" style="margin-bottom:10px">${esc(i.text)}</div>` : ""}
      ${list(i.lines).length ? `<ul>${list(i.lines).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : ""}
      <div class="btns">${buttons(i.buttons)}</div>`;
    if (i.tone) return `<div class="banner glass"><h3>${icon("alert")} ${esc(i.title)}</h3>${body}</div>`;
    return `<div style="font-weight:600;margin-bottom:4px;display:flex;gap:8px;align-items:center">
      ${i.on === undefined ? "" : `<span class="dot ${i.on ? "on" : ""}"></span>`}${esc(i.title)}</div>${body}`;
  }).join(`<div style="height:12px"></div>`);
}
