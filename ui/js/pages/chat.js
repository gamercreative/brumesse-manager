import { api, $, esc, icon, toast, store, setHTML, state, isRemote, targetName } from "../core.js";
import { splitBlocks } from "../lib/format.js";
import { filterChats, ordinal, queuePlaces } from "../lib/chats.js";
import { initGitBar, hideGitBar, syncGitBar, clickGitBar } from "./chat_git.js";

let root = null;
let pollTimer = null;
let pageEpoch = 0;
let threadEpoch = 0;

let meta = { agents: [], repos: [], chats: [], queue: null };
let openId = null;
let turns = [];
let lastSeq = 0;      // the newest event we have
let lastRev = null;   // the newest change of a turn we have; null before the first load
let seenSeq = new Set();
let turnViews = new Map();
let sending = false;
let failedSend = null;
let threadLoad = null;  // the newest load of a thread: {te, done}
let lastRenderedEmpty = null;
let renaming = null;    // {cid, title, saving} while the title of the open chat is being edited
let query = "";         // what the search box holds
let found = null;       // the machine's answer to it, null until it is there
let searching = false;
let searchTimer = null;
let room = null;        // watches how much room the messages have

function makeKey() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return "k-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

// Full light only for what waits for you. What failed is over: an empty ring, and the list says it in a word.
function dotClass(status) {
  if (status === "waiting_approval") return "bad";
  if (status === "running" || status === "queued") return "busy";
  return status === "done" ? "on" : "";
}

const LIST_WORDS = { waiting_approval: "needs you", running: "working", failed: "failed", interrupted: "interrupted", stopped: "stopped" };

function statusLabel(status) {
  return {
    queued: "Queued",
    running: "Working…",
    waiting_approval: "Waiting for approval",
    done: "Done",
    failed: "Failed",
    stopped: "Stopped",
    interrupted: "Interrupted",
  }[status] || "";
}

function agentLabel(name) {
  const a = (meta.agents || []).find((x) => x.name === name);
  return a ? a.label : name;
}

function selectedAgentName() {
  const agents = meta.agents || [];
  const saved = store.get("chat.agent", "hermes");
  if (agents.some((a) => a.name === saved)) return saved;
  return agents.length ? agents[0].name : "hermes";
}

function selectedAgentObj() {
  const name = selectedAgentName();
  return (meta.agents || []).find((a) => a.name === name) || null;
}

// The modes of the chosen agent; none when it has nothing to choose (Hermes).
function selectedModes() {
  const agent = selectedAgentObj();
  return (agent && agent.modes) || [];
}

function selectedModeId() {
  const modes = selectedModes();
  const saved = store.get("chat.mode", "edit");
  if (modes.some((m) => m.id === saved)) return saved;
  return modes.length ? modes[0].id : "";
}

function selectedRepoName() {
  const repos = meta.repos || [];
  const saved = store.get("chat.repo", "");
  if (repos.some((r) => r.name === saved)) return saved;
  return repos.length ? repos[0].name : "";
}

function currentActiveTurn() {
  return turns.find((t) => t.status === "running" || t.status === "waiting_approval")
    || turns.find((t) => t.status === "queued")
    || null;
}

// A button that copies `text`; main.js handles the click. The caller can change dataset.copy later.
function copyButton(text, label) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn small ghost chat-copy";
  b.title = b.ariaLabel = label;
  b.innerHTML = icon("copy");
  b.dataset.copy = text;
  return b;
}

// Uses textContent for everything that came from an agent or a person, so it can never inject HTML.
function fillFormattedText(container, text) {
  container.textContent = "";
  for (const block of splitBlocks(text)) {
    if (block.type === "prose") {
      const prose = document.createElement("div");
      prose.className = "chat-prose";
      prose.textContent = block.text;
      container.appendChild(prose);
      continue;
    }
    const box = document.createElement("div");
    box.className = "chat-code";
    const bar = document.createElement("div");
    bar.className = "chat-code-bar";
    const lang = document.createElement("span");
    lang.textContent = block.lang;
    bar.append(lang, copyButton(block.text, "Copy code"));
    const pre = document.createElement("pre");
    pre.textContent = block.text;
    box.append(bar, pre);
    container.appendChild(box);
  }
}

const isRunning = (chat) => !!(meta.queue && meta.queue.running && meta.queue.running.chat_id === chat.id);

// The place of a chat's next message, unless one of its messages is being answered right now.
const placePill = (chat) => chat.queue_pos && !isRunning(chat)
  ? `<span class="pill warn">${esc(ordinal(chat.queue_pos))} in line</span>` : "";

function renderList() {
  if (!root) return;
  const box = $("#chatList", root);
  const empty = (text) => setHTML(box, `<div class="empty" style="padding:18px 8px">${text}</div>`);
  if (!meta.chats.length) return empty("No chats yet.");
  const hits = filterChats(meta.chats, query, found);
  if (!hits.length) return empty(searching ? "Searching…" : "No chat matches.");
  const html = hits.map(({ chat: c, snippet }) => {
    const sel = c.id === openId ? " sel" : "";
    const repoTag = c.repo ? `<span>· ${esc(c.repo)}</span>` : "";
    const word = LIST_WORDS[c.status] ? `<span>· ${LIST_WORDS[c.status]}</span>` : "";
    return `<button type="button" class="chat-item${sel}" data-chat="${esc(c.id)}">
      <div class="chat-item-top"><span class="dot ${dotClass(c.status)}"></span><span class="chat-item-title">${esc(c.title || "New chat")}</span></div>
      ${snippet ? `<div class="chat-item-snippet">${esc(snippet)}</div>` : ""}
      <div class="chat-item-meta"><span>${esc(agentLabel(c.agent))}</span>${repoTag}${word}${placePill(c)}</div>
    </button>`;
  }).join("");
  setHTML(box, html);
}

// Titles match while you type. The machine also looks inside the messages, once you pause.
function setSearch(text) {
  query = text;
  found = null;
  clearTimeout(searchTimer);
  searching = !!query.trim();
  if (searching) searchTimer = setTimeout(searchMessages, 250);
  renderList();
}

async function searchMessages() {
  const pe = pageEpoch, target = state.target, asked = query;
  let answer = null;
  try { answer = (await api(`/api/chat/search?q=${encodeURIComponent(asked.trim())}`)).found; }
  catch (e) { /* an older Brumesse on that machine: the titles still match */ }
  if (!root || pe !== pageEpoch || target !== state.target || asked !== query) return;
  found = answer;
  searching = false;
  renderList();
}

function startRename() {
  const chat = meta.chats.find((c) => c.id === openId);
  if (!chat) return;
  renaming = { cid: chat.id, title: chat.title || "" };
  renderHead();
  const input = $("#chatTitle", root);
  input.focus();
  input.select();
}

function endRename() {
  renaming = null;
  renderHead();
}

async function saveRename() {
  if (!renaming || renaming.saving) return;
  const job = renaming, target = state.target;
  const title = $("#chatTitle", root).value.trim();
  if (!title || title === job.title) return endRename();
  job.saving = true;
  try {
    const saved = (await api("/api/chat/rename", { id: job.cid, title })).title;
    if (!root || target !== state.target) return;
    const chat = meta.chats.find((c) => c.id === job.cid);
    if (chat) chat.title = saved;
    if (renaming === job) endRename();
    renderList();
  } catch (e) {
    job.saving = false;
    if (!root || target !== state.target) return;
    toast(e.message === "not found" ? `${targetName()} needs a newer Brumesse to rename chats.` : e.message);
  }
}

function renderHead() {
  if (!root) return;
  const head = $("#chatHead", root);
  if (openId === null) {
    const agents = meta.agents || [];
    const agentName = selectedAgentName();
    const agentObj = selectedAgentObj();
    const needsRepo = !!(agentObj && agentObj.needs_repo);
    const repoName = selectedRepoName();
    const modes = selectedModes();
    const modeId = selectedModeId();

    const agentOpts = agents.length
      ? agents.map((a) => `<option value="${esc(a.name)}" ${a.name === agentName ? "selected" : ""}>${esc(a.label)}${a.available ? "" : " (unavailable)"}</option>`).join("")
      : '<option value="hermes">Hermes</option>';
    const repoOpts = (meta.repos || []).length
      ? meta.repos.map((r) => `<option value="${esc(r.name)}" ${r.name === repoName ? "selected" : ""}>${esc(r.name)} (${esc(r.base)})</option>`).join("")
      : '<option value="">No repositories configured</option>';
    const modeOpts = modes.map((m) => `<option value="${esc(m.id)}" ${m.id === modeId ? "selected" : ""}>${esc(m.label)}</option>`).join("");
    const warn = agentObj && !agentObj.available && agentObj.reason
      ? `<span class="hint" style="color:var(--warn)">${esc(agentObj.reason)}</span>` : "";

    setHTML(head, `<div class="chat-pickers">
      <label class="field">Agent<select id="pickAgent">${agentOpts}</select></label>
      ${needsRepo ? `<label class="field">Repository<select id="pickRepo">${repoOpts}</select></label>` : ""}
      ${modes.length ? `<label class="field">Mode<select id="pickMode">${modeOpts}</select></label>` : ""}
      ${warn}
    </div>`);
    return;
  }

  const chat = meta.chats.find((c) => c.id === openId);
  if (!chat) {
    setHTML(head, '<div class="chat-head-title">Chat</div>');
    return;
  }
  const agent = (meta.agents || []).find((a) => a.name === chat.agent);
  const mode = agent && (agent.modes || []).length ? chat.mode : "";
  const active = currentActiveTurn();
  if (renaming) {  // the same markup on every poll, so what is being typed stays
    setHTML(head, `<input id="chatTitle" class="chat-title-input" aria-label="Chat title" maxlength="100" value="${esc(renaming.title)}">
      <button type="button" class="btn small primary" id="chatTitleSave">Save</button>
      <button type="button" class="btn small" id="chatTitleCancel">Cancel</button>`);
    return;
  }
  let badge = placePill(chat);
  if (badge) {
    // waiting in line says more than "Queued"
  } else if (active) {
    badge = `<span class="pill warn"><span class="dot ${dotClass(active.status)}"></span>${esc(statusLabel(active.status))}</span>`;
  } else if (chat.status) {
    const cls = chat.status === "done" ? "ok" : (chat.status === "failed" || chat.status === "interrupted" ? "bad" : "");
    badge = `<span class="pill ${cls}">${esc(statusLabel(chat.status))}</span>`;
  }
  setHTML(head, `<div class="chat-head-title">${esc(chat.title || "New chat")}</div>
    <button type="button" class="btn small ghost icon" id="chatRename" title="Rename" aria-label="Rename">${icon("edit")}</button>
    <span class="pill">${esc(agentLabel(chat.agent))}</span>
    ${chat.repo ? `<span class="pill">${esc(chat.repo)}</span>` : ""}
    ${mode ? `<span class="pill">${esc(mode)}</span>` : ""}
    ${badge}`);
}

// A message that couldn't be sent is only offered again in its own chat.
function failedHere() {
  return failedSend && failedSend.cid === openId ? failedSend : null;
}

function updateComposerButtons() {
  if (!root) return;
  const input = $("#chatInput", root);
  const actBtn = $("#chatActBtn", root);
  const queueBtn = $("#chatQueueBtn", root);
  const retryBar = $("#chatRetryBar", root);
  const retryMsg = $("#chatRetryMsg", root);
  const retryBtn = $("#chatRetryBtn", root);
  if (!input || !actBtn) return;

  const hasText = input.value.trim().length > 0;
  const active = openId !== null ? currentActiveTurn() : null;

  if (active) {
    actBtn.className = "btn danger";
    actBtn.dataset.mode = "stop";
    actBtn.disabled = false;
    setHTML(actBtn, `${icon("stop")}Stop`);
    if (queueBtn) {
      queueBtn.classList.toggle("hidden", !hasText);
      queueBtn.disabled = sending || !hasText;
    }
  } else {
    actBtn.className = "btn primary";
    actBtn.dataset.mode = "send";
    actBtn.disabled = sending || !hasText;
    setHTML(actBtn, `${icon("play")}Send`);
    if (queueBtn) queueBtn.classList.add("hidden");
  }

  const failed = failedHere();
  if (failed) {
    retryBar.classList.remove("hidden");
    retryMsg.textContent = failed.error || "Send failed.";
    retryBtn.disabled = sending;
  } else {
    retryBar.classList.add("hidden");
  }
}

function createTurnView(turn) {
  const wrap = document.createElement("div");
  wrap.className = "chat-turn";
  wrap.dataset.turnId = turn.id;

  const userMsg = document.createElement("div");
  userMsg.className = "chat-msg user";
  const userBody = document.createElement("div");
  userBody.className = "chat-body";
  fillFormattedText(userBody, turn.prompt);
  userMsg.append(userBody, copyButton(turn.prompt || "", "Copy message"));

  const agentMsg = document.createElement("div");
  agentMsg.className = "chat-msg agent";

  const toolsDetails = document.createElement("details");
  toolsDetails.className = "chat-tools hidden";
  const toolsSummary = document.createElement("summary");
  const toolsList = document.createElement("div");
  toolsList.className = "chat-tools-list";
  toolsDetails.append(toolsSummary, toolsList);

  const bodyEl = document.createElement("div");
  bodyEl.className = "chat-body";

  const notesEl = document.createElement("div");
  notesEl.className = "chat-notes hidden";

  const approvalEl = document.createElement("div");
  approvalEl.className = "chat-approval hidden";

  const statusEl = document.createElement("div");
  statusEl.className = "chat-turn-status hidden";

  const copyEl = copyButton("", "Copy answer");
  copyEl.classList.add("hidden");

  agentMsg.append(toolsDetails, bodyEl, notesEl, approvalEl, statusEl, copyEl);
  wrap.append(userMsg, agentMsg);

  return {
    el: wrap,
    toolsDetails,
    toolsSummary,
    toolsList,
    bodyEl,
    notesEl,
    approvalEl,
    statusEl,
    copyEl,
    toolCount: 0,
    toolResultCount: 0,
    textChunks: [],
    renderedBody: null,
    renderedStatus: null,
    renderedApproval: null,
  };
}

function appendEventToView(tv, ev) {
  if (ev.kind === "tool" || ev.kind === "tool_result") {
    if (ev.kind === "tool") tv.toolCount += 1;
    else tv.toolResultCount += 1;
    const n = Math.max(tv.toolCount, tv.toolResultCount);
    tv.toolsSummary.textContent = `Used ${n} tool${n === 1 ? "" : "s"}`;
    tv.toolsDetails.classList.remove("hidden");
    const row = document.createElement("div");
    row.className = "chat-tool-row";
    row.textContent = (ev.kind === "tool_result" ? "→ " : "") + String(ev.text || "");
    tv.toolsList.appendChild(row);
    return;
  }
  if (ev.kind === "text") {
    tv.textChunks.push(String(ev.text || ""));
    return;
  }
  if (ev.kind === "status" || ev.kind === "warning" || ev.kind === "check") {
    const note = document.createElement("div");
    note.className = "chat-note " + (ev.kind === "warning" ? "warn" : ev.kind === "check" ? "check" : "");
    note.textContent = String(ev.text || "");
    tv.notesEl.appendChild(note);
    tv.notesEl.classList.remove("hidden");
  }
}

function syncApproval(tv, turn) {
  const approval = turn.status === "waiting_approval" && turn.approval ? turn.approval : null;
  const sig = approval ? JSON.stringify(approval) : "";
  if (sig === tv.renderedApproval) return;
  tv.renderedApproval = sig;
  tv.approvalEl.textContent = "";
  if (!approval) {
    tv.approvalEl.classList.add("hidden");
    return;
  }
  tv.approvalEl.classList.remove("hidden");

  const title = document.createElement("strong");
  title.textContent = approval.description ? `Approval required: ${approval.description}` : "Approval required";
  tv.approvalEl.appendChild(title);

  if (approval.command) {
    const pre = document.createElement("pre");
    pre.textContent = String(approval.command);
    tv.approvalEl.appendChild(pre);
  }

  const btns = document.createElement("div");
  btns.className = "btns";
  const allowBtn = document.createElement("button");
  allowBtn.type = "button";
  allowBtn.className = "btn small primary";
  allowBtn.textContent = "Allow once";
  allowBtn.dataset.approveTurn = turn.id;
  allowBtn.dataset.requestId = approval.request_id || approval.prompt_id || "";
  allowBtn.dataset.choice = "once";

  const denyBtn = document.createElement("button");
  denyBtn.type = "button";
  denyBtn.className = "btn small danger";
  denyBtn.textContent = "Deny";
  denyBtn.dataset.approveTurn = turn.id;
  denyBtn.dataset.requestId = approval.request_id || approval.prompt_id || "";
  denyBtn.dataset.choice = "deny";

  btns.append(allowBtn, denyBtn);
  if (approval.expires) {
    const until = document.createElement("span");
    until.className = "hint";
    until.textContent = `Denied automatically at ${new Date(approval.expires * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    btns.append(until);
  }
  tv.approvalEl.appendChild(btns);
}

function syncTurnView(tv, turn, place) {
  const displayText = turn.answer !== null && turn.answer !== undefined && turn.answer !== ""
    ? String(turn.answer)
    : tv.textChunks.join("");
  if (displayText !== tv.renderedBody) {
    tv.renderedBody = displayText;
    fillFormattedText(tv.bodyEl, displayText);
    tv.copyEl.dataset.copy = displayText;
    tv.copyEl.classList.toggle("hidden", !displayText);
  }

  syncApproval(tv, turn);

  const stKey = `${turn.status}|${turn.error || ""}|${turn.stop ? 1 : 0}|${place || ""}|${turn.commit_sha || ""}`;
  if (stKey !== tv.renderedStatus) {
    tv.renderedStatus = stKey;
    tv.statusEl.textContent = "";
    tv.statusEl.className = "chat-turn-status";

    if (turn.status === "queued") {
      tv.statusEl.textContent = place ? `Queued (${ordinal(place)} in line)` : "Queued";
    } else if (turn.status === "running") {
      const sp = document.createElement("div");
      sp.className = "spinner";
      const lbl = document.createElement("span");
      lbl.textContent = turn.stop ? "Stopping…" : "Working…";
      tv.statusEl.append(sp, lbl);
    } else if (turn.status === "waiting_approval") {
      tv.statusEl.textContent = "Waiting for approval…";
    } else if (turn.status === "stopped") {
      tv.statusEl.textContent = statusLabel(turn.status);
    } else if (turn.status === "failed" || turn.status === "interrupted") {
      tv.statusEl.classList.add("bad");
      tv.statusEl.textContent = statusLabel(turn.status) + (turn.error ? `: ${turn.error}` : "");
    } else if (!turn.commit_sha) {
      tv.statusEl.classList.add("hidden");
    }
    if (turn.commit_sha) {
      const saved = document.createElement("span");
      saved.textContent = `Committed as ${String(turn.commit_sha).slice(0, 7)}`;
      tv.statusEl.append(saved);
    }
  }
}

function renderEmptyStream(msg) {
  if (!root) return;
  const stream = $("#chatStream", root);
  if (lastRenderedEmpty === msg && !turnViews.size) return;
  lastRenderedEmpty = msg;
  stream.textContent = "";
  const div = document.createElement("div");
  div.className = "empty";
  div.textContent = msg;
  stream.appendChild(div);
}

const nearEnd = (el) => el.scrollHeight - el.scrollTop - el.clientHeight <= 40;

// The bar with the changes arrives after the messages and takes some of their room. Whoever was at the end
// stays there, or the question that waits for you would end up out of sight.
function keepEnd(stream) {
  let end = true, height = 0;
  // A scroll that is told together with the new size says nothing about where the reader was before it.
  stream.addEventListener("scroll", () => { if (stream.clientHeight === height) end = nearEnd(stream); });
  room = new ResizeObserver(() => { height = stream.clientHeight; if (end) stream.scrollTop = stream.scrollHeight; });
  room.observe(stream);
}

function renderStream(newTurns, newEvents, forceScroll) {
  if (!root) return;
  const stream = $("#chatStream", root);
  const atBottom = forceScroll || nearEnd(stream);

  if (openId === null) {
    return renderEmptyStream("Choose an agent above and write a message below to start a new chat.");
  }
  if (!newTurns.length) {
    return renderEmptyStream("Send a message below to start.");
  }
  if (lastRenderedEmpty !== null) {
    stream.textContent = "";
    lastRenderedEmpty = null;
  }

  for (const t of newTurns) {
    if (!turnViews.has(t.id)) {
      const tv = createTurnView(t);
      turnViews.set(t.id, tv);
      stream.appendChild(tv.el);
    }
  }
  for (const ev of newEvents) {
    if (seenSeq.has(ev.seq)) continue;
    seenSeq.add(ev.seq);
    const tv = turnViews.get(ev.turn_id);
    if (tv) appendEventToView(tv, ev);
  }
  const places = queuePlaces(meta.queue);
  for (const t of newTurns) {
    const tv = turnViews.get(t.id);
    if (tv) syncTurnView(tv, t, places.get(t.id));
  }

  if (atBottom) stream.scrollTop = stream.scrollHeight;
}

function resetStreamState() {
  lastSeq = 0;
  lastRev = null;
  seenSeq = new Set();
  turnViews = new Map();
  turns = [];
  lastRenderedEmpty = null;
  const stream = root && $("#chatStream", root);
  if (stream) stream.textContent = "";
}

// The only place that changes which chat is open: what was still loading for the old one is stale.
function setOpen(cid) {
  openId = cid;
  renaming = null;
  threadEpoch += 1;
  hideGitBar();
  resetStreamState();
}

function scheduleNextPoll() {
  clearTimeout(pollTimer);
  if (!root) return;
  const active = openId !== null && currentActiveTurn() !== null;
  pollTimer = setTimeout(pollOnce, active ? 1500 : 5000);
}

async function fetchMeta(pe, target) {
  const d = await api("/api/chat");
  if (!root || pe !== pageEpoch || target !== state.target) return false;
  meta = {
    agents: d.agents || [],
    repos: d.repos || [],
    chats: d.chats || [],
    queue: d.queue || null,
  };
  return true;
}

// Loads of one chat run one after the other, so a refresh asked for while a poll is out (after
// sending or approving) isn't lost. Another chat never waits for the old one.
function fetchThread(pe, te, target, cid, forceScroll = false) {
  if (!cid || te !== threadEpoch) return Promise.resolve();
  const before = threadLoad && threadLoad.te === te ? threadLoad.done : Promise.resolve();
  threadLoad = { te, done: before.then(() => loadThread(pe, te, target, cid, forceScroll)) };
  return threadLoad.done;
}

// Fetch only what is new: events after lastSeq, and turns that changed after lastRev.
async function loadThread(pe, te, target, cid, forceScroll) {
  const current = () => root && pe === pageEpoch && te === threadEpoch && target === state.target;
  let more = true;
  try {
    while (more) {
      if (!current()) return;
      const from = lastSeq;
      const since = lastRev === null ? "" : `&since=${lastRev}`;
      const d = await api(`/api/chat/thread?id=${encodeURIComponent(cid)}&after=${from}${since}`);
      if (!current()) return;
      const byId = new Map(turns.map((t) => [t.id, t]));
      for (const t of d.turns || []) byId.set(t.id, t);
      turns = [...byId.values()];
      lastRev = d.rev ?? null;
      lastSeq = Math.max(from, d.last || 0);
      more = !!d.more && lastSeq > from;
      renderStream(turns, d.events || [], forceScroll);
      if (!more) syncGitBar(d.chat, turns);
    }
    renderHead();
    updateComposerButtons();
  } catch (e) {
    if (!current() || e.status !== 404) return;  // anything else: the next poll tries again
    setOpen(null);
    renderList();
    renderHead();
    renderStream([], [], false);
    updateComposerButtons();
  }
}

async function pollOnce() {
  if (!root) return;
  const pe = pageEpoch;
  const target = state.target;
  try {
    const ok = await fetchMeta(pe, target);
    if (!ok) return;
    if (openId !== null && !meta.chats.some((c) => c.id === openId)) {
      setOpen(meta.chats.length ? meta.chats[0].id : null);
    }
    renderList();
    renderHead();
    if (openId !== null) {
      await fetchThread(pe, threadEpoch, target, openId);
    } else {
      renderStream([], [], false);
      updateComposerButtons();
    }
  } catch (e) {
    if (!root || pe !== pageEpoch || target !== state.target) return;
  } finally {
    if (root && pe === pageEpoch && target === state.target) scheduleNextPoll();
  }
}

async function initLoad() {
  const pe = pageEpoch;
  const target = state.target;
  try {
    const ok = await fetchMeta(pe, target);
    if (!ok) return;
    const saved = store.get("chat.open." + target, null);
    if (saved && meta.chats.some((c) => c.id === saved)) setOpen(saved);
    else setOpen(meta.chats.length ? meta.chats[0].id : null);
    renderList();
    renderHead();
    if (openId !== null) {
      await fetchThread(pe, threadEpoch, target, openId, true);
    } else {
      renderStream([], [], false);
    }
    updateComposerButtons();
  } catch (e) {
    if (!root || pe !== pageEpoch || target !== state.target) return;
    renderEmptyStream(e.message || "Could not load chat.");
  } finally {
    if (root && pe === pageEpoch && target === state.target) scheduleNextPoll();
  }
}

function selectChat(cid) {
  if (cid === openId && cid !== null) return;
  setOpen(cid);
  store.set("chat.open." + state.target, cid);
  renderList();
  renderHead();
  updateComposerButtons();
  if (cid === null) {
    renderStream([], [], false);
    const input = $("#chatInput", root);
    if (input) input.focus();
  } else {
    fetchThread(pageEpoch, threadEpoch, state.target, cid, true).then(() => scheduleNextPoll());
  }
}

async function sendMessage(isRetry = false) {
  if (!root || sending) return;
  const input = $("#chatInput", root);
  if (!input) return;
  const failed = isRetry ? failedHere() : null;
  if (isRetry && !failed) return;
  const text = failed ? failed.text : input.value;
  if (!text.trim()) return;

  const key = failed ? failed.key : makeKey();
  const pe = pageEpoch;
  const target = state.target;

  let cid = openId, te;
  sending = true;
  updateComposerButtons();
  try {
    if (cid === null) {
      const agent = selectedAgentName();
      const agentObj = selectedAgentObj();
      const repo = agentObj && agentObj.needs_repo ? selectedRepoName() : null;
      const mode = selectedModeId();
      const created = await api("/api/chat/new", { agent, repo, mode });
      if (!root || pe !== pageEpoch || target !== state.target) return;
      cid = created.id;
      setOpen(cid);
      store.set("chat.open." + target, cid);
    }
    te = threadEpoch;
    await api("/api/chat/send", { id: cid, text, key });
    if (!root || pe !== pageEpoch || target !== state.target) return;
    if (input.value === text) input.value = "";  // keep what was typed while this was on its way
    if (failedSend && failedSend.cid === cid) failedSend = null;
  } catch (e) {
    if (!root || pe !== pageEpoch || target !== state.target) return;
    failedSend = { cid, text, key, error: e.message || "Send failed" };
    toast(failedSend.error);
    return;
  } finally {
    // The server has it, so the next message can go. Waiting for the refresh below would swallow it.
    sending = false;
    if (root && pe === pageEpoch && target === state.target) updateComposerButtons();
  }
  try {
    if (!await fetchMeta(pe, target)) return;
    renderList();
    await fetchThread(pe, te, target, cid, true);
  } catch (e) { /* the next poll shows it */ }
  if (root && pe === pageEpoch && target === state.target) scheduleNextPoll();
}

async function stopActiveTurn() {
  const active = currentActiveTurn();
  if (!active || !root) return;
  const pe = pageEpoch;
  const te = threadEpoch;
  const target = state.target;
  const cid = openId;
  try {
    await api("/api/chat/stop", { turn: active.id });
    if (!root || pe !== pageEpoch || target !== state.target) return;
    await fetchMeta(pe, target);
    if (!root || pe !== pageEpoch || target !== state.target) return;
    renderList();
    await fetchThread(pe, te, target, cid, false);
    scheduleNextPoll();
  } catch (e) {
    if (root && pe === pageEpoch && target === state.target) toast(e.message);
  }
}

async function sendApproval(btn) {
  const pe = pageEpoch;
  const te = threadEpoch;
  const target = state.target;
  const cid = openId;
  const turn = btn.dataset.approveTurn;
  const request_id = btn.dataset.requestId;
  const choice = btn.dataset.choice;
  btn.disabled = true;
  try {
    await api("/api/chat/approve", { turn, request_id, choice });
    if (!root || pe !== pageEpoch || target !== state.target) return;
    await fetchThread(pe, te, target, cid, false);
    scheduleNextPoll();
  } catch (e) {
    if (root && pe === pageEpoch && target === state.target) {
      btn.disabled = false;
      toast(e.message);
    }
  }
}

export default {
  id: "chat",
  title: "Chat",
  icon: "chat",
  scope: "target",
  subtitle: () => isRemote() ? `Chat on ${targetName()}` : "Run Hermes and Qwen Code on this machine",
  mount(el) {
    root = el;
    pageEpoch += 1;
    clearTimeout(pollTimer);
    meta = { agents: [], repos: [], chats: [], queue: null };
    sending = false;
    failedSend = null;
    query = "";
    found = null;
    searching = false;
    initGitBar(null);
    setOpen(null);

    el.innerHTML = `<div class="chat-layout">
      <aside class="glass chat-side">
        <div class="chat-side-head">
          <h2>Chats</h2>
          <div class="spacer"></div>
          <button type="button" class="btn small primary" id="newChatBtn">${icon("plus")}New</button>
        </div>
        <input type="search" id="chatSearch" aria-label="Search chats" placeholder="Search titles and messages" maxlength="200">
        <div class="chat-list" id="chatList"><div class="empty" style="padding:18px 8px">Loading…</div></div>
      </aside>
      <section class="glass chat-main">
        <div class="chat-head" id="chatHead"></div>
        <div class="chat-git hidden" id="chatGit"></div>
        <div class="chat-stream" id="chatStream"></div>
        <div class="chat-compose" id="chatCompose">
          <div class="chat-retry hidden" id="chatRetryBar">
            <span class="chat-retry-msg" id="chatRetryMsg"></span>
            <button type="button" class="btn small primary" id="chatRetryBtn">Try again</button>
          </div>
          <div class="chat-box-row">
            <textarea id="chatInput" aria-label="Message" rows="2" placeholder="Ask Hermes or Qwen Code… (Enter to send, Shift+Enter for new line)"></textarea>
            <button type="button" class="btn hidden" id="chatQueueBtn">Queue</button>
            <button type="button" class="btn primary" id="chatActBtn" disabled>${icon("play")}Send</button>
          </div>
        </div>
      </section>
    </div>`;

    el.addEventListener("change", (e) => {
      if (e.target.id === "pickAgent") {
        store.set("chat.agent", e.target.value);
        renderHead();
      } else if (e.target.id === "pickRepo") {
        store.set("chat.repo", e.target.value);
      } else if (e.target.id === "pickMode") {
        store.set("chat.mode", e.target.value);
      }
    });

    el.addEventListener("click", (e) => {
      if (e.target.closest("#newChatBtn")) {
        $("#chatSearch", el).value = "";
        setSearch("");  // or the new chat could be missing from the list
        selectChat(null);
        return;
      }
      const chatBtn = e.target.closest("[data-chat]");
      if (chatBtn) {
        selectChat(chatBtn.dataset.chat);
        return;
      }
      if (e.target.closest("#chatRename")) return startRename();
      if (e.target.closest("#chatTitleSave")) return saveRename();
      if (e.target.closest("#chatTitleCancel")) return endRename();
      if (e.target.closest("#chatRetryBtn")) {
        sendMessage(true);
        return;
      }
      if (e.target.closest("#chatQueueBtn")) {
        sendMessage(false);
        return;
      }
      const actBtn = e.target.closest("#chatActBtn");
      if (actBtn) {
        if (actBtn.dataset.mode === "stop") stopActiveTurn();
        else sendMessage(false);
        return;
      }
      const gitBtn = e.target.closest("[data-git]");
      if (gitBtn) {
        const pe = pageEpoch;
        clickGitBar(gitBtn, {
          changed: () => { if (pe === pageEpoch) { clearTimeout(pollTimer); pollOnce(); } },
          discarded: () => {
            if (pe !== pageEpoch) return;
            meta.chats = meta.chats.filter((c) => c.id !== openId);
            selectChat(meta.chats.length ? meta.chats[0].id : null);
          },
        });
        return;
      }
      const appBtn = e.target.closest("[data-approve-turn]");
      if (appBtn && !appBtn.disabled) {
        sendApproval(appBtn);
      }
    });

    el.addEventListener("keydown", (e) => {
      if (e.target.id !== "chatTitle" || e.isComposing) return;
      if (e.key === "Enter") saveRename();
      else if (e.key === "Escape") endRename();
    });
    $("#chatSearch", el).addEventListener("input", (e) => setSearch(e.target.value));

    initGitBar($("#chatGit", el));
    keepEnd($("#chatStream", el));
    const input = $("#chatInput", el);
    input.addEventListener("input", () => {
      if (failedHere() && input.value !== failedSend.text) failedSend = null;
      updateComposerButtons();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        sendMessage(false);
      }
    });

    initLoad();
  },
  unmount() {
    pageEpoch += 1;
    threadEpoch += 1;
    clearTimeout(pollTimer);
    clearTimeout(searchTimer);
    room.disconnect();
    pollTimer = null;
    root = null;
  },
};
