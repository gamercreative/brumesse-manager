// {text, path}: a block of log or command output.
import { esc } from "../core.js";

export default function log(d) {
  return `${d.path ? `<div class="hint" style="margin-bottom:6px"><code>${esc(d.path)}</code></div>` : ""}
    <pre style="max-height:420px">${esc(d.text || "(empty)")}</pre>`;
}
