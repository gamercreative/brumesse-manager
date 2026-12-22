// A stand-in for the browser, just big enough to run a page module in node. Elements remember what
// the page did to them, and every request waits until the scenario answers it.
export class El {
  constructor(tag) {
    Object.assign(this, { tag, children: [], dataset: {}, className: "", value: "", own: "", known: {}, listeners: {},
      disabled: false, inert: false, scrollTop: 0, scrollHeight: 0, clientHeight: 0 });
    const classes = () => this.className.split(" ").filter(Boolean);
    const set = (c, on) => { this.className = [...classes().filter((x) => x !== c), ...(on ? [c] : [])].join(" "); };
    this.classList = { add: (c) => set(c, true), remove: (c) => set(c, false), contains: (c) => classes().includes(c),
      toggle: (c, on) => set(c, on === undefined ? !classes().includes(c) : on) };
  }
  get textContent() { return this.own + this.children.map((c) => c.textContent).join(""); }
  set textContent(t) { this.own = String(t); this.children = []; }
  append(...els) { this.children.push(...els); }
  appendChild(el) { this.children.push(el); return el; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  fire(type, event) { (this.listeners[type] || []).forEach((fn) => fn(event)); }
  querySelector(sel) {
    if (!this.known[sel]) { const el = new El(sel); el.spot = [this, sel]; this.known[sel] = el; }
    return this.known[sel];
  }
  querySelectorAll() { return []; }
  cloneNode() { return new El(this.tag); }  // without the listeners, as in a browser
  replaceWith(el) { const [owner, sel] = this.spot; owner.known[sel] = el; el.spot = [owner, sel]; }
  focus() {}
  select() {}
  scrollIntoView() {}
  remove() {}
}

export const requests = [];  // every request so far: {method, url, body, answered, answer(data, status)}
const timers = new Map();
const observers = new Set();
const intervals = [];
let timerId = 0;
const page = new El("document");
page.querySelector('meta[name="hm-token"]').content = "token";
page.createElement = (tag) => new El(tag);
page.body = new El("body");
page.hasFocus = () => page.focused;
page.execCommand = () => page.copies;  // does the browser let the page copy?
page.copies = true;
page.focused = true;
Object.assign(globalThis, {
  window: globalThis, document: page,
  localStorage: { kept: {}, getItem(k) { return k in this.kept ? this.kept[k] : null; }, setItem(k, v) { this.kept[k] = v; } },
  setTimeout: (fn, ms) => { timers.set(++timerId, fn); return timerId; },
  clearTimeout: (id) => timers.delete(id),
  location: { search: "", hash: "", reload() {} },
  history: { replaceState() {} },
  setInterval: (fn, ms) => { intervals.push([ms, fn]); return 0; },  // nothing polls by itself in a scenario
  clearInterval() {},
  ResizeObserver: class {
    constructor(fn) { this.fn = fn; }
    observe() { observers.add(this); }
    disconnect() { observers.delete(this); }
  },
  fetch: (url, init = {}) => new Promise((resolve) => {
    const r = { url, method: init.method || "GET", body: init.body && JSON.parse(init.body), answered: false };
    r.answer = (data, status = 200) => { r.answered = true; resolve({ ok: status < 400, status, statusText: "", json: async () => data }); return settle(); };
    requests.push(r);
  }),
});
// Let everything the last answer or click set off run until it waits for the next request.
export const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
export const runTimers = () => { const due = [...timers.values()]; timers.clear(); due.forEach((fn) => fn()); return settle(); };
// What the page does every `ms` milliseconds, once.
export const everySoOften = (ms) => intervals.filter(([every]) => every === ms).forEach(([, fn]) => fn());
// The browser measures what is on the page, as it does before every frame.
export const measure = () => observers.forEach((o) => o.fn());
export const waiting = (part) => requests.filter((r) => !r.answered && r.url.includes(part));
