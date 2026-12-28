import assert from "node:assert/strict";
import "./browser.mjs";

const { default: cards } = await import(process.argv[2]);
const signs = (...items) => [...cards({ items }).matchAll(/class="dot ([a-z]*)"/g)].map((m) => m[1]);

const scenarios = {
  the_four_signs() {
    assert.deepEqual(signs({ on: false }, { on: true }, { on: true, busy: true }, { on: true, busy: true, needs: true }), ["", "on", "busy", "bad"]);
    assert.deepEqual(signs({ on: false, needs: true }), [""], "it is off, so it can't wait for you");
  },
};
try { await scenarios[process.argv[3]](); } catch (e) { console.error(e); process.exitCode = 1; }
