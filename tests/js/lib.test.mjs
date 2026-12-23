// The pure parts of the window (ui/js/lib). Run by tests/test_window_lib.py.
import assert from "node:assert/strict";
import test from "node:test";

const lib = (name) => import(`../../ui/js/lib/${name}.js`);
const { splitBlocks } = await lib("format");
const { filterChats, ordinal, queuePlaces } = await lib("chats");
const { chatNews, waitingCount } = await lib("attention");

const short = (text) => splitBlocks(text).map((b) => (b.type === "code" ? [b.lang, b.text] : b.text));

test("code blocks", () => {
  assert.deepEqual(short(""), []);
  assert.deepEqual(short(null), []);
  assert.deepEqual(short("just\ntext"), ["just\ntext"]);
  assert.deepEqual(short("run\n```sh\nls\n```\nthen\n\n```\na\n\nb\n```"), ["run", ["sh", "ls"], "then\n", ["", "a\n\nb"]]);
  assert.deepEqual(short("```py title=x\r\n1\r\n```"), [["py", "1"]]);
  assert.deepEqual(short("say ```ls``` now"), ["say ", ["", "ls"], " now"]);
});

test("a block that is still being written", () => {
  assert.deepEqual(short("see\n```js\nlet a"), ["see", ["js", "let a"]]);
  assert.deepEqual(short("```j"), [["", "j"]]);
  assert.deepEqual(short("```a\n1\n```\n```b\n2"), [["a", "1"], ["b", "2"]]);
});

test("places in the queue", () => {
  assert.deepEqual([1, 2, 3, 4, 11, 12, 13, 21, 112].map(ordinal),
    ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "112th"]);
  const places = queuePlaces({ queued: [{ turn_id: "a", chat_id: "c", position: 1 }, { turn_id: "b", chat_id: "c", position: 2 }] });
  assert.deepEqual([places.get("a"), places.get("b"), places.get("x")], [1, 2, undefined]);
  assert.equal(queuePlaces(null).size, 0);
});

test("search", () => {
  const chats = [{ id: "1", title: "Fix the fans" }, { id: "2", title: "Lunch" }, { id: "3", title: null }];
  const ids = (q, found) => filterChats(chats, q, found).map((h) => [h.chat.id, h.snippet]);
  assert.deepEqual(ids("  ", null), [["1", ""], ["2", ""], ["3", ""]]);
  assert.deepEqual(ids("FAN", null), [["1", ""]]);
  assert.deepEqual(ids("fan", [{ id: "3", snippet: "a fan" }, { id: "gone", snippet: "" }]), [["1", ""], ["3", "a fan"]]);
});

test("notifications", () => {
  const t = (id, status) => ({ id, status, title: `Chat ${id}` });
  let r = chatNews(null, [t("a", "done"), t("b", "running")]);
  assert.deepEqual(r.notes, []);  // the first look is no news
  r = chatNews(r.seen, [t("b", "waiting_approval"), t("a", "done")]);
  assert.deepEqual(r.notes, [{ title: "Waiting for your approval", text: "Chat b" }]);
  assert.deepEqual(chatNews(r.seen, [t("b", "waiting_approval")]).notes, []);
  r = chatNews(r.seen, [t("b", "stopped"), t("c", "failed"), t("d", "queued")]);
  assert.deepEqual(r.notes, [{ title: "Failed", text: "Chat c" }]);
  assert.deepEqual(chatNews(r.seen, undefined), { seen: null, notes: [] });  // chat was turned off
});

test("the count in the menu bar", () => {
  assert.equal(waitingCount(null), 0);
  assert.equal(waitingCount({}), 0);
  assert.equal(waitingCount({ chat_turns: "x", alerts: {} }), 0);
  assert.equal(waitingCount({ chat_turns: [null, { status: "waiting_approval" }, { status: "running" }], alerts: [{ id: "hot" }] }), 2);
  // A linked machine's alerts are repeated among this machine's own: not counted twice.
  assert.equal(waitingCount({ chat_turns: [{ status: "waiting_approval" }], alerts: [{ id: "hot" }] }, true), 1);
});
