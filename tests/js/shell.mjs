import assert from "node:assert/strict";
import { El, everySoOften, measure, runTimers, settle, waiting } from "./browser.mjs";

await import(process.argv[2]);

const custom = (id) => ({ id, title: id, icon: "cube", custom: true, scope: "local" });
async function answer(url, data) {
  const r = waiting(url)[0];
  assert.ok(r, `no request waiting: ${url}`);
  await r.answer(data);
}
async function click(el, selector, button) {
  el.fire("click", { target: { closest: (s) => (s === selector ? button : null) } });
  await settle();
}
const openPage = (id) => click(document, "[data-page]", { dataset: { page: id } });
// The window asks for the status every two seconds.
async function tick(status) {
  const full = { job: { lines: [] }, ...status };
  for (const r of waiting("/api/status")) await r.answer(full);
  everySoOften(2000);
  await answer("/api/status", full);
}
async function start(...pages) {
  await answer("/api/status", { machine: "Test", links: [] });
  await answer("/api/manifest", { api: 1, pages: pages.map(custom) });
}

const scenarios = {
  async one_click_counts_once() {
    await start("devices", "logs");
    for (const id of ["devices", "logs", "devices"]) await openPage(id);
    const button = new El("button");
    button.dataset.revoke = "0a0b0c0d";
    await click(document.querySelector("#view"), "[data-revoke]", button);
    assert.equal(waiting("/api/devices/revoke").length, 0, "one click skipped the confirmation");
    await click(document.querySelector("#view"), "[data-revoke]", button);
    assert.equal(waiting("/api/devices/revoke").length, 1, "the second click didn't confirm");
  },

  async benchmark_waits_for_its_data() {
    await start("bench", "logs");
    await openPage("bench");
    await answer("/api/bench", { machine: "Test", results: [], presets: [], ollama: [], llama: {} });
    await openPage("logs");
    await openPage("bench");
    measure();  // the new answer isn't there yet: this threw
  },

  async llama_never_shows_the_last_machine() {
    const llama = (alias) => ({ status: { installed: true, running: true, health: "ready", alias, count: 1 }, presets: {}, active: null,
      defaults: { host: "" }, cache_types: [], bench: [] });
    const server = () => document.querySelector("#view").querySelector("#serverPanel").innerHTML || "";
    await start("llama", "logs");  // the first page opens by itself
    document.querySelector("#view").querySelector("#preset").elements = { model: new El("input") };
    await answer("/api/library", { gguf: { models: [] }, ollama: { models: [] } });
    await answer("/api/llama", llama("model-of-A"));
    assert.ok(server().includes("model-of-A"), `panel: ${server()}`);
    // The page opens again, as after a switch: a new status arrives before the page's own data.
    await openPage("logs");
    await openPage("llama");
    const late = waiting("/api/llama");
    await tick({ machine: "B", links: [] });
    assert.ok(!server().includes("model-of-A"), "the last machine's server is still there");
    // An answer that was meant for the page before counts for nothing.
    await openPage("logs");
    await openPage("llama");
    await answer("/api/library", { gguf: { models: [] }, ollama: { models: [] } });
    await late[0].answer(llama("model-of-A"));
    assert.ok(!server().includes("model-of-A"), "a late answer of the last machine was drawn");
  },

  async a_click_during_a_switch_reaches_nobody() {
    await answer("/api/status", { machine: "Test", links: [{ id: "pro", name: "Pro" }] });
    await answer("/api/manifest", { api: 1, pages: ["devices", "logs"].map(custom) });
    const before = document.querySelector("#view");
    await click(document, "[data-target]", { dataset: { target: "pro" } });
    assert.equal(before.inert, true, "the old page still takes clicks for the new machine");
    await runTimers();
    assert.notEqual(document.querySelector("#view"), before);
    assert.equal(document.querySelector("#view").inert, false);
  },

  async the_app_hears_what_waits() {
    const sent = [];
    globalThis.webkit = { messageHandlers: { brumesse: { postMessage: (m) => sent.push(m) } } };
    const turn = (status) => [{ id: "t", chat_id: "c", title: "Fans", status }];
    await start("logs");
    await tick({ machine: "Test", chat_turns: turn("running") });
    document.focused = false;
    await tick({ machine: "Test", chat_turns: turn("waiting_approval"), alerts: [{ id: "hot" }] });
    await tick({ machine: "Test", chat_turns: turn("waiting_approval"), alerts: [{ id: "hot" }] });
    document.focused = true;
    await tick({ machine: "Test", chat_turns: turn("done") });
    assert.deepEqual(sent, [
      { badge: 0, notes: [] },
      { badge: 2, notes: [{ title: "Waiting for your approval", text: "Fans" }] },
      { badge: 0, notes: [] },  // you are looking at the window: no notification
    ]);
  },

  async copied_goes_back_to_copy() {
    const { copyText } = await import(new URL("./core.js", `file://${process.argv[2]}`));
    const button = new El("button");
    button.innerHTML = "Copy";
    await copyText("x", button);
    assert.ok(button.innerHTML !== "Copy", "nothing says it was copied");
    await copyText("x", button);
    await runTimers();
    assert.equal(button.innerHTML, "Copy");
    document.copies = false;  // and no clipboard either
    await copyText("x", button);
    assert.equal(button.innerHTML, "Copy", "it says Copied, but nothing was");
  },

  async enter_in_a_form_submits_nothing() {
    let stopped = false;
    document.fire("submit", { preventDefault() { stopped = true; } });
    assert.ok(stopped, "the form reloads the window, with its fields in the address");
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
