// Opens every page of the real window in a real browser, then goes through one chat with the echo agent.
// Everything runs in a temporary home on free ports. It needs Playwright, which only CI installs:
//   npm install --prefix /tmp/pw playwright && /tmp/pw/node_modules/.bin/playwright install chromium
//   NODE_PATH=/tmp/pw/node_modules node tests/smoke/window.mjs [chromium|webkit]
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const playwright = createRequire(import.meta.url)("playwright");  // require() looks in NODE_PATH, import doesn't
const REPO = fileURLToPath(new URL("../..", import.meta.url));
const PYTHON = process.env.PYTHON || "python3";
const home = mkdtempSync(join(tmpdir(), "brumesse-smoke-"));
const env = { ...process.env, HOME: home, XDG_CONFIG_HOME: join(home, "c"), XDG_STATE_HOME: join(home, "s"), BRUMESSE_TEST_ECHO: "1" };

const freePort = () => new Promise((resolve) => {
  const s = createServer().listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => resolve(port)); });
});
const port = await freePort(), runnerPort = await freePort();
const url = `http://127.0.0.1:${port}/`;

execFileSync(PYTHON, ["-B", "-c", "import sys\nfrom hm.config import update_settings\n"
  + "update_settings(chat_enabled=True, runner_enabled=True, runner_bind='127.0.0.1', runner_port=int(sys.argv[1]))", String(runnerPort)],
{ cwd: REPO, env });
const server = spawn(PYTHON, ["-B", "manager.py", "serve", "--port", String(port)], { cwd: REPO, env, stdio: "inherit" });
let browser;

async function serverIsUp() {
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(url)).ok) return; } catch (e) { /* not yet */ }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error("the server didn't start");
}

// Buttons and fields that stick out of their panel, and a window that scrolls sideways.
const sticksOut = () => {
  const out = [];
  if (document.documentElement.scrollWidth > innerWidth) out.push("the window scrolls sideways");
  for (const panel of document.querySelectorAll("#view .glass")) {
    const box = panel.getBoundingClientRect();
    for (const el of panel.querySelectorAll("button, input, select, code")) {
      if (el.closest(".table-wrap, pre")) continue;  // these scroll by themselves
      const r = el.getBoundingClientRect();
      if (r.width && (r.right > box.right + 1 || r.left < box.left - 1)) out.push(`${el.id || el.textContent.trim() || el.tagName} in "${panel.id}"`);
    }
  }
  return out;
};

// The first rule of docs/DESIGN.md: one light on a page at most. A lit button has the brightness of the words.
// With `waits` the first card is an agent that waits for an answer, and there is no alert.
const lit = (waits) => {
  if (waits) {
    for (const banner of document.querySelectorAll(".banner")) banner.remove();
    document.querySelector(".card .dot").className = "dot bad";
  }
  return [...document.querySelectorAll(".btn")].filter((b) => b.offsetParent
    && getComputedStyle(b).backgroundColor === getComputedStyle(document.body).color).map((b) => b.textContent.trim());
};

async function everyPage(page) {
  await page.waitForFunction(() => document.querySelectorAll('#nav [data-page="chat"], #nav [data-page="settings"]').length === 2);
  const ids = await page.$$eval("#nav [data-page]:not(.hidden)", (all) => all.map((b) => b.dataset.page));
  for (const id of ids) {
    await page.click(`#nav [data-page="${id}"]`);
    await page.waitForFunction(() => {
      const view = document.querySelector("#view");
      return view.innerText.trim() && !/Loading…|Looking for engines…|Reading the sensors…/.test(view.innerText);
    }, null, { timeout: 20000 });
    const lights = await page.evaluate(lit);
    assert.ok(lights.length <= 1, `${id} has ${lights.length} lights: ${lights}`);
    if (id === "overview") assert.deepEqual(await page.evaluate(lit, true), [], "an agent that waits has the light, and no button");
    if (id === "devices") {
      await page.fill('#deviceForm [name="name"]', "Air");
      await page.click("#deviceAdd");
      await page.locator("#codeDone").waitFor();
      await page.click("#devicesList [data-revoke]");  // the first click only asks: its longest label
      assert.deepEqual(await page.evaluate(lit), ["Confirm revoke"], "the question has the light");
    }
    for (const width of [1200, 900]) {
      await page.setViewportSize({ width, height: 820 });
      assert.deepEqual(await page.evaluate(sticksOut), [], `${id} at ${width} px`);
    }
    await page.setViewportSize({ width: 1200, height: 820 });
    console.log(`ok page ${id}`);
  }
  return ids;
}

async function oneChat(page) {
  await page.click('#nav [data-page="chat"]');
  await page.selectOption("#pickAgent", "echo");
  const send = async (text) => {
    await page.fill("#chatInput", text);
    await page.press("#chatInput", "Enter");
    await page.waitForFunction(() => document.querySelector("#chatInput").value === "");  // the server has it
  };
  const stream = page.locator("#chatStream");
  await send("Look <img src=x onerror=alert(1)>\n```sh\necho needle\n```");
  await stream.locator(".chat-msg.agent .chat-code pre", { hasText: "echo needle" }).waitFor();
  assert.equal(await stream.locator("img").count(), 0, "a message became HTML");
  assert.equal(await stream.locator(".chat-msg.user .chat-code").count(), 1);

  const copy = stream.locator(".chat-msg.agent .chat-code .chat-copy"), icon = await copy.innerHTML();
  await copy.click();
  await page.waitForFunction(([el, was]) => el.innerHTML !== was, [await copy.elementHandle(), icon]);
  await page.focus("#chatInput");
  await page.keyboard.press("ControlOrMeta+V");
  assert.equal(await page.inputValue("#chatInput"), "echo needle");

  await page.click("#chatRename");
  await page.fill("#chatTitle", "My first chat");
  await page.press("#chatTitle", "Enter");
  await page.locator(".chat-item-title", { hasText: "My first chat" }).waitFor();

  await send("sleep: 6");
  await stream.getByText("Working…").waitFor();
  await send("second");
  await send("third");
  await stream.getByText("Queued (1st in line)").waitFor();
  await stream.getByText("Queued (2nd in line)").waitFor();
  await page.waitForFunction(() => !/in line|Working/.test(document.querySelector("#chatStream").innerText), null, { timeout: 30000 });

  await page.fill("#chatSearch", "NEEDLE");
  await page.locator(".chat-item-snippet", { hasText: "echo needle" }).waitFor();
  if (process.env.SHOTS) {
    await page.locator(".chat-msg.agent").first().hover();
    await page.screenshot({ path: join(process.env.SHOTS, "chat.png") });
  }
  await page.fill("#chatSearch", "no such words");
  await page.getByText("No chat matches.").waitFor();
  await page.fill("#chatSearch", "");
  console.log("ok chat");
}

try {
  await serverIsUp();
  browser = await playwright[process.argv[2] || "chromium"].launch();
  const page = await browser.newPage({ viewport: { width: 1200, height: 820 }, reducedMotion: "reduce" });  // nothing is half lit
  page.setDefaultTimeout(15000);
  const problems = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(`${m.text()} (${m.location().url})`); });
  page.on("pageerror", (e) => problems.push(String(e.stack || e)));
  page.on("dialog", (d) => { problems.push(`dialog: ${d.message()}`); d.dismiss(); });
  await page.goto(url);
  const ids = await everyPage(page);
  assert.ok(ids.length >= 9, `only ${ids}`);
  await oneChat(page);
  assert.deepEqual(problems, []);
} finally {
  if (browser) await browser.close();
  const gone = new Promise((r) => server.once("exit", r));
  if (server.exitCode === null) { server.kill(); await gone; }
  rmSync(home, { recursive: true, force: true });
}
