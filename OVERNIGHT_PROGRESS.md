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

- (none yet)

## Decisions made

- config.json is tracked and has pre-existing unstaged user modifications. Plan: `git rm --cached
  config.json` makes it untracked; the working-tree file (with the user's changes) stays on disk
  untouched and is never committed.

## Bugs found

- (none yet)

## Next step

1. Initial progress file (this file) + commit.
2. Hygiene: git rm -r _to_delete, untrack .DS_Store, rewrite .gitignore, commit.
3. config.json untracked + config.example.json + CONFIG_EXAMPLE_PATH + load_config() fallback, commit.
4. tests/ package (7 files, >=20 tests) + CI workflow, commit.
5. Run the gate, record the result, commit.