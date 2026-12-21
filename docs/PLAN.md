# Plan: land the chat work, then make it better

Written on 2026-12-22 against `main` at `88b9244` and `feature/chat` at `1fb5f48`. This file is
enough to continue the job from a new session: read it, then `docs/ARCHITECTURE.md`,
`docs/CHAT_SPEC.md` and `docs/chat/PHASE_0.md` to `PHASE_3.md`. Tick a box only when its check
passes. Add a line to the progress log for every slice.

## Goal

1. **Land and clean.** The chat work is fixed, tested on macOS and Linux, and merged. `main` is the
   only branch, locally and on GitHub, with no open PRs. Then stop at Gate 1.
2. **Make it better.** Finish the chat (Qwen Code and Git), make it work with the home server,
   improve the window, secure the links, and get the repo ready for other people.

## Where the work happens

- Work in the worktree `brumesse-work`. The checkout `brumesse-manager` beside it is live: the
  installed app runs from it. Don't edit files, switch branches or run Brumesse there (except 1.6).
- The live checkout owns the local branch `main`, so never check `main` out in the worktree. Merge
  like this, and only when every check for the step is green:

      git fetch && git switch --detach origin/main && git merge --no-ff <branch>
      (run the checks)
      git push origin HEAD:main

## Decided, don't reopen

- One queue, one turn at a time: every agent shares one model.
- Brumesse can open a PR. It never merges one: no button, route or command.
- Chat, remote chat and Full mode are separate switches, all off by default.
- The home server must work without Tailscale. The Pro only serves the model.
- The desktop companion that is also called Brumesse is another project.

## Rules (reject any diff that breaks one)

1. The app is Python 3.9 standard library and plain JS. No build step, no new dependency.
2. Imports point down the layers in `docs/ARCHITECTURE.md`. No OS checks outside `hm/platform/`.
3. Never weaken a check, signature, scope or existing test. Only tests that assert behaviour this
   plan changes may change; name them in the commit.
4. Text from an agent, a repo or a linked machine is untrusted: `esc()` or `textContent`.
5. Commands run as argument lists, never through a shell.
6. Keys are never logged, returned by a route, put in settings or committed. Read only
   `API_SERVER_KEY` and `API_SERVER_PORT` from the Hermes `.env`.
7. New remote routes go through one guard function and return data only.
8. Every bug fix has a test that fails before the fix and passes after.
9. Tests and manual runs use a temporary HOME, XDG_CONFIG_HOME and XDG_STATE_HOME, and never ports
   8765, 8766 or 8642. The real settings, chat.db, Hermes and models are off limits.
10. No force push, no history rewrite, no `git branch -D`. If `git branch -d` refuses, stop and ask.

Ask first: deleting anything not listed here, a new dependency, other repo settings, touching
another machine, running a real model, going past a gate. If reality contradicts the plan, stop,
show the evidence and propose the change.

## Checks

    T=$(mktemp -d); HOME=$T XDG_CONFIG_HOME=$T/c XDG_STATE_HOME=$T/s python3 -m unittest discover -s tests
    for f in $(git ls-files 'ui/js'); do node --input-type=module --check < "$f" || echo "BAD $f"; done
    swiftc -typecheck app/main.swift        # macOS only

Use exactly that node command: plain `node --check file.js` passes on broken ES modules.

# Part 1: land and clean

- [x] **1.0** Verify the starting state (GitHub, branches, tests)
- [ ] **1.0** Push `land/chat` as a backup
- [x] **1.0** Commit `docs/CHAT_SPEC.md` and this file

## 1.1 The fixes

**Hermes agent** (`hm/chat_agents.py`)

- [ ] **F1** Stop takes 30 s once the event stream is lost: `_poll_run` passes `stop_check=ctx.stopped`
  to `_request_with_retry`, which then returns without asking the gateway. Poll with `_request_json`.
  *Check: the gateway answers `cancelled` right after `/stop`: the turn is `stopped` in under 2 s.*
- [ ] **F2** If the gateway dies mid-run, or keeps answering 429, 503 or `unknown`, the turn stays
  `running` and blocks the queue. New argument `lost_timeout=120.0`: with no usable answer for that
  long, return `interrupted` with the text so far and the error "Lost contact with Hermes. The run may
  still be going on the gateway." Any usable answer resets the clock; `waiting_for_approval` is one.
  *Check: gateway killed, `lost_timeout=1`: `interrupted`, and the next queued turn runs.*
- [ ] **F3** Ask, Edit and Full do nothing for Hermes. `Agent.modes = MODES`, `HermesAgent.modes = ()`.
  A new chat with an agent without modes stores `""` and rejects any other value with "Hermes has no
  modes." The window hides the Mode picker and pill. `chat send` stops defaulting to "edit".
- [ ] **F4** Qwen Code is offered, then every turn fails. `available()` returns `(False, "Qwen Code chat
  isn't built yet.")` until phase 2.1.

**Queue** (`hm/chat_worker.py`, `hm/chat_store.py`)

- [ ] **F5** Turning chat off doesn't stop the queue, and `Worker.stop()` lets go of `chat.lock` while a
  turn still runs. `stop()` means "take no new turn"; the thread releases the lock when it exits;
  `start()` on a draining worker cancels the stop. One `_sync_chat(s)` in `server.py` handles the
  page and the worker for `serve()`, `r_settings` and `_keep_runner_in_sync`.
  *Check: chat off: a queued turn stays `queued`. Stop during a run: a second `Worker.start()` returns
  False until the first thread ends.*
- [ ] **F6** After a restart a Hermes turn is `interrupted` but the run goes on at the gateway.
  `recover_interrupted` returns the turns; `Agent.recover(turn)` does nothing by default; Hermes sends
  `/stop` once (3 s, errors ignored). The worker thread does this before its first claim.
- [ ] **F7** "worker not started" is logged every 15 s. Log it once until the state changes.
- [ ] **F8** An idle poll of a 60-turn chat sends 276 KB. Turns get `rev`, set to MAX(rev)+1 in the same
  transaction as every insert or update. The thread route takes `since` and returns only newer turns,
  plus `rev`. `PRAGMA user_version` 0 with tables: add the column and index, set 1.
- [ ] **F9** More than 500 events load 500 per poll. The route returns `more`; the window keeps fetching.
- [ ] **F10** A running turn opens SQLite about 43 times a second. `TurnContext.stopped()` asks at most
  every 0.5 s and remembers True.

**Settings** (`hm/config.py` and its callers)

- [ ] **F11** Two saves at once lose one of the changes. A re-entrant `config.settings_lock()` (RLock plus
  `flock` on `<CONFIG_PATH>.lock`) is held around the whole read-change-write.
  *Check: 40 rounds of two threads, and of two processes, changing different keys: 0 lost.*
- [ ] **F12** A fresh clone starts with old settings from git history. Use them only when this machine is in
  that file's `machines`. *Check: a clone on an unknown host: `settings()` equals `DEFAULTS`.*
- [ ] **F13** Importing `hm.server` writes a config file into HOME, and so does the test suite. Nothing reads
  or writes settings at import. The tests isolate HOME before `hm` is imported.
  *Check: run the suite with an empty HOME and no XDG_*: no file in it.*

**Server and links** (`hm/server.py`, `hm/remote.py`)

- [ ] **F14** Bad input gives a 500 or a dropped connection: a JSON body that isn't an object,
  `/api/logs?lines=abc`, a bad Content-Length on `/api/link/*`. Answer 400 with a short message.
- [ ] **F15** `runner_bind = "lan"` is documented but looks up a host called "lan". Map it to `P.lan_ip()`,
  with "waiting for a network address" while there is none. The 15 s sync follows an address change.
- [ ] **F16** No Content-Security-Policy. HTML responses get `default-src 'self'; style-src 'self'
  'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`.
  Every response gets `X-Content-Type-Options: nosniff`.
  **On hold:** three forms use `onsubmit="return false"` (`panels/form.js`, `pages/devices.js`,
  `pages/clients.js`), which this policy blocks. Enter would then submit the form, and the link form
  would put the pairing key in the URL. Those handlers have to move to a listener first.

**Chat page** (`ui/js/pages/chat.js`)

- [ ] **F17** Text typed while a message is being sent is erased. Clear the box only if it still holds
  exactly what was sent.
- [ ] **F18** Picking another chat during a poll leaves the page empty for about 6 s. Tie the in-flight flag
  to `threadEpoch`, so a new chat loads at once.
- [ ] **F19** The message box has no accessible name. Add an `aria-label`.

**Build**

- [ ] **F20** `build-app.sh` hard-codes version 2.1. Read `VERSION` from `hm/__init__.py`.

## Frozen interfaces

Agreed before the slices start. Changing one means telling every slice that uses it.

```python
# hm/chat_agents.py
class Agent:
    modes = MODES                  # the modes this agent understands; HermesAgent: ()
    def recover(self, turn): ...   # Brumesse restarted while this turn ran; default: nothing
list_agents(s)          # each agent has "modes": [{"id", "label"}], only those allowed right now;
                        # hidden agents (echo) are listed only when echo_enabled()
validate_new_chat(...)  # an agent without modes: mode "" in and out, anything else is a ValueError

# hm/chat_worker.py
Worker.start() -> bool               # True: this worker runs the queue (a draining one keeps going).
                                     # False: chat.lock is held elsewhere
Worker.stop(timeout=5.0) -> bool     # take no new turn; wait up to timeout; True if the thread ended
start_worker(), stop_worker(timeout=5.0), wake_worker()   # one Worker object per process, kept

# hm/chat_store.py
recover_interrupted(db_path=None) -> [turn]
list_turns(chat_id, since=None, db_path=None)              # since: only turns with rev > since

# hm/config.py
settings_lock()                      # context manager, re-entrant, across threads and processes
```

`GET /api/chat/thread?id=&after=&since=` returns `{chat, turns, events, last, rev, more}`. Events are
read before turns, so an event never arrives before its turn. `rev` is the highest `rev` among the
turns in this reply, or `since` when there are none: reading it separately could skip an update.

## 1.2 Ownership (no file has two owners)

| Slice | Files | Fixes |
|---|---|---|
| S1 config | `hm/config.py`, `hm/cli.py`, `hm/llama.py`, `hm/ollama.py`, `hm/settings_form.py`, `tests/test_config.py` | F11 F12, F3 (cli) |
| S2 hermes | `hm/chat_agents.py`, `tests/test_chat_hermes.py` | F1 F2 F3 F4 F6 (recover) |
| S3 queue | `hm/chat_store.py`, `hm/chat_worker.py`, `tests/test_chat_store.py`, `tests/test_chat_worker.py` | F5 F6 F7 F8 F10 |
| S4 links | `hm/remote.py`, `tests/test_runner_bind.py`, `README.md` | F15 |
| S5 window | `ui/js/pages/chat.js`, `ui/js/pages/devices.js`, `tests/test_chat_page.py`, `tests/js/` | F3 F8 F9 F17 F18 F19, F15 hint |
| S6 build | `build-app.sh`, `.github/workflows/ci.yml` | F20, 1.3 |
| Lead | `hm/server.py`, `hm/__init__.py`, `tests/fakes.py`, `tests/__init__.py`, `tests/test_chat_http.py`, `tests/test_runner_http.py`, `docs/` | F3 F5 F8 F9 F11 F13 F14 F16 |

Order: S1, S2, S3, S4 and S6 side by side, then `server.py`, then S5.

## 1.3 to 1.6

- [ ] **1.3** CI on every push and pull request, `contents: read`, no secrets. Linux with Python 3.9 and
  3.14: unit tests and the node check. macOS with `/usr/bin/python3`: unit tests and the Swift type
  check. Green on `land/chat` before merging.
- [ ] **1.4** Try it for real: temporary folders, `BRUMESSE_TEST_ECHO=1`, `chat on`, `serve --port 18799`.
  Every page opens without a console error; send, stop, queue two, reload mid-turn, type while
  sending, switch chats during a turn, `<img src=x onerror=alert(1)>` shows as text. Then link two
  instances on loopback ports and repeat send and stop through the link.
- [ ] **1.5** `VERSION` "2.5.1". README: a short "Chat (preview)" section. Correct the "syntax checked" and
  "lan" statements. Move `REVIEW.md`, `FINAL_REPORT.md` and `LINUX_PORT.md` to `docs/history/`. Merge,
  check, push, wait for CI. Delete the 12 merged branches with `git branch -d` (`ai/phase1-tests-hygiene`,
  `ai/phase2-hmac-metrics`, `ai/phase3-module-loader`, `ai/phase4-new-modules`, `phase-a-safety-net`,
  `phase-b-platform`, `phase-c-linux`, `phase-d-fix`, `phase-d-pairing`, `phase-e-manifest`,
  `qwen/audit-phase1`, `review/land-overnight`), then `land/chat`. Tag `v2.5.1`; keep `pre-review`. Set the
  repo description and topics, and "delete branch on merge".
- [ ] **1.6** Update the live checkout, once Brumesse is closed: compare its `docs/CHAT_SPEC.md` with the
  committed one, move the untracked copy to the backup folder, `git switch main`,
  `git pull --ff-only`, `git branch -d feature/chat`. Then one line to rebuild the app, and one
  menu-bar action to try (F16).

## Gate 1

1. The only branches are `main` and `origin/main`. No open PRs. `git status` is clean in both folders.
2. CI is green on `main` on Linux and macOS.
3. Every box F1 to F20 is ticked, with its failing-then-passing test named (F19, F20: the line).
4. The suite run with an empty HOME leaves no file in it.
5. A fresh clone in a temporary folder starts, and its settings equal `DEFAULTS`.
6. `chat_enabled` is still False by default, and a machine without it shows no Chat page.

Then ask, in one message: the licence (MIT or Apache-2.0), the home server's state and address,
whether an unanswered approval is denied after 60 minutes, and the phase order. **Stop.**

# Part 2: make it better (only after a clear go)

One phase at a time, each on its own branch: `git switch -c work/<name> --no-track origin/main`. Write
the contract here, build in slices, run every check, merge, delete the branch, tick the box, report
and stop.

- [ ] **2.1 Qwen Code and Git** (`work/qwen`, version 2.6). CHAT_SPEC Phase 4 with these corrections: prompt
  on stdin; always `--chat-recording`; skip `thinking` blocks; tool results come in `user` events; a
  failed `result` has `error.message`; in auto-edit the shell tool doesn't exist, so show the failed
  call and wait for nothing; save `session_id` from the first event at once. Also: check Full mode and
  the repo again when the turn runs; keep `API_SERVER_KEY`, `GH_TOKEN` and `GITHUB_TOKEN` out of the
  agent's and the check's environment; never change the user's own checkout; no route returns a path;
  remove worktrees of discarded chats; `chat worktrees` lists the rest with sizes. Must pass: one commit
  per turn on `brumesse/<chat id>`; no changes, no commit; a failed check leaves the turn `done`; stop
  ends the whole process group within 10 s and commits the work so far; the original HEAD, index and
  files stay identical; names starting with `-` never become options; discard or PR during a turn is a
  409; nothing merges. One real run on a throwaway repo, only when approved.
- [ ] **2.2 The home server** (`work/server`). `docs/SERVER_SETUP.md` and `docs/chat/hermes-skill/SKILL.md`, with
  `runner_bind` "lan". `install-linux.sh` doesn't assume Tailscale. Confirm that Hermes refuses a context
  under 64,000 tokens, then warn in Settings, Clients and `status`; don't raise the default. If the
  server is online: capture real fixtures, fix the parsers, go through the CHAT_SPEC checklist. A safe
  update path for the Pro.
- [ ] **2.3 A window that feels finished** (`work/window`). Pure logic in `ui/js/lib/`, tested with `node --test`.
  A Playwright smoke test installed by CI only. Notifications and a menu-bar badge on macOS. Code
  blocks in my own messages, a copy button, rename and search. `chat export --since DATE` as JSON
  lines, local only.
- [ ] **2.4 Safe links** (`work/links`, version 2.7). `docs/adr/0001-links.md` first, for review. One key per linked
  device with `may` = view, engine, chat; the device id is signed; the old shared key gets view and
  engine only; encryption with a self-signed certificate whose fingerprint travels in the pairing code
  and is checked before anything is sent, with no fallback to plain HTTP. Must pass: revoked key 401;
  view-only starting a model 403; no chat right on any chat route 403; swapped id 401; replay 401;
  wrong fingerprint, no request sent.
- [ ] **2.5 Ready for other people** (`work/open`). LICENSE, CONTRIBUTING, issue template, a short README with one
  screenshot (fake machine names), long parts moved to `docs/`. A stranger test on Linux and macOS with
  nothing installed. Release v2.7.

# Progress log

- 2026-12-22, step 1.0: the starting state checks out. On macOS with only HOME isolated, `main` passes 94 of
  94 and `feature/chat` 122 of 122. With `XDG_*` set, as the check command does, both failed
  `test_paths_follow_xdg`, because the test read the caller's XDG folders. The Linux numbers wait for CI.
- 2026-12-22, step 1.0: the push waits. The SSH key has a passphrase and isn't loaded in the agent.
- 2026-12-22, F13 (tests): `tests/__init__.py` gives the suite its own HOME before `hm` is imported. 122 of
  122 with the check command, and no file left in HOME. The import in `server.py` is still to do.
- 2026-12-22, F16: on hold, see the box above.
