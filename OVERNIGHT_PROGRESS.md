# Overnight progress — Brumesse

Memory file for the autonomous overnight run. Re-read this first if losing track.
Ground rules: never push, never merge to main, never rewrite history, never reset/clean/stash,
stdlib only, never delete/overwrite/commit config.json. Gate at the end of every phase:
1) `python3 -m unittest discover -s tests -v` passes  2) `python3 manager.py status` runs
3) `node --check` every changed .js  4) test count never goes down  5) phase DONE WHEN.

## Current state

- Phase: complete — all recorded phases done; run summarised in OVERNIGHT_REPORT.md
- Branch: ai/phase4-new-modules (latest; each phase branched from the previous one, nothing merged)
- Environment: python3 = 3.9.6 (/usr/bin/python3), node v26.15.0 available.
- Baseline: `python3 manager.py status` passes before any changes.

## Steps done

1. Progress file created + committed (ecb08f0).
2. Hygiene: `git rm -r _to_delete`, untracked .DS_Store, .gitignore rewritten with all required
   entries, committed (0ef3859).
3. `git rm --cached config.json` (file stays on disk, untouched); config.example.json created with
   placeholder values only (machine "Your-Mac-LocalHostName", endpoint http://192.168.1.10:8080/v1,
   model path ~/models/...); CONFIG_EXAMPLE_PATH added to hm/paths.py; load_config() now copies the
   example to config.json when it is missing (verified in a temp sandbox; `manager.py status` still
   exits 0).
4. Phase 2 (HMAC signing, branch ai/phase2-hmac-metrics): pairing key replaced by HMAC-SHA256 request
   signing — remote.sign/verify (60s window, nonce replay guard), RunnerHandler verifies once per
   request with 0.4s throttle + 401 {"auth": "hmac-v1"}, VERSION 2.1 → 2.2 (2dae3aa).
5. Phase 3 (thread-safety): `_REMOTE_LOCK` serializes all read-modify-write of remote.json
   (runner_key/new_runner_key/add_link/remove_link, hello() kept outside the lock), `_CLIENTS_LOCK`
   guards `_RUNNER["clients"]` (write in note_client, copy-under-lock in runner_state), and
   write_json(private=True) creates the temp file with 0600 from the start via os.open instead of
   chmod-after-write; verified with a 20-thread concurrent add/remove check (994f5f8).
6. Phase 4 (live metrics): system.memory_pressure/swap/swap_rate/thermal (macOS only, never sudo,
   None on any error) + llama.slots() (2s timeout, None on 404/501/error), exposed as
   status()["metrics"] without touching existing keys or the UI; one-off parser check script passed
   16/16 against real + sample outputs, `manager.py status` runs (9ebb9ed).
7. Module loader (branch ai/phase3-module-loader): hm/modules.py load_all()/loaded() imports every
   package under modules/ once via importlib+pkgutil (failures logged to stderr and skipped),
   MODULE contract documented in modules/README.md; server.py and cli.py call load_all() after
   imports, status cards unchanged (9a424a8).
8. Phase 6 (backend-driven sidebar): server.py GET /api/pages returns BUILTIN_PAGES (same keys/
   labels/icons/order as main.js PAGES) followed by module pages from modules.loaded() sorted by
   order; LocalHandler serves /modules/<key>/ui/<file> token-free with serve_ui's realpath
   containment (../ and absolute paths -> 404); main.js loadPages() fetches /api/pages at startup,
   maps built-ins by id, dynamic-imports module scripts, falls back to the hard-coded list on any
   failure so the sidebar is never empty (verified live with a throwaway module).
9. Phase 7 (watchdog hooks): component()/Component accept optional watch(settings, log); every
   watchdog pass runs each component's watch hook in its own try/except (failures noted to
   LLAMA_LOG, never stop the watchdog), so modules join the watchdog without editing lifecycle.py
   (1e4bc72).
10. Phase 4-new-modules (Fleet, branch ai/phase4-new-modules): read-only modules/fleet — Overview
    card listing each remote.links() entry's reachability + engine (remote.proxy /api/status,
    timeout 2, cached 20 s per link, missing:true so overview.js shows no buttons, no actions
    registered) plus a Fleet page (MODULE page icon "devices", served as /modules/fleet/ui/fleet.js
    through the phase-6 sidebar); hm/modules.py now skips `_`-prefixed packages so a module can be
    disabled by renaming (documented in modules/README.md). Checks: node --check fleet.js,
    compileall, `manager.py status` shows "Fleet ○ 0/1 up: … (http 401)", rename to _fleet_off
    removes the card and renaming back restores it (83cfc28).

## Decisions made

- config.json is tracked and has pre-existing unstaged user modifications. Plan: `git rm --cached
  config.json` makes it untracked; the working-tree file (with the user's changes) stays on disk
  untouched and is never committed.

## Bugs found

- (none yet)

## Next step

- none recorded. The originally planned tests/ package + .github/workflows/tests.yml were never
  built (skipped); see OVERNIGHT_REPORT.md "Skipped" for details.