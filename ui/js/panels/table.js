// {columns: [{key, label, mono}], rows: [{cells: {key: text}, tags, sub: [lines], buttons}], empty}
import { esc } from "../core.js";
import { buttons, list, pills } from "./common.js";

export default function table(d) {
  const cols = list(d.columns), rows = list(d.rows);
  if (!rows.length) return `<div class="empty">${esc(d.empty || "Nothing here.")}</div>`;
  const hasButtons = rows.some((r) => list(r.buttons).length);
  return `<div class="table-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(c.label)}</th>`).join("")}${hasButtons ? "<th></th>" : ""}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map((c, i) => {
      const v = esc((r.cells || {})[c.key]);
      const extra = i === 0 ? `${list(r.tags).length ? " " + pills(r.tags) : ""}${list(r.sub).length
        ? `<div class="hint" style="margin-top:3px">${list(r.sub).map(esc).join("<br>")}</div>` : ""}` : "";
      return `<td>${c.mono ? `<span class="mono">${v}</span>` : v}${extra}</td>`;
    }).join("")}${hasButtons ? `<td><div class="btns">${buttons(r.buttons)}</div></td>` : ""}</tr>`).join("")}</tbody></table></div>`;
}
