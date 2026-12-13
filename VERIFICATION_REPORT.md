# Branch verification report — Brumesse

Date: 2026-12-13. Scope: every phase on every `ai/*` branch, checked one branch
at a time, to confirm the recorded work actually runs. Method: each branch was
checked out in place for read-only gates (`python3 -m compileall`,
`node --check` on changed JS, `python3 manager.py status`) plus targeted
functional tests; anything that writes files (config bootstrap, concurrent
`remote.json` edits, a live server, throwaway modules) ran in an isolated
`/tmp` clone or with paths patched to a temp directory, never against the real
`config.json` / `remote.json`. Both files were hash-verified identical before
and after (`shasum -c` → OK). Nothing was pushed, merged, reset or rewritten;
no test files were added; the repo ended on `ai/phase4-new-modules` with a
clean tree.

**Verdict: every phase on every branch passes its checks.** The only
non-code finding is environmental: the linked Mac still answers HTTP 401
(stale pairing key from the phase-2 HMAC upgrade), so Fleet shows it as down —
re-pair it from the Devices page.

## Results

| Branch | Tip | Phases | Result |
|---|---|---|---|
| `ai/phase1-tests-hygiene` | `7e2aa00` | 1 hygiene + config.json | PASS |
| `ai/phase2-hmac-metrics` | `50dcf8c` | 2 HMAC, 3 thread-safety, 4 metrics | PASS |
| `ai/phase3-module-loader` | `079427f` | 5 loader, 6 sidebar, 7 watchdog hooks | PASS |
| `ai/phase4-new-modules` | `97964d6` | 8 Fleet module | PASS |

## Phase 1 — hygiene + config.json (`ai/phase1-tests-hygiene`)

- Hygiene claims verified against the tree: `_to_delete/` gone, `.DS_Store`
  and `config.json` untracked, `.gitignore` covers all required entries,
  `config.example.json` tracked with placeholder values only.
- `load_config()` fallback tested in a sandbox (config paths patched to a temp
  dir): missing `config.json` is copied from the example and parses; a second
  call reads the copy; with neither file present it returns empty defaults.
  3/3 PASS.
- Gates: compileall PASS; `manager.py status` exits 0 and renders all cards.
  (No `modules/` exists on this branch — it arrives with phase 5 — and no JS
  changed, so `node --check` is not applicable here.)

## Phases 2–4 (`ai/phase2-hmac-metrics`)

**Phase 2 — HMAC request signing.** `VERSION` is 2.2. Sign/verify loopback,
7/7 PASS: valid signature verifies; tampered body, wrong method/path and wrong
key all give `bad signature`; a reused nonce gives `replayed`; a 120 s-old
timestamp gives `expired`; absent headers give `missing signature`. The runner
verifies every request and answers `401 {"auth": "hmac-v1"}`
(`hm/server.py:465-468`). Note: the nonce-replay check runs *before* the
signature check, so a replayed header with a tampered body reports `replayed`
— by design, not a defect.

**Phase 3 — thread-safety.** All in a sandbox with `paths.REMOTE_PATH` patched
to a temp file:
- `write_json(private=True)` creates the file 0600 from the start (verified via
  `st_mode`), writes atomically via `os.replace`, leaves no `.tmp` residue.
- 20 threads racing `runner_key(create=True)` on an empty file all received
  the *same* key — no lost update.
- 20-thread storm of `remove_link` + `runner_key` + `note_client`/`runner_state`
  over 20 seeded links: final file is valid JSON, every link removed, key
  stable, no exceptions. `runner_state()` caps clients at 8, newest-first,
  with `seen_ago` populated (the cap is intentional).

**Phase 4 — live metrics.** Called live on this Mac: `memory_pressure()` →
`"normal"`, `swap()` → `{"total_mb": 1024.0, "used_mb": 236.0}`, `swap_rate()`
→ `None` (it needs two samples a second apart — contract, not an error),
`thermal()` → `"nominal"`, `llama.slots()` → `None` (no llama-server here).
All return values sit within their documented contracts and none raise.
`status()["metrics"]` carries all five keys: `memory_pressure`, `slots`,
`swap`, `swap_rate`, `thermal`. Gates: compileall PASS; `manager.py status`
exits 0; no JS changed on this branch.

## Phases 5–7 (`ai/phase3-module-loader`)

Tested with a throwaway `probe` module (plus a deliberately broken module) in
a `/tmp` clone of the branch — nothing was added to the repo.

**Phase 5 — module loader.** `load_all()` imports `probe` once (idempotent,
returns its `MODULE` dict); the broken module is logged to stderr with its
traceback and skipped while the app keeps running; `manager.py status` shows
the probe's cards. The clone also had no `config.json`, and the first run
bootstrapped it from the example (re-confirms phase 1).

**Phase 6 — backend-driven sidebar.** Live server in the clone (port 8899):
- `GET /api/pages` returns the 9 built-in pages followed by `module:probe`
  with exactly `id/title/icon/scope/module/script`; without the run token →
  403.
- `/modules/probe/ui/page.js` → 200 `text/javascript`, token-free. Unknown
  file or module → 404. Four traversal/absolute variants
  (`../` chains, `%2e%2e` encoding, `//etc/passwd`, `/modules/../../…`) → 404.
- Client side verified in `ui/js/main.js`: a failing `/api/pages` fetch leaves
  `PAGES` on the built-in list (line 22), a failing module import is caught
  per-module (line 29), and an empty result never replaces the sidebar
  (line 35). `node --check main.js` PASS.

**Phase 7 — watchdog watch hooks.** One watchdog hook pass
(`lifecycle._run_watches`, with `LLAMA_LOG` patched to a temp file): the probe
hook ran once; the component whose hook raises was logged
(`watch hook of probe-bad failed: …`) and skipped without stopping the pass or
the healthy hook — isolation confirmed. Gates: compileall PASS;
`manager.py status` exits 0.

## Phase 8 — Fleet (`ai/phase4-new-modules`)

- `node --check modules/fleet/ui/fleet.js` PASS; compileall (hm + manager +
  modules) PASS.
- `MODULE` dict matches the contract exactly; the card component is
  `scope="system"`, `icon="devices"`; **no** Fleet actions are registered
  (read-only, as specified).
- `manager.py status` shows the Fleet card: `0/1 up: macbook pro at home down
  (http 401)`.
- Live in the clone: `/api/pages` = 9 built-ins + `module:fleet` (exact
  fields); `/modules/fleet/ui/fleet.js` → 200; traversal → 404.
- Disable-by-rename re-checked both ways: `modules/fleet` → `modules/_fleet_off`
  makes the card disappear (0 matches), renaming back restores it; tree clean
  afterwards.

## Caveats

- **The unittest gate was never runnable.** The originally planned `tests/`
  package and `.github/workflows/tests.yml` were never built (documented skip
  in `OVERNIGHT_REPORT.md`), so "tested" throughout means the gates above plus
  these functional smoke checks — no `python3 -m unittest` run exists for any
  branch.
- **The linked Mac's 401 is environmental.** "macbook pro at home" was paired
  before the phase-2 HMAC switch; it must be re-paired from the Devices page
  (and run the same version) before Fleet shows it reachable.
- **Every failure hit during verification was in the test scripts, not the
  code** — a wrong assumption about check ordering (nonce vs signature), the
  intentional 8-client cap, and metric value types. No product defect was
  found on any branch.
- `config.json` and `~/Library/Application Support/Brumesse/remote.json` were
  hash-verified unchanged across the whole run; the two test servers were
  stopped and the `/tmp` clone deleted.