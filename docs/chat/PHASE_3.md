# Phase 3 — Hermes

## Files changed
- `hm/chat_agents.py`
  - Added `status=None` to `Result`.
  - Added `_parse_hermes_env_selected()` and `_hermes_api_config()` reading only `API_SERVER_KEY` and `API_SERVER_PORT` from `os.environ` then `<HERMES_HOME>/.env` (defaulting port to `8642`).
  - Implemented `HermesAgent`:
    - `available()`: checks `hermes.installed()`, non-empty `API_SERVER_KEY`, and `GET /v1/capabilities` with `1.5s` timeout (`capabilities_timeout`).
    - `run()`: starts runs via `POST /v1/runs` (`input`, `session_id="brumesse-" + chat["id"]`, `Idempotency-Key=turn["id"]`) with HTTP 429/503 retries up to `120s` (`retry_budget`, cancelable on stop); streams `GET /v1/runs/{run_id}/events` via reader thread + queue; coalesces `message.delta` chunks (flushed at most once per `1s`), skips `message.interim` when deltas already streamed, records `tool.started` / `tool.completed`, fetches `/v1/runs/{run_id}` on `approval.request` to normalize pending approval metadata, maps `run.completed` / `run.failed` / `run.cancelled` / `run.interrupted`, falls back to polling `GET /v1/runs/{run_id}` every `2s` (`poll_interval`) if the SSE stream drops before a terminal state, and cooperates with stop requests via `POST /v1/runs/{run_id}/stop` waiting up to `30s` (`stop_timeout`).
    - `approve()`: validates `"once"` / `"deny"`, verifies prompt ID against the saved turn record, reads `execution_generation` strictly from the saved DB turn (never from client input), posts `{"request_id", "execution_generation", "choice"}` to `/v1/runs/{run_id}/approval`, clears approval on HTTP 200/202/204, and on HTTP `409` re-reads `GET /v1/runs/{run_id}` to refresh or clear the saved approval record before raising `RuntimeError`.
- `hm/chat_worker.py`
  - Updated `Worker._run_one` to honor `Result.status` (`"stopped"` and `"interrupted"`).
- `tests/test_chat_hermes.py`
  - Added replay test suite using a local `ThreadingHTTPServer` backed by the Phase 0 `tests/fixtures/chat/hermes_*` fixtures covering `.env` selective parsing, normal streaming + `available()`, dropped stream fallback to polling, `once` and `deny` approvals, `409` stale approval re-read (both refreshed and cleared cases), cooperative stop and stop timeout, missing key, gateway down, and HTTP 429/503 retry + budget exhaustion.
- `docs/chat/PHASE_3.md`

## Spec notes / Phase 0 differences applied
- Approval read payloads (`pending_controls` and `approval.request`) use `prompt_id` while `POST /v1/runs/{id}/approval` requires `request_id` plus `execution_generation` and `choice`; `_build_approval_record()` stores both `prompt_id` and `request_id` on the turn's saved `approval` record so UI and API consumers align cleanly.
- Hermes reports `waiting_for_approval` and `cancelled`, mapped to Brumesse DB statuses `waiting_approval` and `stopped`.

## Commands run and results
- `grep -rn "sys\.platform\|os\.name" hm/chat_agents.py hm/chat_worker.py` -> exited 1 (no matches).
- `python3 -m unittest discover -s tests` (run outside sandbox for loopback test servers):
  Last lines:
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
  Ran 122 tests in 14.724s

  OK
  ```

## Surprises / skipped items
- Phase 0's `tests/fixtures/chat/hermes_run_approval_done.json` and `hermes_run_approval_events.sse` were captured from a denied command, so the test replay server returns `"Removed `/tmp/empty_dir`."` for `"once"` and the verbatim fixture output for `"deny"`.
- No live Hermes gateway daemon was invoked during unit tests; all HTTP/SSE behavior was verified via the fixture replay server.
