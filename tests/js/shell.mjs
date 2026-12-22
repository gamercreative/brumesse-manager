import assert from "node:assert/strict";
import { El, settle, waiting } from "./browser.mjs";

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

const scenarios = {
  async one_click_counts_once() {
    await answer("/api/status", { machine: "Test", links: [] });
    await answer("/api/manifest", { api: 1, pages: [custom("devices"), custom("logs")] });
    for (const id of ["devices", "logs", "devices"]) await openPage(id);
    const button = new El("button");
    await click(document.querySelector("#view"), "#keyNew", button);
    assert.equal(waiting("/api/devices/key/new").length, 0, "one click skipped the confirmation");
    await click(document.querySelector("#view"), "#keyNew", button);
    assert.equal(waiting("/api/devices/key/new").length, 1, "the second click didn't confirm");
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
