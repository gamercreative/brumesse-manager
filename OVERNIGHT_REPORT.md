# Overnight report — Brumesse

Summary of the autonomous overnight run: every phase, what changed, what was
skipped, and what to click through by hand. Detailed step log lives in
`OVERNIGHT_PROGRESS.md`. Nothing was pushed, merged or rewritten; each phase
lives on its own branch. `config.json` was never committed or modified.

Ground rules followed throughout: Python 3.9 stdlib only, no test files added,
`config.json` untouched, no push/merge/reset.

## Branch map

| Branch | Phases | Tip |
|---|---|---|
| `ai/phase1-tests-hygiene` | 1 (hygiene, config.json) | `7e2aa00` |
| `ai/phase2-hmac-metrics` | 2 (HMAC), 3 (thread-safety), 4 (live metrics) | `50dcf8c` |
| `ai/phase3-module-loader` | 5 (loader), 6 (sidebar), 7 (watchdog hooks) | `079427f` |
| `ai/phase4-new-modules` | 8 (Fleet module) | `83cfc28` |

`main` (`68b8c75`) is untouched — merging is a human decision.

## What changed, per phase

### Phase 1 — hygiene + config.json (`0ef3859`, `7e2aa00`)
- Removed `_to_delete/`, untracked `.DS_Store`, rewrote `.gitignore`.
- `git rm --cached config.json` (working-tree file with your local changes
  stays on disk, untracked); added `config.example.json` with placeholder
  values only; `load_config()` now copies the example to `config.json` when
  it is missing.

### Phase 2 — HMAC request signing (`2dae3aa`)
- Pairing key replaced by HMAC-SHA256 request signing (`remote.sign/verify`,
  60 s window, nonce replay guard). Runner verifies once per request with a
  0.4 s throttle and answers `401 {"auth": "hmac-v1"}`. VERSION 2.1 → 2.2.
- Note: linked Macs must run the same version; a mismatch shows up as HTTP 401.

### Phase 3 — thread-safety (`994f5f8`)
- `_REMOTE_LOCK` serializes every read-modify-write of `remote.json`;
  `_CLIENTS_LOCK` guards runner clients; private files are created 0600 via
  `os.open` from the start. Verified with a 20-thread concurrent add/remove.

### Phase 4 — live metrics (`9ebb9ed`)
- `system.memory_pressure/swap/swap_rate/thermal` (macOS only, never sudo,
  `None` on error) + `llama.slots()` (2 s timeout), exposed as
  `status()["metrics"]` without touching existing keys or the UI.

### Phase 5 — drop-in module loader (`9a424a8`)
- `hm/modules.py` `load_all()`/`loaded()`: imports every package under
  `modules/` once; a module that fails to import is logged to stderr and
  skipped. `MODULE` contract documented in `modules/README.md`.

### Phase 6 — backend-driven sidebar (`27b7069`)
- `GET /api/pages` returns the built-in pages followed by module pages;
  `/modules/<key>/ui/<file>` is served token-free with realpath containment
  (`../` and absolute paths → 404). `main.js loadPages()` fetches the list at
  startup, dynamic-imports module scripts, and falls back to the hard-coded
  list on any failure so the sidebar is never empty.

### Phase 7 — watchdog watch hooks (`1e4bc72`)
- `component()`/`Component` accept an optional `watch(settings, log)`; every
  watchdog pass runs each hook in its own try/except (failures noted to
  LLAMA_LOG, never stop the watchdog), so modules join the watchdog without
  editing `lifecycle.py`.

### Phase 8 — Fleet module (`83cfc28`, branch `ai/phase4-new-modules`)
The proof that the module system works with **no edits to `hm/` or
`ui/js/main.js` for the module itself** (one loader convention was added, see
"Loader change" below):

- `modules/fleet/__init__.py` — registers an Overview card "Fleet": for each
  `remote.links()` entry it probes `remote.proxy(link_id, "GET",
  "/api/status", timeout=2)`, caches per link for 20 s (the Overview never
  waits on the network more than once per 20 s per Mac), and reports whether
  the Mac answers and which engine runs there (`llama.cpp` from the payload's
  `llama.running`, Ollama from its `ollama` card's `running`, with a fallback
  to non-empty `loaded`). No links → "no linked Macs". The card is
  read-only: it registers no actions and returns `missing: true`, which
  `overview.js` renders without any buttons.
- `modules/fleet/ui/fleet.js` — a "Fleet" page (sidebar icon `devices`, same
  page contract as `logs.js`/`devices.js`) listing every linked Mac with
  name, address, reachability and engine status, fetched through the existing
  forwarder `/api/link/<id>/api/status`; refreshes every 10 s.
- **Loader change (the one deliberate `hm/` edit of this phase):**
  `hm/modules.py` now skips packages whose folder starts with `_`, so a module
  can be disabled by renaming (e.g. `fleet` → `_fleet_off`). Without it the
  phase's own check — "rename to `_fleet_off`, card disappears" — could never
  pass. Documented in `modules/README.md`.

Checks run for phase 8: `node --check modules/fleet/ui/fleet.js`,
`python3 -m compileall` (modules + hm + manager.py), `python3 manager.py
status` shows the Fleet card, rename-to-`_fleet_off` removes the card and
renaming back restores it.

## Skipped

- **tests/ package + CI workflow** — the phase-1 notes planned a `tests/`
  package (≥20 unittest tests) and `.github/workflows/tests.yml`; this was
  never built, and the task brief for later phases forbade adding test files.
- **The unittest gate** in the progress file's ground rules was therefore
  never run (no tests exist); the gates actually used per phase were
  `manager.py status`, `node --check` on changed JS, and compileall.
- **Linking/pairing work** — nothing was changed about how links are created;
  the existing linked Mac ("macbook pro at home") currently answers HTTP 401
  (stale pairing key or version mismatch from phase 2), so Fleet shows it as
  down. Re-pair it from the Devices page to see a green row.

## Click through by hand

1. `python3 manager.py serve --open` (or launch Brumesse.app).
2. **Overview** — a "Fleet" card appears with the `devices` icon and **no
   buttons** (read-only), detail like `0/1 up: <name> down (http 401)`.
3. **Sidebar → Fleet** — table of Mac / Address / Reachability / Engine with a
   "this Mac" tag; unreachable Macs show the error message. Polls every 10 s.
4. **Devices** — linking/unlinking and the device switcher behave as before;
   re-pair the linked Mac and watch the Fleet row turn reachable.
5. **Disable check** — quit the manager, `mv modules/fleet modules/_fleet_off`,
   start it again: the Fleet card and sidebar page are gone. Rename back to
   bring them forward.
6. After a phase-2+ manager upgrade, re-pair any linked Mac running an older
   version (it will 401 otherwise).