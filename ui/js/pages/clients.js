import { api, $, esc, icon, toast, emit, copyBtn, armed, store, setHTML, k } from "../core.js";

let root = null, data = null, tab = store.get("clientTab", "qwen"), pick = store.get("clientPick", {});

function endpointCard(e) {
  if (e.error) return `<div class="endpoint glass"><div class="btns"><b>${esc(e.machine)}</b><span class="pill bad">unreachable</span></div>
    <div class="hint">${esc(e.error)}</div></div>`;
  return `<div class="endpoint glass">
    <div class="btns"><div class="tile">${icon(e.engine === "Ollama" ? "ollama" : "chip")}</div>
      <div><b>${esc(e.engine)}</b><div class="faint">${esc(e.where)}</div></div><div class="spacer"></div>
      ${e.reachable ? (e.ready ? '<span class="pill ok">ready</span>' : '<span class="pill warn">loading</span>') : '<span class="pill warn">not on the network</span>'}</div>
    <div class="url"><code>${esc(e.url)}</code>${copyBtn(e.url)}</div>
    <div class="btns">${(e.models || []).slice(0, 6).map((m) => `<span class="pill">${esc(m)}</span>`).join("")}${(e.models || []).length > 6 ? `<span class="faint">+${e.models.length - 6} more</span>` : ""}</div>
    <div class="btns"><span class="hint">${k(e.ctx)} context${e.key ? " · API key set" : ""}</span><div class="spacer"></div>
      <button class="btn small" data-test="${esc(e.id)}">Test from this machine</button></div>
    <div class="hint" data-test-result="${esc(e.id)}">${e.reachable ? "" : e.engine === "Ollama"
      ? `Ollama only answers ${esc(e.machine)} itself. To share it, turn on “Expose Ollama to the network” in the Ollama app's settings on that machine.`
      : `This server only answers ${esc(e.machine)} itself. Set “Who can connect” to every device in its llama.cpp preset.`}</div>
  </div>`;
}

const chosen = () => {
  const eps = (data.endpoints || []).filter((e) => !e.error);
  const ep = eps.find((e) => e.id === pick.endpoint) || eps.find((e) => e.reachable) || eps[0];
  const model = ep && ((ep.models || []).includes(pick.model) ? pick.model : (ep.loaded && ep.loaded[0]) || (ep.models || [])[0]);
  return { ep, model, ctx: (ep && ep.id === pick.endpoint && pick.ctx) || (ep && ep.ctx) || 32768 };
};

function chooser() {
  const eps = (data.endpoints || []).filter((e) => !e.error);
  if (!eps.length) return `<div class="notice">${icon("info")}<div>No engine is running yet. Start llama.cpp or Ollama (here or on a linked machine) and its endpoint shows up here.</div></div>`;
  const { ep, model, ctx } = chosen();
  return `<form class="fields" id="chooser" onsubmit="return false">
    <label class="field">Endpoint<select name="endpoint">${eps.map((e) => `<option value="${esc(e.id)}" ${e.id === ep.id ? "selected" : ""}>${esc(e.engine)} · ${esc(e.where)}</option>`).join("")}</select></label>
    <label class="field">Model<select name="model">${(ep.models || []).map((m) => `<option ${m === model ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></label>
    <label class="field">Context the app should assume<input name="ctx" type="number" value="${ctx}" min="1024" step="1024"></label>
  </form>`;
}

function qwenTab(c) {
  const q = data.qwen;
  return `<p class="hint" style="margin-top:0">Qwen Code reads <code>~/.qwen/settings.json</code>. The manager adds an OpenAI-compatible provider for the
      endpoint above (a backup of the file is kept next to it). In Qwen Code, switch with <code>/model</code>, or restart it.</p>
    ${q.error ? `<div class="notice warn">${icon("alert")}<div>${esc(q.error)}</div></div>` : ""}
    <div class="btns" style="margin:10px 0 14px">
      <button class="btn primary" id="qwenAdd" ${c.ep && c.ep.reachable ? "" : "disabled"}>${icon("plus")}Add to Qwen Code on this machine</button>
      <label class="switch"><input type="checkbox" id="qwenDefault" checked><span class="text">Make it the default model</span></label></div>
    ${q.providers.length ? `<div class="table-wrap"><table><thead><tr><th>Model</th><th>Base URL</th><th class="num">Context</th><th></th></tr></thead><tbody>
      ${q.providers.map((p) => `<tr><td><b>${esc(p.id)}</b> ${p.default ? '<span class="pill accent">default</span>' : ""}
          ${p.managed ? "" : '<span class="pill" title="added outside the manager">manual</span>'}<div class="faint">${esc(p.name || "")}</div></td>
        <td><code>${esc(p.baseUrl)}</code></td><td class="num">${k(p.ctx)}</td>
        <td><div class="btns"><button class="btn small danger" data-qwen-remove="${esc(p.baseUrl)}" data-model="${esc(p.id)}">Remove</button></div></td></tr>`).join("")}
      </tbody></table></div>` : `<div class="empty">${q.exists ? "No OpenAI-compatible providers in Qwen Code yet." : "Qwen Code hasn't been set up on this machine yet; adding a provider creates its settings file."}</div>`}`;
}

function hermesTab(c) {
  const h = data.hermes;
  if (!h.installed) return `<div class="notice">${icon("info")}<div>Hermes isn't installed on this machine. Install it, then come back to point it at an endpoint.</div></div>`;
  const cfg = h.config || {};
  return `<p class="hint" style="margin-top:0">Hermes uses one model at a time. The manager writes it with <code>hermes config set</code> and restarts the
      gateway if it is running. Use an endpoint to run Hermes on this machine with a model on another machine.</p>
    <dl class="kv" style="margin:12px 0">
      <dt>Hermes uses</dt><dd>${h.backend === "endpoint" ? `<span class="pill accent">endpoint</span> <code>${esc(h.endpoint)}</code> · ${esc(h.endpoint_model)} · ${k(h.endpoint_ctx)}`
        : `<span class="pill">Ollama on this machine</span> ${esc(h.ollama_model)}`}</dd>
      <dt>Hermes config now</dt><dd class="faint">${esc(cfg["model.provider"] || "?")} · ${esc(cfg["model.base_url"] || "?")} · ${esc(cfg["model.default"] || "?")} · ${esc(cfg["model.context_length"] || "?")}</dd>
    </dl>
    <div class="btns">
      <button class="btn primary" id="hermesEndpoint" ${c.ep && c.ep.reachable ? "" : "disabled"}>Point Hermes at ${esc(c.model || "this endpoint")}</button>
      <button class="btn" id="hermesOllama">Use Ollama on this machine instead</button></div>`;
}

function continueTab(c) {
  const ollama = c.ep.engine === "Ollama";
  const base = ollama ? c.ep.url.replace(/\/v1$/, "") : c.ep.url;
  const yaml = `models:
  - name: ${c.model} (${c.ep.where})
    provider: ${ollama ? "ollama" : "openai"}
    model: ${c.model}
    apiBase: ${base}${c.ep.key ? `\n    apiKey: ${c.ep.key}` : ollama ? "" : "\n    apiKey: none"}
    defaultCompletionOptions:
      contextLength: ${c.ctx}
    roles: [chat, edit, apply]`;
  return `<p class="hint" style="margin-top:0">Continue (VS Code) reads <code>~/.continue/config.yaml</code>${data.continue ? "" : " (not found on this machine yet)"}.
      Paste this under <code>models:</code>. For tab completion, a small fast model works best: add <code>autocomplete</code> to its roles.</p>
    <pre>${esc(yaml)}</pre><div class="btns" style="margin-top:8px">${copyBtn(yaml, " Copy YAML")}</div>`;
}

function anyTab(c) {
  const key = c.ep.key || "none";
  const curl = `curl ${c.ep.url}/chat/completions \\\n  -H "Content-Type: application/json" -H "Authorization: Bearer ${key}" \\\n  -d '{"model":"${c.model}","messages":[{"role":"user","content":"Say hi"}]}'`;
  const py = `from openai import OpenAI\n\nclient = OpenAI(base_url="${c.ep.url}", api_key="${key}")\nr = client.chat.completions.create(\n    model="${c.model}",\n    messages=[{"role": "user", "content": "Say hi"}],\n)\nprint(r.choices[0].message.content)`;
  const env = `export OPENAI_BASE_URL=${c.ep.url}\nexport OPENAI_API_KEY=${key}\nexport OPENAI_MODEL=${c.model}`;
  return `<p class="hint" style="margin-top:0">Any app that speaks the OpenAI API needs three values.</p>
    <dl class="kv" style="margin:10px 0 14px">
      <dt>Base URL</dt><dd><code>${esc(c.ep.url)}</code>${copyBtn(c.ep.url)}</dd>
      <dt>Model</dt><dd><code>${esc(c.model)}</code>${copyBtn(c.model)}</dd>
      <dt>API key</dt><dd><code>${esc(key)}</code>${copyBtn(key)}<span class="faint">${c.ep.key ? "" : "any text works; the server doesn't check it"}</span></dd>
    </dl>
    <div class="row">
      <div><h3 style="margin-bottom:6px">Test with curl</h3><pre>${esc(curl)}</pre><div class="btns" style="margin-top:6px">${copyBtn(curl, " Copy")}</div></div>
      <div><h3 style="margin-bottom:6px">Python (openai package)</h3><pre>${esc(py)}</pre><div class="btns" style="margin-top:6px">${copyBtn(py, " Copy")}</div></div>
    </div>
    <h3 style="margin:12px 0 6px">Environment variables</h3><pre>${esc(env)}</pre><div class="btns" style="margin-top:6px">${copyBtn(env, " Copy")}</div>`;
}

function render() {
  if (!root || !data) return;
  const eps = data.endpoints || [];
  setHTML($("#endpoints", root), eps.length ? `<div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(280px,1fr))">${eps.map(endpointCard).join("")}</div>`
    : `<div class="empty">No engines running on this machine or linked machines.</div>`);
  setHTML($("#chooserBox", root), chooser());
  const c = chosen();
  $("#tabs", root).querySelectorAll("button").forEach((b) => b.classList.toggle("sel", b.dataset.tab === tab));
  setHTML($("#tabBody", root), !c.ep ? "" : tab === "qwen" ? qwenTab(c) : tab === "hermes" ? hermesTab(c) : tab === "continue" ? continueTab(c) : anyTab(c));
}

async function refresh() {
  if (!root) return;
  try { data = await api("/api/clients", undefined, { local: true }); }
  catch (e) { if (root) setHTML($("#endpoints", root), `<div class="empty">${esc(e.message)}</div>`); return; }
  if (!root) return;  // the page was left while this loaded
  render();
}

export default {
  id: "clients", title: "Clients", icon: "plug", scope: "local", interval: 15000,
  subtitle: () => "Connect Qwen Code, Hermes, Continue or any OpenAI-compatible app on this machine to a model",
  mount(el) {
    root = el;
    el.innerHTML = `<section class="glass panel">
        <div class="panel-head"><h2>Endpoints</h2><span class="hint">every running engine on this machine and on linked machines</span>
          <div class="spacer"></div><button class="btn small ghost" id="clientsReload">${icon("restart")}Refresh</button></div>
        <div id="endpoints"><div class="empty">Looking for engines…</div></div></section>
      <section class="glass panel">
        <div class="panel-head"><h2>Set up an app</h2></div>
        <div id="chooserBox"></div>
        <div class="tabs" id="tabs" style="margin:16px 0 14px">
          <button data-tab="qwen">Qwen Code</button><button data-tab="hermes">Hermes</button>
          <button data-tab="continue">Continue</button><button data-tab="any">Any app</button></div>
        <div id="tabBody"></div></section>`;
    el.addEventListener("change", (e) => {
      const f = e.target.closest("#chooser");
      if (!f) return;
      pick = { endpoint: f.endpoint.value, model: e.target.name === "endpoint" ? null : f.model.value, ctx: e.target.name === "ctx" ? Number(f.ctx.value) : null };
      store.set("clientPick", pick);
      render();
    });
    el.addEventListener("click", async (e) => {
      const tb = e.target.closest("[data-tab]");
      if (tb) { tab = tb.dataset.tab; store.set("clientTab", tab); return render(); }
      if (e.target.closest("#clientsReload")) return refresh();
      const t = e.target.closest("[data-test]");
      if (t) {
        const ep = data.endpoints.find((x) => x.id === t.dataset.test);
        const out = $(`[data-test-result="${CSS.escape(ep.id)}"]`, root);
        out.textContent = "Testing…";
        const r = await api("/api/clients/test", { url: ep.url, key: ep.key || "" }, { local: true }).catch((err) => ({ ok: false, error: err.message }));
        out.innerHTML = r.ok ? `<span style="color:var(--ok)">Reachable in ${r.ms} ms</span> · models: ${esc(r.models.join(", "))}` : `<span style="color:var(--bad)">${esc(r.error)}</span>`;
        return;
      }
      const c = chosen();
      if (e.target.closest("#qwenAdd")) {
        try {
          await api("/api/clients/qwen", { url: c.ep.url, model: c.model, ctx: c.ctx, key: c.ep.key || "", label: `${c.model} · ${c.ep.engine} on ${c.ep.where}`,
            default: $("#qwenDefault", root).checked }, { local: true });
          toast(`Added ${c.model} to Qwen Code.`, "ok"); refresh();
        } catch (err) { toast(err.message); }
        return;
      }
      const rm = e.target.closest("[data-qwen-remove]");
      if (rm) {
        if (!armed(rm, "Confirm remove")) return;
        try { await api("/api/clients/qwen/remove", { url: rm.dataset.qwenRemove, model: rm.dataset.model }, { local: true }); refresh(); }
        catch (err) { toast(err.message); }
        return;
      }
      if (e.target.closest("#hermesEndpoint") || e.target.closest("#hermesOllama")) {
        const body = e.target.closest("#hermesEndpoint") ? { mode: "endpoint", url: c.ep.url, model: c.model, ctx: c.ctx } : { mode: "ollama" };
        try { await api("/api/clients/hermes", body, { local: true }); emit("refresh"); setTimeout(refresh, 1500); }
        catch (err) { toast(err.message); }
      }
    });
  },
  unmount() { root = null; },
  refresh,
};
