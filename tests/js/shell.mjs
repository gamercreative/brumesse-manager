import assert from "node:assert/strict";
import { El, measure, settle, waiting } from "./browser.mjs";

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
