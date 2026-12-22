import { api, $, esc, icon, toast, store, setHTML, state, isRemote, targetName } from "../core.js";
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

function makeKey() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return "k-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

function ordinal(n) {
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return n + "th";
  const suf = { 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th";
  return n + suf;
}

function dotClass(status) {
  if (status === "running" || status === "waiting_approval" || status === "queued") return "busy";
  if (status === "done") return "on";
  if (status === "failed" || status === "interrupted") return "bad";
  return "";
}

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

// Render text into prose blocks (preserving line breaks) and <pre> blocks for ``` fences.
// Uses textContent exclusively so untrusted agent/user strings can never inject HTML.
function fillFormattedText(container, text) {
  container.textContent = "";
  const src = String(text ?? "");
  if (!src) return;
  const re = /```(?:[^\r\n`]*\r?\n)?([\s\S]*?)```/g;
  let pos = 0;
  let m;
  while ((m = re.exec(src)) !== null) {
    if (m.index > pos) {
      const prose = document.createElement("div");
      prose.className = "chat-prose";
      prose.textContent = src.slice(pos, m.index);
      container.appendChild(prose);
    }
    const pre = document.createElement("pre");
    pre.textContent = m[1].replace(/\r?\n$/, "");
    container.appendChild(pre);
    pos = re.lastIndex;
  }
  if (pos < src.length) {
    const tail = src.slice(pos);
    const fence = tail.indexOf("```");
    if (fence !== -1) {
      if (fence > 0) {
        const prose = document.createElement("div");
        prose.className = "chat-prose";
        prose.textContent = tail.slice(0, fence);
        container.appendChild(prose);
      }
      let code = tail.slice(fence + 3);
      const nl = code.search(/\r?\n/);
      if (nl !== -1 && nl < 40 && !/[\s`]/.test(code.slice(0, nl))) {
        code = code.slice(nl + (code[nl] === "\r" && code[nl + 1] === "\n" ? 2 : 1));
      }
      const pre = document.createElement("pre");
      pre.textContent = code;
      container.appendChild(pre);
    } else {
      const prose = document.createElement("div");
      prose.className = "chat-prose";
      prose.textContent = tail;
      container.appendChild(prose);
    }
  }
}

function renderList() {
  if (!root) return;
  const box = $("#chatList", root);
  if (!meta.chats.length) {
    setHTML(box, '<div class="empty" style="padding:18px 8px">No chats yet.</div>');
    return;
  }
  const html = meta.chats.map((c) => {
    const sel = c.id === openId ? " sel" : "";
    const title = String(c.title || "New chat").slice(0, 60);
    const queueText = c.queue_pos ? `<span class="pill warn">${esc(ordinal(c.queue_pos))} in line</span>` : "";
    const repoTag = c.repo ? `<span>· ${esc(c.repo)}</span>` : "";
    return `<button type="button" class="chat-item${sel}" data-chat="${esc(c.id)}">
      <div class="chat-item-top"><span class="dot ${dotClass(c.status)}"></span><span class="chat-item-title">${esc(title)}</span></div>
      <div class="chat-item-meta"><span>${esc(agentLabel(c.agent))}</span>${repoTag}${queueText}</div>
    </button>`;
  }).join("");
  setHTML(box, html);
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
  let badge = "";
  if (chat.queue_pos) {
    badge = `<span class="pill warn">${esc(ordinal(chat.queue_pos))} in line</span>`;
  } else if (active) {
    badge = `<span class="pill warn"><span class="dot busy"></span>${esc(statusLabel(active.status))}</span>`;
  } else if (chat.status) {
    const cls = chat.status === "done" ? "ok" : (chat.status === "failed" || chat.status === "interrupted" ? "bad" : "");
    badge = `<span class="pill ${cls}">${esc(statusLabel(chat.status))}</span>`;
  }
  setHTML(head, `<div class="chat-head-title">${esc(chat.title || "New chat")}</div>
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
  userBody.className = "chat-prose";
  userBody.textContent = turn.prompt || "";
  userMsg.appendChild(userBody);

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

  agentMsg.append(toolsDetails, bodyEl, notesEl, approvalEl, statusEl);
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
  tv.approvalEl.appendChild(btns);
}

function syncTurnView(tv, turn) {
  const displayText = turn.answer !== null && turn.answer !== undefined && turn.answer !== ""
    ? String(turn.answer)
    : tv.textChunks.join("");
  if (displayText !== tv.renderedBody) {
    tv.renderedBody = displayText;
    fillFormattedText(tv.bodyEl, displayText);
  }

  syncApproval(tv, turn);

  const stKey = `${turn.status}|${turn.error || ""}|${turn.stop ? 1 : 0}|${turn.commit_sha || ""}`;
  if (stKey !== tv.renderedStatus) {
    tv.renderedStatus = stKey;
    tv.statusEl.textContent = "";
    tv.statusEl.className = "chat-turn-status";

    if (turn.status === "queued") {
      const chat = meta.chats.find((c) => c.id === turn.chat_id);
      tv.statusEl.textContent = chat && chat.queue_pos ? `Queued (${ordinal(chat.queue_pos)} in line)` : "Queued";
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

function renderStream(newTurns, newEvents, forceScroll) {
  if (!root) return;
  const stream = $("#chatStream", root);
  const atBottom = forceScroll || (stream.scrollHeight - stream.scrollTop - stream.clientHeight <= 40);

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
  for (const t of newTurns) {
    const tv = turnViews.get(t.id);
    if (tv) syncTurnView(tv, t);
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

  let cid = openId;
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
    const te = threadEpoch;
    await api("/api/chat/send", { id: cid, text, key });
    if (!root || pe !== pageEpoch || target !== state.target) return;
    if (input.value === text) input.value = "";  // keep what was typed while this was on its way
    if (failedSend && failedSend.cid === cid) failedSend = null;
    await fetchMeta(pe, target);
    if (!root || pe !== pageEpoch || target !== state.target) return;
    renderList();
    await fetchThread(pe, te, target, cid, true);
    scheduleNextPoll();
  } catch (e) {
    if (!root || pe !== pageEpoch || target !== state.target) return;
    failedSend = { cid, text, key, error: e.message || "Send failed" };
    toast(failedSend.error);
  } finally {
    sending = false;
    if (root && pe === pageEpoch && target === state.target) updateComposerButtons();
  }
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
    initGitBar(null);
    setOpen(null);

    el.innerHTML = `<div class="chat-layout">
      <aside class="glass chat-side">
        <div class="chat-side-head">
          <h2>Chats</h2>
          <div class="spacer"></div>
          <button type="button" class="btn small primary" id="newChatBtn">${icon("plus")}New</button>
        </div>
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
        selectChat(null);
        return;
      }
      const chatBtn = e.target.closest("[data-chat]");
      if (chatBtn) {
        selectChat(chatBtn.dataset.chat);
        return;
      }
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

    initGitBar($("#chatGit", el));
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
    pollTimer = null;
    root = null;
  },
};
