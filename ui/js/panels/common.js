// Pieces every panel renderer shares. Panel data may come from a linked machine, so every string
// goes through esc(), icons through the allow-listed icon(), and classes only from fixed choices.
import { esc, icon, can, busy, targetName } from "../core.js";

const TONES = { ok: "ok", bad: "bad", warn: "warn", accent: "accent" };
export const tone = (t) => TONES[t] || "";

// {action, label, icon, primary, danger, confirm} runs an action; {do, arg, ...} runs one with an
// argument; {page, label} opens a page. Anything else renders nothing.
export function button(b, small = true) {
  if (!b || typeof b !== "object") return "";
  const cls = `btn${small ? " small" : ""}${b.primary ? " primary" : ""}${b.danger ? " danger" : ""}`;
  const inner = `${b.icon ? icon(b.icon) : ""}${esc(b.label)}`;
  const confirm = b.confirm ? ` data-confirm="${esc(b.confirm)}"` : "";
  if (b.page) return `<button class="${cls}" data-page="${esc(b.page)}">${inner}</button>`;
  const name = b.action || b.do;
  if (!name) return "";
  const allowed = can(name), off = !allowed || busy() ? " disabled" : "";
  const title = allowed ? "" : ` title="Only on ${esc(targetName())} itself"`;
  return b.action
    ? `<button class="${cls}" data-action="${esc(name)}"${confirm}${off}${title}>${inner}</button>`
    : `<button class="${cls}" data-do="${esc(name)}" data-arg="${esc(b.arg)}"${confirm}${off}${title}>${inner}</button>`;
}

export const buttons = (list) => (Array.isArray(list) ? list : []).map((b) => button(b)).join("");

export const pill = (t) => `<span class="pill ${t.accent ? "accent" : tone(t.tone)}">${t.icon ? icon(t.icon) + " " : ""}${esc(t.text)}</span>`;
export const pills = (list) => (Array.isArray(list) ? list : []).map(pill).join(" ");
export const list = (x) => (Array.isArray(x) ? x : []);
