# Phase 2: The Chat Page

Built on branch `feature/chat` on top of Phase 1 (`836c2dc`). Implements the custom Chat page in the Brumesse window with zero external dependencies (plain ES modules + CSS variables).

## Files changed

- `hm/server.py` — added `_sync_chat_page(s)` to register `registry.page("chat", "Chat", "chat", 15, custom=True)` only when `chat_enabled` is on (refreshed in `r_manifest`, `r_settings`, and `_keep_runner_in_sync`), started `chat_worker` when `chat_enabled` is turned on at runtime, and included `echo` in `GET /api/chat` only when `BRUMESSE_TEST_ECHO=1`
- `ui/js/core.js` — added the `chat` SVG icon to `ICONS`
- `ui/js/main.js` — imported `chat` from `./pages/chat.js`, added `chat` to `CUSTOM`, and added `chat: 15` to `ORDER`
- `ui/style.css` — added `.chat-*` layout, list, stream, prose/code, folded `<details>` tool list, approval card, composer, retry bar, and narrow-screen (`<= 660px`) styles using the existing Liquid Glass CSS variables
- `ui/js/pages/chat.js` — Chat page UI: left chat list (60-char title, agent, repo, status dot, ordinal queue position), New chat pickers (agent, Qwen-only repo, mode, persisted via `store`), conversation stream with folded `<details>` tool blocks (`Used N tools`) and triple-backtick `<pre>` blocks + preserved line breaks rendered exclusively via `.textContent`, approval card (**Allow once** / **Deny**), bottom composer (`Enter` sends/queues, `Shift+Enter` newline, **Stop** button while active, **Try again** keeping text and `key` on send failure), adaptive polling (`1.5 s` active / `5 s` idle) without redrawing the message box, and epoch/target guards on machine/page switches
- `docs/chat/PHASE_2.md` — this report

## Commands run

- `python3 -m unittest discover -s tests`
- Temporary dual-instance server check (`BRUMESSE_TEST_ECHO=1`, two isolated temp `HOME`s linked together on `127.0.0.1:18765` and `127.0.0.1:18766` / `18767`) verified in a live browser across all Phase 2 scenarios:
  1. New chat pickers (`Echo`, `Edit`, no repo picker shown)
  2. Send + line breaks + triple-backtick `<pre>` rendering
  3. Stop a running `sleep:5` turn (`Stop` button -> `Stopped`)
  4. Queue two turns (`sleep:3` + `queued follow-up` -> `1st in line` -> FIFO completion)
  5. Reload mid-turn during `sleep:3` -> reconnects and completes cleanly
  6. Switch machines mid-turn (`This machine` -> `Lab Machine` -> back to `This machine`) with zero late-reply bleed
  7. XSS payload `<img src=x onerror=alert(1)>` rendered strictly as text (`0` `<img>` tags, `0` alerts), plus narrow viewport (`780x700`) layout check with `0` console errors

## Last 20 lines of test output

```text
ollama-helper: value for OLLAMA_KEEP_ALIVE may only use letters, digits and _ . : - (got '30m\nExecStart=/bin/sh')
ollama-helper: value for OLLAMA_KEEP_ALIVE may only use letters, digits and _ . : - (got '1" "LD_PRELOAD=x')
ollama-helper: value for OLLAMA_KEEP_ALIVE may only use letters, digits and _ . : - (got '$(id)')
ollama-helper: not an allowed setting: 'OLLAMA_KEEP_ALIVE' (allowed: OLLAMA_CONTEXT_LENGTH, OLLAMA_KEEP_ALIVE, OLLAMA_NUM_PARALLEL, OLLAMA_MAX_LOADED_MODELS, OLLAMA_FLASH_ATTENTION, OLLAMA_KV_CACHE_TYPE)
ollama-helper: value for OLLAMA_KEEP_ALIVE may only use letters, digits and _ . : - (got '30m\n')
..ollama-helper: run me with sudo
.ollama-helper: usage: ollama-helper start|stop|restart | env KEY=VALUE ...
ollama-helper: usage: ollama-helper start|stop|restart | env KEY=VALUE ...
ollama-helper: usage: ollama-helper start|stop|restart | env KEY=VALUE ...
ollama-helper: usage: ollama-helper start|stop|restart | env KEY=VALUE ...
.....................................................................
----------------------------------------------------------------------
Ran 111 tests in 4.774s

OK
```

## Anything skipped or different from the spec

- Added a secondary **Queue** button next to **Stop** (visible only when a turn is active and the message box is non-empty) in addition to `Enter` in the message box, so mouse users can also queue a message while **Stop** remains visible.
- `echo` is listed in `GET /api/chat` only when `BRUMESSE_TEST_ECHO=1` is set in the environment; in normal runs and unit tests it remains unlisted.

## Surprises

- During the initial live browser run, `mount(el)` called `resetStreamState()` before `el.innerHTML = ...` created `#chatStream`, throwing `TypeError: Cannot set properties of null (setting 'textContent')`. Guarding `$("#chatStream", root)` in `resetStreamState()` fixed it and all 7 browser checks passed with 0 console errors.
