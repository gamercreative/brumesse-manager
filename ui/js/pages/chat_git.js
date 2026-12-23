// What a chat with a repo has changed, above its conversation: the files, the result of the repo's
// check, and View diff, Open PR and Discard. Brumesse opens a pull request and never merges one.
import { api, $, esc, icon, toast, state, setHTML, armed } from "../core.js";

let bar = null;       // the element it draws in
let shown = null;     // {id, turns, chat} of the open chat; null: nothing to show
let stat = "";        // "a.py | 2 +-" lines and a summary
let diffText = null;  // the whole diff while it is open
let diffCut = false;
let loadedFor = "";   // the commit that stat belongs to
let epoch = 0;        // changes with the chat: an answer for the old one is dropped
let asking = false;   // a click is on its way

const ACTIVE = ["queued", "running", "waiting_approval"];
const lastCommit = () => [...shown.turns].reverse().find((t) => t.commit_sha) || null;

export function initGitBar(el) { bar = el; hideGitBar(); }

export function hideGitBar() {
  epoch += 1;
  shown = null; stat = ""; diffText = null; diffCut = false; loadedFor = ""; asking = false;
  if (bar) { bar.classList.add("hidden"); setHTML(bar, ""); }
}

// Called after every load of the open chat.
export function syncGitBar(chat, turns) {
  if (!bar) return;
  if (!chat || !chat.repo) { if (shown) hideGitBar(); return; }
  if (!shown || shown.id !== chat.id) hideGitBar();
  shown = { id: chat.id, chat, turns };
  bar.classList.remove("hidden");
  const commit = lastCommit();
  const sha = commit ? commit.commit_sha : "";
  if (sha !== loadedFor) loadStat(sha);
  render();
}

async function loadStat(sha) {
  const e = epoch, target = state.target, id = shown.id;
  loadedFor = sha;
  try {
    const d = await api(`/api/chat/diff?id=${encodeURIComponent(id)}&stat=1`);
    if (e !== epoch || target !== state.target || sha !== loadedFor) return;
    stat = String(d.stat || "");
    if (diffText !== null) loadDiff();
    render();
  } catch (err) {
    if (e === epoch && sha === loadedFor) loadedFor = null;  // the next poll tries again
  }
}

async function loadDiff() {
  const e = epoch, target = state.target;
  try {
    const d = await api(`/api/chat/diff?id=${encodeURIComponent(shown.id)}`);
    if (e !== epoch || target !== state.target) return;
    diffText = String(d.diff || "");
    diffCut = !!d.cut;
    render();
  } catch (err) {
    if (e === epoch) toast(err.message);
  }
}

function diffHTML() {
  const rows = diffText.split("\n").map((line) => {
    const cls = /^(\+\+\+|---|diff |index )/.test(line) ? "file" : line[0] === "+" ? "add" : line[0] === "-" ? "del"
      : line.startsWith("@@") ? "at" : "";
    return cls ? `<span class="${cls}">${esc(line)}</span>` : esc(line);
  }).join("\n");
  return `<pre class="chat-diff">${rows}</pre>${diffCut ? '<div class="hint">The diff is longer than this. The rest is on the branch.</div>' : ""}`;
}

function render() {
  const { chat, turns } = shown;
  const commit = lastCommit();
  const files = stat.split("\n").filter(Boolean);
  const total = files.length ? files[files.length - 1].trim() : "";
  const active = turns.some((t) => ACTIVE.includes(t.status));
  const working = !!chat.git_busy || asking;
  const check = commit && commit.check_status;
  const url = /^https:\/\//.test(chat.pr_url || "") ? chat.pr_url : "";
  const off = active || working ? "disabled" : "";
  const discard = $('[data-git="discard"]', bar);
  if (discard && discard.classList.contains("armed") && !off) return;  // it is asking for the second click

  setHTML(bar, `<div class="chat-git-row">
      <span class="chat-git-total">${esc(total || "No changes yet")}</span>
      ${check ? `<span class="pill ${check === "passed" ? "ok" : "bad"}">Check ${esc(check)}</span>` : ""}
      ${url ? `<a class="chat-git-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Pull request ${esc(url.split("/").pop())}</a>` : ""}
      <span class="chat-git-btns">${total ? `<button type="button" class="btn small" data-git="diff">${diffText === null ? "View diff" : "Hide diff"}</button>
      <button type="button" class="btn small" data-git="pr" ${off}>${working ? "Working…" : url ? "Update PR" : "Open PR"}</button>` : ""}
      <button type="button" class="btn small danger" data-git="discard" ${off}>Discard</button></span>
    </div>
    ${diffText !== null ? `<pre class="chat-diff-stat">${esc(files.slice(0, -1).join("\n"))}</pre>${diffHTML()}` : ""}`);
}

// Handles a click in the bar. `after`: {changed(), discarded()} of the chat page.
export async function clickGitBar(btn, after) {
  if (!shown || btn.disabled) return;
  const what = btn.dataset.git, id = shown.id, e = epoch;
  if (what === "diff") {
    if (diffText === null) return loadDiff();
    diffText = null;
    return render();
  }
  if (asking) return;
  if (what === "discard" && !armed(btn, "Discard the branch?")) return;
  asking = true;
  render();
  try {
    await api(what === "pr" ? "/api/chat/pr" : "/api/chat/discard", { id });
    if (e !== epoch) return;
    if (what === "discard") after.discarded(); else after.changed();
  } catch (err) {
    if (e === epoch) toast(err.message);
  } finally {
    if (e === epoch) { asking = false; render(); }
  }
}
