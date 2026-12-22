# Phase 1: Records, Queue, and Routes

Built on branch `feature/chat` on top of Phase 0 (`1b772d3`). All Phase 1 store, worker, HTTP route, guard, and CLI features are implemented and tested with no external dependencies (Python 3.9 standard library only).

## Files changed

- `hm/paths.py` — added `CHAT_DB` and `CHAT_WORKTREES` under `STATE_DIR`
- `hm/config.py` — added `chat_enabled`, `chat_remote`, `chat_allow_full`, and `chat_repos` to `DEFAULTS`
- `hm/chat_store.py` — SQLite store at `CHAT_DB` (`0600`, WAL mode, `busy_timeout=5000`, per-call connections, `chats`/`turns`/`events` tables, FIFO queue claiming, idempotency `key`, restart recovery, 20,000-char prompt/event limits, `public_chat()` redacting `worktree`)
- `hm/chat_agents.py` — `Agent` / `Result` interface, `HermesAgent` and `QwenAgent` availability descriptors (placeholders until Phases 3 and 4), test-only `EchoAgent` (`echo`, hidden from `/api/chat` listings and gated behind `BRUMESSE_TEST_ECHO=1`), and mode/repo validation
- `hm/chat_worker.py` — single-thread FIFO `Worker` holding an exclusive `fcntl.flock` on `<STATE_DIR>/chat.lock`, startup `recover_interrupted()`, 1 s queue polling + `wake()`, crash isolation, and cooperative `ctx.stopped()`
- `hm/server.py` — single `_chat_guard(req)` (403 when `chat_enabled` is off, or when `req.remote` and `chat_remote` is off), all 9 `remote_ok=True` `/api/chat*` routes, and starting `chat_worker` in `serve()` only when `chat_enabled` is on
- `hm/cli.py` — `manager.py chat`, `chat on|off`, `chat remote on|off`, `chat repo add|remove` (Git repo validation, `shlex.split` on `--check`, printing allowed command back), `chat list [--json]`, `chat send`, and `chat show`
- `tests/test_runner_http.py` — changed `test_system_action_is_403_and_never_runs` from Mac-only `gpu` to cross-platform `apply`
- `tests/test_status.py` — patched `Darwin()` platform in `StatusTest` so `test_local_payload` does not depend on the host OS
- `tests/test_chat_store.py` — unit tests for `0600` DB mode, WAL, FIFO ordering, idempotency keys, title/prompt limits, event truncation/paging, recovery, stop, and discard
- `tests/test_chat_worker.py` — unit tests for `echo` FIFO execution, stopping running turns, crashing agent isolation, `chat.lock` exclusion, and approval `once`/`deny`
- `tests/test_chat_http.py` — unit tests for both 403 guards across all `/api/chat*` routes, `echo` omission, repo-path redaction, 400 validation, idempotency/stop/discard over signed HTTP, and `manager.py chat` CLI commands
- `docs/chat/PHASE_1.md` — this report

## Commands run

- `python3 -m unittest discover -s tests`
- Simulated Linux test run (`sys.platform = "linux"` with temp `XDG_CONFIG_HOME` / `XDG_STATE_HOME` across `tests.test_runner_http`, `tests.test_status`, `tests.test_chat_store`, `tests.test_chat_worker`, `tests.test_chat_http`)
- `grep -rn "sys\.platform\|os\.name" hm/chat_*.py hm/paths.py hm/config.py hm/server.py hm/cli.py`
- `python3 manager.py chat` and `python3 manager.py --help`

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
Ran 111 tests in 4.726s

OK
```

## Anything skipped or different from the spec

- `HermesAgent.available()` currently checks `hermes.installed()` only; reading `API_SERVER_KEY` / `API_SERVER_PORT` from `<HERMES_HOME>/.env` is deferred to Phase 3 per Rule 8.
- `HermesAgent.run()`, `QwenAgent.run()`, `GET /api/chat/diff`, and `POST /api/chat/pr` return clear Phase 1 placeholders; real execution and Git worktree/PR flows belong to Phases 3 and 4.
- `EchoAgent` (`echo`) is accepted by `validate_new_chat` only when `BRUMESSE_TEST_ECHO=1` is set (and is always omitted from `GET /api/chat`).
- `chat_store.list_chats()` and `chat_store.queue_snapshot()` initialize `chat.db` (`0600`) on first read if it does not yet exist.

## Surprises

1. In Python's `sqlite3`, calling `conn.executescript()` inside an explicit `BEGIN IMMEDIATE` transaction implicitly commits before running the script, causing `COMMIT` to raise `OperationalError: cannot commit - no transaction is active`. Splitting schema DDL into individual `conn.execute()` statements inside `_tx(conn)` resolved this cleanly.
2. In `tests/test_status.py`, `StatusTest` needed both `patched_platform(Darwin())` and ensuring the `desktop` component (gated by `needs="hermes_desktop"` at import time) is registered during the test when run under `sys.platform = "linux"`.
