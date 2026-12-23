import assert from "node:assert/strict";
import "./browser.mjs";

const { default: chart, paths, scale, timeTicks } = await import(process.argv[2]);
const DAY = 86400, T = 1800000000;
const data = (times, series, more = {}) => ({ unit: "°C", ranges: [{ label: "24 hours", from: T, to: T + DAY, step: 300, times, series }], ...more });
const count = (text, part) => text.split(part).length - 1;

const scenarios = {
  gaps_are_not_drawn_over() {
    const times = [0, 300, 600, 7200, 7500].map((s) => T + s);
    const d = paths(data(times, []).ranges[0], [50, 51, null, 60, 61], (v) => v);
    assert.equal(count(d, "M"), 2, d);
    assert.equal(count(d, "L"), 2, d);
  },
  axes_are_round() {
    assert.deepEqual(scale(41, 97).ticks, [40, 60, 80, 100]);
    assert.deepEqual(scale(0, 100).ticks, [0, 25, 50, 75, 100]);
    assert.ok(scale(50, 50).to > scale(50, 50).from);
    assert.ok(timeTicks(T, T + DAY).length >= 5 && timeTicks(T, T + DAY).length <= 7);
    assert.ok([6, 7, 8].includes(timeTicks(T, T + 7 * DAY).length));
  },
  names_are_text() {
    const html = chart(data([T], [{ name: "<img src=x>", values: [50] }], { limit: 95 }), { id: "a\"b", title: "<b>" });
    assert.ok(!html.includes("<img") && !html.includes("<b>\"") && !html.includes("a\"b"), html);
  },
  empty_and_broken_data() {
    assert.match(chart(data([], [], { empty: "Soon." }), { id: "a" }), /Soon\./);
    for (const d of [{}, { ranges: [] }, data([T], [{ name: "x" }]), data([T], [{ name: "x", values: ["<i>", null] }])]) {
      assert.match(chart(d, { id: "a" }), /empty/);
    }
  },
};
try { await scenarios[process.argv[3]](); } catch (e) { console.error(e); process.exitCode = 1; }
