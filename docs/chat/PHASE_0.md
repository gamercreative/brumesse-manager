# Phase 0: Capture What the Agents Really Send

Captured against `main` at `88b9244` on branch `feature/chat` using `qwen` (`0.29.7`) and Hermes Agent (`hermes gateway run`) backed by an ephemeral local `ollama serve` (`v0.40.22`) serving `Qwen3.5:9B` on an isolated loopback port (`127.0.0.1:18434`) with temporary `HOME` / `HERMES_HOME` directories. No app code was changed, and no user config or `.env` files were read or modified.

## Files changed

- `docs/chat/qwen-help.txt` — `qwen --version` (`0.29.7`) and `qwen --help`
- `docs/chat/PHASE_0.md` — this report
- `tests/fixtures/chat/qwen_new.jsonl` — Qwen Code `stream-json` output creating `hello.txt` (`auto-edit`, prompt on stdin)
- `tests/fixtures/chat/qwen_resume.jsonl` — Qwen Code `stream-json` output updating `hello.txt` (`--resume <session_id>`, prompt on stdin)
- `tests/fixtures/chat/qwen_denied.jsonl` — Qwen Code `stream-json` output when asked to run a shell command in `auto-edit` mode
- `tests/fixtures/chat/hermes_capabilities.json` — `GET /v1/capabilities`
- `tests/fixtures/chat/hermes_run_created.json` — `POST /v1/runs` (`202 Accepted`)
- `tests/fixtures/chat/hermes_run_events.sse` — `GET /v1/runs/{run_id}/events` for a completed run with a `terminal` tool call
- `tests/fixtures/chat/hermes_run_done.json` — `GET /v1/runs/{run_id}` for the completed run
- `tests/fixtures/chat/hermes_run_waiting_approval.json` — `GET /v1/runs/{run_id}` while paused with `pending_controls`
- `tests/fixtures/chat/hermes_run_approval_events.sse` — `GET /v1/runs/{run_id}/events` through `approval.request`, `approval.settled`, and `run.completed` after denying via `POST /v1/runs/{run_id}/approval`
- `tests/fixtures/chat/hermes_run_approval_done.json` — `GET /v1/runs/{run_id}` after the denied-command run completed

## Commands run

- `git checkout -b feature/chat`
- `qwen --version` and `qwen --help` (saved to `docs/chat/qwen-help.txt`)
- Ephemeral `ollama serve` (`OLLAMA_HOST=127.0.0.1:18434`, `OLLAMA_CONTEXT_LENGTH=65536`)
- `qwen --output-format stream-json --approval-mode auto-edit --max-session-turns 12 --chat-recording --auth-type openai --openai-base-url http://127.0.0.1:18434/v1 --openai-api-key none -m Qwen3.5:9B` (new session, `--resume <session_id>`, and shell command request, each given its prompt on stdin)
- Ephemeral `hermes gateway run` (`API_SERVER_KEY` in process env, `API_SERVER_HOST=127.0.0.1`, `API_SERVER_PORT=18642`, isolated `HERMES_HOME` `config.yaml` with `model.provider: custom`, `model.context_length: 65536`, `model.ollama_num_ctx: 65536`, `approvals.mode: manual`)
- HTTP requests against `http://127.0.0.1:18642`:
  - `GET /v1/capabilities`
  - `POST /v1/runs`, `GET /v1/runs/{id}/events`, `GET /v1/runs/{id}` (finished run)
  - `POST /v1/runs`, `GET /v1/runs/{id}`, `POST /v1/runs/{id}/approval`, `GET /v1/runs/{id}/events`, `GET /v1/runs/{id}` (approval run)
- Sanitization and JSON / JSONL / SSE validation pass on all files under `docs/chat/` and `tests/fixtures/chat/`
- `python3 manager.py status`
- `python3 -m unittest discover -s tests`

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
Ran 94 tests in 3.302s

OK
```

## Differences from the spec

1. **Spec file path:** The prompt asked to read `docs/chat/CHAT_SPEC.md`, but the file in the repository is at `docs/CHAT_SPEC.md` (untracked; left untouched).
2. **Qwen CLI flags (`qwen` `0.29.7`):**
   - `-p, --prompt` is present, **but deprecated**: `[deprecated: Use the positional prompt instead. This flag will be removed in a future version.]` (`qwen-help.txt`).
   - Passing the prompt on **stdin** (with `--input-format text`, the default) works without `--prompt` or a positional query.
   - `--approval-mode` accepts 5 values (`plan`, `default`, `auto-edit`, `auto`, `yolo`), not only the 3 (`plan`, `auto-edit`, `yolo`) listed in Phase 0/4.
   - `--output-format stream-json`, `-r, --resume`, `--max-session-turns`, and `--chat-recording` are all present.
3. **Qwen `stream-json` event structure (`tests/fixtures/chat/qwen_*.jsonl`):**
   - Line 1 is `{"type": "system", "subtype": "init", "session_id": "...", "tools": [...], "permission_mode": "...", ...}`. Every subsequent event also carries `"session_id"`.
   - Unknown event types appear, e.g. `{"type": "stream_event", "event": {"type": "goal_state", ...}}`.
   - `assistant` events place blocks in `event["message"]["content"]` (list of objects), with block types `"thinking"`, `"text"`, and `"tool_use"` (`{"type": "tool_use", "id": "...", "name": "...", "input": {...}}`). Phase 4 must ignore `"thinking"` blocks so reasoning is not emitted as assistant answer text.
   - **Tool results are emitted as `"type": "user"` events**, not inside `"assistant"` events: `event["message"]["content"]` contains `{"type": "tool_result", "tool_use_id": "...", "is_error": bool, "content": ...}`.
   - Successful `result` events have `{"type": "result", "subtype": "success", "is_error": false, "result": "...", "permission_denials": [...], ...}`. In Qwen Code `0.29.7`, error `result` events (`is_error: true`) omit `"result"` and instead carry `"error": {"message": "..."}`.
4. **Qwen refused shell tool in `auto-edit` mode (`tests/fixtures/chat/qwen_denied.jsonl`):**
   - In non-interactive mode (`--input-format text`) with `--approval-mode auto-edit`, Qwen Code `0.29.7` pre-excludes `run_shell_command` (and `monitor`) from tool registration before the turn starts. `init.tools` has no shell execution tool at all.
   - As a result, asking Qwen to run a shell command in `auto-edit` does **not** trigger a runtime permission prompt or populate `result.permission_denials` (it stayed `[]`); instead, if the model attempts a shell tool call (e.g. `bash`), it receives a `"type": "user"` `tool_result` with `"is_error": true` (`Tool "bash" not found in registry...`).
5. **Hermes gateway API enablement:**
   - Hermes (`gateway/config_env.py`) does not check `API_SERVER_ENABLED`. Setting a strong `API_SERVER_KEY` (at least 16 characters passing `has_usable_secret`) enables `Platform.API_SERVER` automatically unless `platforms.api_server.enabled: false` is explicitly set in `config.yaml`. (Phase 3's plan to read `API_SERVER_KEY` and `API_SERVER_PORT` matches Hermes.)
6. **Hermes `/v1/runs` and approval field names (`tests/fixtures/chat/hermes_*.json`, `*.sse`):**
   - `POST /v1/runs` returns HTTP `202` with `{"run_id": "...", "status": "started", "replayed": false}`.
   - While waiting for approval, `GET /v1/runs/{run_id}` reports `"status": "waiting_for_approval"` (note the underscore difference from Brumesse's internal `"waiting_approval"` turn status).
   - **ID field mismatch between read and write:** Each item in `pending_controls` (and the `approval.request` SSE event) names the identifier **`"prompt_id"`**, whereas `POST /v1/runs/{run_id}/approval` requires **`"request_id"`** in the request body (`{"request_id": prompt_id, "execution_generation": int, "choice": "once" | "deny"}`) and rejects missing or extra keys with HTTP `400` (`invalid_params`).
   - `pending_controls` items include `"kind"` (`"approval"` or `"clarify"`), `"prompt_id"`, `"execution_generation"`, `"command"`, `"description"`, and `"choices"`. Phase 3 should filter for `kind == "approval"`.
   - When a run is stopped/interrupted under Hermes's `session_authority`, Hermes sets `"status": "cancelled"` (and SSE `"run.cancelled"`) rather than `"interrupted"`; a lost owner epoch can also report non-terminal `"status": "unknown"`.
   - Hermes SSE frames (`GET /v1/runs/{run_id}/events`) include `id: <seq>` lines and blank frame separators in addition to `: open` / `: keepalive` / `: stream closed` comment lines and `data: <json>` lines. Observed events include `tool.started`, `tool.completed`, `approval.request`, `approval.settled`, `message.delta`, and `run.completed`.

## Anything skipped

- Nothing skipped from the Phase 0 requirements; all requested help text and Qwen / Hermes fixtures were captured.

## Surprises

1. **Remote endpoint offline:** `http://192.168.1.125:8080/v1` (which both user configs point to) was unreachable (`Connection refused`) during Phase 0 capture, so all runs used an isolated local `ollama serve` with `Qwen3.5:9B`.
2. **Hermes 64K context floor:** Hermes Agent (`agent/agent_init.py`) raises `ValueError` and fails the turn (`context_overflow`) whenever the served/configured context window is below `64,000` tokens (tested and failed at `8192` and `32768`; succeeded at `65536`). Worth noting for Phase 3/5 because `hm/hermes.py` currently defaults `hermes_endpoint_ctx` to `32768`.
3. **Token-split user paths in SSE deltas:** When `pwd` ran inside a user home directory, Hermes's streamed `message.delta` events split the path across multiple token chunks (each chunk needed sanitization in `hermes_run_events.sse`).
4. **Qwen 9B drift after repeated tool errors:** In `qwen_denied.jsonl`, after 6 failed attempts to invoke a non-existent shell tool, `Qwen3.5:9B` hallucinated an unrelated final response in Chinese (`<read_file path="/src/main.py">`), which is preserved verbatim in the fixture.
