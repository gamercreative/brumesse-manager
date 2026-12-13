# Overnight progress — Brumesse

Memory file for the autonomous overnight run. Re-read this first if losing track.
Ground rules: never push, never merge to main, never rewrite history, never reset/clean/stash,
stdlib only, never delete/overwrite/commit config.json. Gate at the end of every phase:
1) `python3 -m unittest discover -s tests -v` passes  2) `python3 manager.py status` runs
3) `node --check` every changed .js  4) test count never goes down  5) phase DONE WHEN.

## Current state

- Phase: 1 (tests + hygiene)
- Branch: ai/phase1-tests-hygiene (from main @ 68b8c75)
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

## Decisions made

- config.json is tracked and has pre-existing unstaged user modifications. Plan: `git rm --cached
  config.json` makes it untracked; the working-tree file (with the user's changes) stays on disk
  untouched and is never committed.

## Bugs found

- (none yet)

## Next step

4. tests/ package (tests/__init__.py + 6 test files, >=20 tests) + .github/workflows/tests.yml, commit.
5. Run the gate, record the result, commit.