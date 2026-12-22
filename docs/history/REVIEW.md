# Review of the Dec 13 overnight run

Reviewed 2026-12-17 against 68b8c75 (last known good). Tag `pre-review` marks the state before
any fix (9d76eec, tip of `ai/phase4-new-modules`).

## Where the work was

Four stacked branches, one linear chain of 18 commits on top of 68b8c75, nothing uncommitted.
The working tree was clean apart from the ignored live `config.json`, so no `wip/` branch was
needed. `qwen/audit-phase1` points at 68b8c75 and holds nothing. A local notes ref
`refs/notes/ai-attribution` exists (not pushed, left alone).

| Branch | Commits |
|---|---|
| `ai/phase1-tests-hygiene` | hygiene, untrack `config.json` |
| `ai/phase2-hmac-metrics` | HMAC signing, thread-safety, live metrics |
| `ai/phase3-module-loader` | drop-in loader, `/api/pages` sidebar, watchdog hooks |
| `ai/phase4-new-modules` | Fleet module, verification report |

## How it was checked

- Read the full diff against 68b8c75.
- `manager.py status`, then `manager.py serve` on port 8799 with a temporary HOME and a temp
  copy of `config.json`. The runner was forced onto 127.0.0.1:18766 so nothing listened on the LAN.
- Clicked Overview, llama.cpp, Models, Devices and Settings in a browser: all render, and the
  Air's settings and both machines' presets are intact.
- Probed the runner directly with signed, unsigned, replayed and wrong-key requests.
- Scanned all history for keys, tokens and passwords: none. `config.json` as tracked in
  68b8c75 holds no secrets (pairing keys live in `remote.json`).

**There are no tests.** The plan says the run built a unittest suite. It did not: the
overnight report admits `tests/` was never written, and "all phases PASS" in
VERIFICATION_REPORT.md means compileall, `node --check` and hand-run smoke scripts.
(Added 2026-12-22: `node --check file.js` can accept a broken ES module, depending on the Node
version, so that check proved nothing. CI uses `node --input-type=module --check < file`.)

## Verdict per change

| # | Change | Works? | Decision |
|---|---|---|---|
| 1 | Remove `_to_delete/`, untrack `.DS_Store`, tighter `.gitignore` | yes | **Keep.** Add the missing final newline. |
| 2 | Untrack `config.json`, add `config.example.json`; `load_config()` copies the example to `config.json` when it is missing | partly | **Fix.** See "Lost settings" below. Remove the copy-on-missing: it writes placeholder settings into the repo folder and hides the loss. Phase A does the real move. |
| 3 | HMAC-SHA256 request signing instead of sending the bearer key (60 s window, nonce cache) | yes, two bugs | **Keep and fix.** The key no longer crosses the network, which matters on Wi-Fi. Bug 1: the nonce is recorded *before* the signature is checked, so an unauthenticated client can burn nonces and fill the 10 000-entry cache (each eviction is an O(n) `min()`). Confirmed: a wrong-key request followed by a valid one with the same nonce gets `replayed`. Bug 2: with no key on file, `verify` signs with an empty key instead of refusing (only reachable if `remote.json` loses its key while the runner runs, but the old `key_ok` refused). |
| 4 | VERSION 2.1 → 2.2, `hello` reports `auth: hmac-v1`, clear error for a version mismatch | yes | **Keep.** Both machines must run 2.2: the Pro is still on 2.1, which is why its link answers 401. |
| 5 | `_REMOTE_LOCK` / `_CLIENTS_LOCK`, `hello()` kept outside the lock | yes | **Keep.** A real race between handler threads. |
| 6 | `write_json(private=True)` creates the file 0600 from the start | yes | **Keep.** |
| 7 | `read_body()`: negative or bad Content-Length is a 400; the body is read once so it can be signed | yes | **Keep.** |
| 8 | Live metrics: `memory_pressure`, `swap`, `swap_rate`, `thermal`, `llama.slots` in `status()["metrics"]` | runs | **Drop.** No page reads them, yet every 2 s status poll spawns 3 subprocesses and an HTTP call. `swap()` duplicates `memory.swap_used_mb`. `swap_rate` keeps one global sample, so two windows polling get wrong rates. The `sys.platform` checks belong in the platform layer. Memory pressure comes back in Phase B/E as part of `platform.memory()` with a real panel to show it. |
| 9 | `hm/modules.py` drop-in loader for top-level `modules/` | yes | **Keep for now, revisit in Phase E.** It is small, isolates a failing module, and is the "plugin auto-discovery" the plan asks for. Its only user is Fleet (dropped below), so Phase E must give it a real user or remove it. |
| 10 | `/api/pages` + `/modules/<key>/ui/*` (token-free) + `main.js loadPages()` dynamic-importing module JS | **no** | **Drop.** Phase E replaces it with `/api/manifest`, and modules shipping their own JavaScript is what Phase E is meant to avoid. The served route also accepted `..` as a module name (it resolved to `ui/`, harmless but sloppy), and `/api/pages` was allowed remotely. |
| 11 | Watchdog `watch(settings, log)` hooks on components | yes | **Drop.** No component uses them. Add it back when a second engine needs watching. |
| 12 | Fleet module (Overview card + page) | **no** | **Drop.** The page never loads: `fleet.js` imports `"../core.js"`, which resolves to `/modules/fleet/core.js` and 404s (seen in the browser console). The card does network I/O inside `status()`: a dead link adds up to 2 s to an Overview poll every 20 s, and a linked machine viewing this one would trigger the probes too. It abuses `missing: true` to hide buttons. The device switcher already shows which links answer. Phase E's proof table panel will cover "linked machines" properly. |
| 13 | `OVERNIGHT_PROGRESS.md`, `OVERNIGHT_REPORT.md`, `VERIFICATION_REPORT.md` at the repo root | n/a | **Drop.** Run logs, not docs, and they claim the Fleet page works. This file replaces them. |

## Found on the way (older than the overnight run)

`util.write_json` always wrote through `<file>.tmp`, so two saves at the same moment (two
windows, or a save racing the runner noting a client) renamed each other's temp file away and
one save failed with `FileNotFoundError`. `~/Library/Logs/Brumesse.log` shows it on 2.1 for both
`config.json` and `remote.json`: settings changes were silently lost. Fixed with a unique temp
file per write; `tests/test_util.py` reproduces it.

## Lost settings (needs your attention on the Pro)

`config.json` was tracked and shared between the Macs through git. Commit 7e2aa00 untracks it.
When the Pro next pulls main, git will **delete** its `config.json` if it is unchanged there,
or refuse the pull if it has local edits. Before this review, `load_config()` would then have
quietly replaced it with the placeholder example, and the Pro would have lost its presets.

The Pro's settings are safe in history (68b8c75 has the `akrams-MacBook-Pro` section).
Phase A's one-time migration will recover them: if there is no config in the new location and
no `config.json` in the repo, it reads the last tracked `config.json` from git history.
Until Phase A lands, don't pull on the Pro.

## Security check

| Item | Before (68b8c75) | After the overnight run | After the fixes |
|---|---|---|---|
| Window token (`X-Token`) | every `/api/` call | `/modules/*` served without it | back to every call except `/` and `/ui/` |
| Host header check | yes | yes | yes |
| Pairing key on the wire | sent as a bearer token | never sent (HMAC) | never sent |
| Replay protection | none | nonce + 60 s window, poisonable | nonce recorded only after a valid signature |
| Remote scopes (`remote_ok`, `engine`/`system`) | enforced | unchanged, plus `/api/pages` | unchanged |
| Secrets in git | none | none | none |

## Not covered by this review

- Linking against the real Pro: it runs 2.1 and answers 401 by design until it is updated.
- The Swift app was not rebuilt. It starts `manager.py serve` from this folder, so the Python
  changes are what matters. Step 2 starts the installed app once to confirm it.

## Incident during this run (2026-12-17)

Merging in Step 2 cost the Air its `config.json` for a few minutes. `git switch main` moved the
checkout to 68b8c75, which still tracked `config.json`; git overwrites an *ignored* file without
asking, and the merge then deleted it. On the next start the Phase A migration found no repo
file and recovered 68b8c75's copy from git history, which lacks the Air's own section (Hermes on
the Pro's endpoint, runner on). Nothing ran on those settings (Start all at launch is off) and
nothing was saved. The pre-review backup in `~/Documents/code/brumesse-backup-2026-12-17/` was
restored over it and verified identical. Settings now live outside the repo, so a checkout can't
touch them again.
