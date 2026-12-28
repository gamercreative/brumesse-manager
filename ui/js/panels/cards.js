// {items: [{title, icon, on, busy, needs, detail, buttons}]}: one card per agent, engine or service.
import { esc, icon } from "../core.js";
import { buttons, list } from "./common.js";

const sign = (c) => (!c.on ? "" : c.needs ? "bad" : c.busy ? "busy" : "on");  // needs: it waits for your answer

export default function cards(d) {
  return `<div class="grid">${list(d.items).map((c) => `<div class="card glass ${c.on ? "running" : ""}">
    <div class="top"><div class="tile">${icon(c.icon)}</div><div class="name">${esc(c.title)}</div>
      <div class="spacer"></div><span class="dot ${sign(c)}"></span></div>
    <div class="detail">${esc(c.detail)}</div>
    <div class="btns">${buttons(c.buttons)}</div></div>`).join("")}</div>`;
}
