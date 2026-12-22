import assert from "node:assert/strict";
import { El, requests, settle, runTimers, waiting } from "./browser.mjs";

const chat = (await import(process.argv[2])).default;

const HERMES = { name: "hermes", label: "Hermes", needs_repo: false, available: true, reason: "", modes: [] };
const CODER = {
  name: "coder", label: "Coder", needs_repo: false, available: true, reason: "",
  modes: [{ id: "ask", label: "Ask" }, { id: "edit", label: "Edit" }],
};

const turn = (id, prompt, rev, more = {}) => ({
  id, chat_id: "c1", prompt, status: "done", answer: "", error: null, stop: false, approval: null, rev, ...more,
});
const chatRow = (id, agent, mode) => ({ id, agent, mode, title: `Chat ${id}`, status: "done", queue_pos: null, repo: null });
const meta = (chats, agents) => ({ agents, repos: [], chats, queue: null });
const thread = (turns, extra = {}) => ({
  chat: {}, turns, events: [], last: 0, rev: Math.max(0, ...turns.map((t) => t.rev)), more: false, ...extra,
});

const C1 = chatRow("c1", "hermes", "edit");
const C2 = chatRow("c2", "hermes", "edit");
const BOTH = [C1, C2];

const need = (req, what) => {
  assert.ok(req, `no request waiting: ${what}`);
  return req;
};
const metaReq = () => waiting("/api/chat").find((r) => r.url === "/api/chat");
const threadReq = (cid = "c1") => waiting(`thread?id=${cid}`)[0];
const sendReq = () => waiting("/api/chat/send")[0];
const stream = (root) => root.querySelector("#chatStream").textContent;
const head = (root) => root.querySelector("#chatHead").innerHTML;
const box = (root) => root.querySelector("#chatInput");

async function open(chats, agents) {
  const root = new El("root");
  chat.mount(root);
  await need(metaReq(), "chat list").answer(meta(chats, agents));
  return root;
}

async function send(root, text) {
  const input = box(root);
  input.value = text;
  input.fire("keydown", { key: "Enter", shiftKey: false, preventDefault() {} });
  await settle();
}

async function click(root, selector, dataset = {}) {
  root.fire("click", { target: { closest: (s) => (s === selector ? { dataset, disabled: false } : null) } });
  await settle();
}

async function poll(chats = BOTH, agents = [HERMES]) {
  await runTimers();
  await need(metaReq(), "poll").answer(meta(chats, agents));
}

const reply = (r) => {
  if (r.url === "/api/chat") return meta(BOTH, [HERMES]);
  if (r.url.includes("thread?")) return thread([]);
  return {};
};

async function answerFollowUps() {
  for (let i = 0; i < 10; i++) {
    const r = requests.find((x) => !x.answered && !x.url.includes("/api/chat/send"));
    if (!r) return;
    await r.answer(reply(r));
  }
}

const scenarios = {
  async typing_while_sending() {
    const root = await open(BOTH, [HERMES]);
    await need(threadReq(), "c1 thread").answer(thread([]));
    await send(root, "first");
    const sends = waiting("/api/chat/send");
    assert.equal(sends.length, 1);
    assert.equal(sends[0].body.text, "first");
    box(root).value = "second";
    await sends[0].answer({});
    assert.equal(box(root).value, "second");
    await answerFollowUps();
    await send(root, "third");
    const third = need(sendReq(), "second send");
    assert.equal(third.body.text, "third");
    await third.answer({});
    assert.equal(box(root).value, "");
  },

  async switching_during_a_poll() {
    const root = await open(BOTH, [HERMES]);
    await need(threadReq(), "c1 thread").answer(thread([turn("t1", "one", 1)]));
    await poll();
    const late = need(threadReq("c1"), "c1 thread after poll");
    await click(root, "[data-chat]", { chat: "c2" });
    need(threadReq("c2"), "c2 thread while c1 is unanswered");
    await threadReq("c2").answer(thread([turn("t2", "two", 1, { chat_id: "c2" })]));
    assert.ok(stream(root).includes("two"), `stream: ${stream(root)}`);
    await late.answer(thread([turn("t1", "one", 1)]));
    assert.ok(stream(root).includes("two"), `stream after late answer: ${stream(root)}`);
    assert.ok(!stream(root).includes("one"), `stream after late answer: ${stream(root)}`);
  },

  async a_refresh_during_a_poll_is_not_lost() {
    const root = await open(BOTH, [HERMES]);
    await need(threadReq(), "c1 thread").answer(thread([]));
    await poll();
    const old = need(threadReq("c1"), "c1 thread before the send");
    await send(root, "hello");
    await need(sendReq(), "send hello").answer({});
    await need(metaReq(), "chat list after the send").answer(meta(BOTH, [HERMES]));
    await old.answer(thread([]));
    const fresh = need(threadReq("c1"), "new c1 thread after the send");
    await fresh.answer(thread([turn("t1", "hello", 1)]));
    assert.ok(stream(root).includes("hello"), `stream: ${stream(root)}`);
  },

  async only_changes_are_fetched() {
    const root = await open(BOTH, [HERMES]);
    const first = need(threadReq(), "first c1 thread");
    assert.ok(!first.url.includes("since="), `first url: ${first.url}`);
    await first.answer(thread([turn("t1", "one", 1), turn("t2", "two", 2)], { rev: 2 }));
    await poll();
    const second = need(threadReq("c1"), "second c1 thread");
    assert.ok(second.url.includes("since=2"), `second url: ${second.url}`);
    await second.answer(thread([turn("t1", "one", 3, { answer: "changed" })], { rev: 3 }));
    const s = stream(root);
    assert.ok(s.includes("one"), `stream: ${s}`);
    assert.ok(s.includes("two"), `stream: ${s}`);
    assert.ok(s.includes("changed"), `stream: ${s}`);
    assert.ok(s.indexOf("one") < s.indexOf("two"), `stream: ${s}`);
    await poll();
    const third = need(threadReq("c1"), "third c1 thread");
    assert.ok(third.url.includes("since=3"), `third url: ${third.url}`);
  },

  async a_rev_of_zero_counts() {
    await open(BOTH, [HERMES]);
    await need(threadReq(), "first c1 thread").answer(thread([turn("t1", "one", 0)], { rev: 0 }));
    await poll();
    const next = need(threadReq("c1"), "c1 thread after poll");
    assert.ok(next.url.includes("since=0"), `next url: ${next.url}`);
  },

  async long_threads_load_at_once() {
    const root = await open(BOTH, [HERMES]);
    await need(threadReq(), "first c1 thread").answer(thread([turn("t1", "one", 1)], {
      events: [{ seq: 5, turn_id: "t1", kind: "text", text: "AAA" }], last: 5, more: true,
    }));
    const afterFive = need(waiting("after=5")[0], "thread request after seq 5");
    await afterFive.answer(thread([], {
      events: [{ seq: 6, turn_id: "t1", kind: "text", text: "BBB" }], last: 6, more: true,
    }));
    const afterSix = need(waiting("after=6")[0], "thread request after seq 6");
    await afterSix.answer(thread([], { events: [], last: 6, more: true }));
    assert.equal(waiting("thread?").length, 0);
    assert.ok(stream(root).includes("AAABBB"), `stream: ${stream(root)}`);
  },

  async no_mode_picker_without_modes() {
    const root = await open([], [HERMES]);
    assert.ok(!head(root).includes("pickMode"), `head: ${head(root)}`);
    await send(root, "hi");
    const created = need(waiting("/api/chat/new")[0], "new chat request");
    assert.equal(created.body.mode, "");
  },

  async mode_picker_with_modes() {
    const root = await open([], [CODER]);
    assert.ok(head(root).includes("pickMode"), `head: ${head(root)}`);
    assert.ok(head(root).includes("Ask"), `head: ${head(root)}`);
    assert.ok(head(root).includes("Edit"), `head: ${head(root)}`);
    await send(root, "hi");
    const created = need(waiting("/api/chat/new")[0], "new chat request");
    assert.equal(created.body.mode, "edit");
  },

  async mode_pill() {
    const root = await open([chatRow("c1", "hermes", "edit"), chatRow("c2", "coder", "ask")], [HERMES, CODER]);
    assert.ok(!head(root).includes(">edit<"), `head: ${head(root)}`);
    await need(threadReq("c1"), "c1 thread").answer(thread([]));
    await click(root, "[data-chat]", { chat: "c2" });
    assert.ok(head(root).includes(">ask<"), `head: ${head(root)}`);
  },

  async interrupted_says_why() {
    const root = await open([C1], [HERMES]);
    await need(threadReq(), "c1 thread").answer(thread([
      turn("t1", "one", 1, { status: "interrupted", error: "Lost contact with Hermes." }),
    ]));
    assert.ok(stream(root).includes("Lost contact with Hermes."), `stream: ${stream(root)}`);
  },

  async a_failed_send_stays_with_its_chat() {
    const root = await open(BOTH, [HERMES]);
    await need(threadReq("c1"), "c1 thread").answer(thread([]));
    await send(root, "hello");
    const failed = need(sendReq(), "send hello");
    await failed.answer({ error: "down" }, 500);
    const bar = root.querySelector("#chatRetryBar");
    assert.ok(!bar.classList.contains("hidden"), "c1 doesn't offer to try again");
    await click(root, "[data-chat]", { chat: "c2" });
    assert.ok(bar.classList.contains("hidden"), "c2 offers to send the message of c1");
    await click(root, "#chatRetryBtn");
    assert.equal(waiting("/api/chat/send").length, 0, "the message of c1 went to c2");
    await click(root, "[data-chat]", { chat: "c1" });
    assert.ok(!bar.classList.contains("hidden"), "c1 forgot its failed message");
    await click(root, "#chatRetryBtn");
    assert.deepEqual(need(sendReq(), "second try").body, failed.body);
  },

  async a_repo_chat_shows_its_changes() {
    const row = { ...chatRow("c1", "coder", "edit"), repo: "demo" };
    const root = await open([row, C2], [HERMES, CODER]);
    const bar = root.querySelector("#chatGit");
    const chat = { id: "c1", repo: "demo", pr_url: null, git_busy: false };
    const done = turn("t1", "one", 1, { commit_sha: "abcdef1234", check_status: "failed" });
    await need(threadReq(), "c1 thread").answer(thread([done], { chat }));
    assert.ok(stream(root).includes("Committed as abcdef1"), `stream: ${stream(root)}`);
    assert.ok(!bar.classList.contains("hidden"));
    await need(waiting("diff?id=c1&stat=1")[0], "stat").answer({ stat: " a.py | 2 +-\n 1 file changed", diff: "", cut: false });
    assert.ok(bar.innerHTML.includes("1 file changed") && bar.innerHTML.includes("Check failed"), bar.innerHTML);

    const press = async (what) => {
      const btn = new El("button");
      btn.dataset.git = what;
      root.fire("click", { target: { closest: (s) => (s === "[data-git]" ? btn : null) } });
      await settle();
      return btn;
    };
    await press("diff");
    await need(waiting("diff?id=c1")[0], "diff").answer({ stat: "", diff: "+<img src=x onerror=alert(1)>", cut: true });
    assert.ok(bar.innerHTML.includes("+&lt;img src=x") && !bar.innerHTML.includes("<img"), bar.innerHTML);
    await press("pr");
    await need(waiting("/api/chat/pr")[0], "pr").answer({ started: true });
    await need(metaReq(), "a poll right after").answer(meta([row, C2], [HERMES, CODER]));
    await need(threadReq(), "thread").answer(thread([], { chat: { ...chat, pr_url: "https://github.com/me/x/pull/7" }, rev: 1 }));
    assert.ok(bar.innerHTML.includes('href="https://github.com/me/x/pull/7"'), bar.innerHTML);

    await poll([row, C2], [HERMES, CODER]);
    await need(threadReq(), "thread").answer(thread([], { chat: { ...chat, pr_url: "javascript:alert(1)" }, rev: 1 }));
    assert.ok(!bar.innerHTML.includes("javascript:"), bar.innerHTML);

    const btn = await press("discard");
    assert.equal(waiting("/api/chat/discard").length, 0, "one click discarded the chat");
    root.fire("click", { target: { closest: (s) => (s === "[data-git]" ? btn : null) } });
    await settle();
    await need(waiting("/api/chat/discard")[0], "discard").answer({ ok: true });
    need(threadReq("c2"), "the next chat");
    assert.ok(bar.classList.contains("hidden"), "a Hermes chat has nothing to show");
  },

  async the_message_box_has_a_name() {
    const root = await open([C1], [HERMES]);
    assert.ok(root.innerHTML.includes('aria-label="Message"'), `root: ${root.innerHTML}`);
  },
};

const name = process.argv[3];
if (!Object.prototype.hasOwnProperty.call(scenarios, name)) {
  throw new Error(`unknown scenario: ${name}`);
}
try {
  await scenarios[name]();
} catch (e) {
  console.error(e);
  process.exitCode = 1;
}
