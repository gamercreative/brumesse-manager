// {items: [{label, value, tone, hint}]}: a short list of facts.
import { esc } from "../core.js";
import { list, tone } from "./common.js";

export default function stats(d) {
  return `<dl class="kv">${list(d.items).map((i) => `<dt>${esc(i.label)}</dt><dd>${i.tone
    ? `<span class="pill ${tone(i.tone)}">${esc(i.value)}</span>` : esc(i.value)}${i.hint ? ` <span class="hint">${esc(i.hint)}</span>` : ""}</dd>`).join("")}</dl>`;
}
