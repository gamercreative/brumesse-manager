# Plan: land the chat work, then make it better

Written on 2026-12-22 against `main` at `88b9244` and `feature/chat` at `1fb5f48`. This file is
enough to continue the job from a new session: read it, then `docs/ARCHITECTURE.md`,
`docs/CHAT_SPEC.md` and `docs/chat/PHASE_0.md` to `PHASE_3.md`. Tick a box only when its check
passes. Add a line to the progress log for every slice.

## Mission and finish line

Brumesse is the caretaker of the agents, like a mother with her children. They do the work; she gives them a
model, knows how each one is, helps the one that falls, and calls you when she can't.

- **Finish line:** seven days in a row in which Hermes and Qwen Code work on two linked Macs and the owner steps
  in only when Brumesse asks.
- **Test for a new idea:** which agent is better cared for with this? If none, does it help to see how they are, or
  to hear when one needs you? Two times no: not in the plan.
- **Frozen until the finish line (bug fixes only):** diff, checks and pull requests in the chat, benchmark, fans,
  setup for other apps.
- **Testing stops:** one joint test, then only blockers are fixed. A blocker: an agent can't work, work is lost,
  Brumesse stays quiet when she should call, or keeps calling for nothing. The rest waits until after.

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
- The avatar is a later add-on that reads what the Manager knows. It needs no change to the core.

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

Use exactly that node command: plain `node --check file.js` can pass on a broken ES module, depending
on the Node version. CI first proves that its check rejects one.

# Part 1: land and clean

- [x] **1.0** Verify the starting state (GitHub, branches, tests)
- [x] **1.0** Push `land/chat` as a backup
- [x] **1.0** Commit `docs/CHAT_SPEC.md` and this file

## 1.1 The fixes

**Hermes agent** (`hm/chat_agents.py`)

- [x] **F1** Stop takes 30 s once the event stream is lost: `_poll_run` passes `stop_check=ctx.stopped`
  to `_request_with_retry`, which then returns without asking the gateway. Poll with `_request_json`.
  *Check: the gateway answers `cancelled` right after `/stop`: the turn is `stopped` in under 2 s.*
  Tests: `test_chat_hermes`: `test_stop_after_a_lost_stream_is_quick`.
- [x] **F2** If the gateway dies mid-run, or keeps answering 429, 503 or `unknown`, the turn stays
  `running` and blocks the queue. New argument `lost_timeout=120.0`: with no usable answer for that
  long, return `interrupted` with the text so far and the error "Lost contact with Hermes. The run may
  still be going on the gateway." Any usable answer resets the clock; `waiting_for_approval` is one.
  *Check: gateway killed, `lost_timeout=1`: `interrupted`, and the next queued turn runs.*
  Tests: `test_chat_hermes`: `test_a_dead_gateway_ends_the_turn_and_frees_the_queue`,
  `test_unknown_status_counts_as_lost`, `test_busy_answers_count_as_lost`; `test_chat_page`:
  `test_interrupted_says_why`.
- [x] **F3** Ask, Edit and Full do nothing for Hermes. `Agent.modes = MODES`, `HermesAgent.modes = ()`.
  A new chat with an agent without modes stores `""` and rejects any other value with "Hermes has no
  modes." The window hides the Mode picker and pill. `chat send` stops defaulting to "edit".
  Tests: `test_chat_http`: `test_hermes_has_no_modes`; `test_chat_hermes`: `test_hermes_rejects_*`,
  `test_list_agents_*`; `test_chat_page`: `test_no_mode_picker_without_modes`, `test_mode_pill`.
- [x] **F4** Qwen Code is offered, then every turn fails. `available()` returns `(False, "Qwen Code chat
  isn't built yet.")` until phase 2.1.
  Tests: `test_chat_hermes`: `test_qwen_unavailable_until_built`.

**Queue** (`hm/chat_worker.py`, `hm/chat_store.py`)

- [x] **F5** Turning chat off doesn't stop the queue, and `Worker.stop()` lets go of `chat.lock` while a
  turn still runs. `stop()` means "take no new turn"; the thread releases the lock when it exits;
  `start()` on a draining worker cancels the stop. One `_sync_chat(s)` in `server.py` handles the
  page and the worker for `serve()`, `r_settings` and `_keep_runner_in_sync`.
  *Check: chat off: a queued turn stays `queued`. Stop during a run: a second `Worker.start()` returns
  False until the first thread ends.*
  Tests: `test_chat_worker`: `test_stop_during_a_run_keeps_the_lock_and_takes_no_new_turn`,
  `test_start_cancels_a_stop_that_is_still_draining`; `test_chat_http`:
  `test_turning_chat_off_stops_the_queue`.
- [x] **F6** After a restart a Hermes turn is `interrupted` but the run goes on at the gateway.
  `recover_interrupted` returns the turns; `Agent.recover(turn)` does nothing by default; Hermes sends
  `/stop` once (3 s, errors ignored). The worker thread does this before its first claim.
  Tests: `test_chat_worker`: `test_recover_runs_before_the_first_claim`; `test_chat_hermes`:
  `HermesRecoverTest`.
- [x] **F7** "worker not started" is logged every 15 s. Log it once until the state changes.
  Tests: `test_chat_worker`: `test_a_held_lock_is_logged_once`.
- [x] **F8** An idle poll of a 60-turn chat sends 276 KB. Turns get `rev`, set to MAX(rev)+1 in the same
  transaction as every insert or update. The thread route takes `since` and returns only newer turns,
  plus `rev`. `PRAGMA user_version` 0 with tables: add the column and index, set 1.
  Tests: `test_chat_store`: `test_every_change_to_a_turn_raises_rev`,
  `test_old_database_is_upgraded`; `test_chat_http`: `test_thread_since_sends_only_what_changed`;
  `test_chat_page`: `test_only_changes_are_fetched`.
- [x] **F9** More than 500 events load 500 per poll. The route returns `more`; the window keeps fetching.
  Tests: `test_chat_http`: `test_thread_says_when_there_are_more_events`; `test_chat_page`:
  `test_long_threads_load_at_once`.
- [x] **F10** A running turn opens SQLite about 43 times a second. `TurnContext.stopped()` asks at most
  every 0.5 s and remembers True.
  Tests: `test_chat_worker`: `test_stopped_asks_the_database_at_most_every_half_second`.

**Settings** (`hm/config.py` and its callers)

- [x] **F11** Two saves at once lose one of the changes. A re-entrant `config.settings_lock()` (RLock plus
  `flock` on `<CONFIG_PATH>.lock`) is held around the whole read-change-write.
  *Check: 40 rounds of two threads, and of two processes, changing different keys: 0 lost.*
  Tests: `test_config`: `test_two_threads_never_lose_a_change`,
  `test_two_processes_never_lose_a_change`, `test_every_caller_holds_the_lock_from_read_to_write`;
  `test_chat_http`: `test_saving_settings_keeps_a_save_that_lands_in_between`.
- [x] **F12** A fresh clone starts with old settings from git history. Use them only when this machine is in
  that file's `machines`. *Check: a clone on an unknown host: `settings()` equals `DEFAULTS`.*
  Tests: `test_config`: `test_git_history_of_other_machines_is_ignored`.
- [x] **F13** Importing `hm.server` writes a config file into HOME, and so does the test suite. Nothing reads
  or writes settings at import. The tests isolate HOME before `hm` is imported.
  *Check: run the suite with an empty HOME and no XDG_*: no file in it.*
  Tests: `test_chat_http`: `test_importing_the_server_uses_no_settings`.

**Server and links** (`hm/server.py`, `hm/remote.py`)

- [x] **F14** Bad input gives a 500 or a dropped connection: a JSON body that isn't an object,
  `/api/logs?lines=abc`, a bad Content-Length on `/api/link/*`. Answer 400 with a short message.
  Tests: `test_chat_http`: `test_bad_input_gets_a_400`,
  `test_bad_content_length_through_a_link_gets_a_400`.
- [x] **F15** `runner_bind = "lan"` is documented but looks up a host called "lan". Map it to `P.lan_ip()`,
  with "waiting for a network address" while there is none. The 15 s sync follows an address change.
  Tests: `test_runner_bind`: `test_lan_*`, `test_changing_bind_to_lan_closes_other_listeners`.
- [x] **F16** No Content-Security-Policy. HTML responses get `default-src 'self'; style-src 'self'
  'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`.
  Every response gets `X-Content-Type-Options: nosniff`.
  There were inline handlers after all: `onsubmit="return false"` on three forms. The policy blocks
  them, and Enter in the link form then put the pairing key into the address. One `submit` listener in
  `main.js` replaces them.
  Tests: `test_chat_http`: `test_every_response_has_its_headers`, `test_the_window_has_no_inline_handlers`;
  `test_window_shell`: `test_enter_in_a_form_submits_nothing`.

**Chat page** (`ui/js/pages/chat.js`)

- [x] **F17** Text typed while a message is being sent is erased. Clear the box only if it still holds
  exactly what was sent.
  Tests: `test_chat_page`: `test_typing_while_sending`.
- [x] **F18** Picking another chat during a poll leaves the page empty for about 6 s. Tie the in-flight flag
  to `threadEpoch`, so a new chat loads at once.
  Tests: `test_chat_page`: `test_switching_during_a_poll`,
  `test_a_refresh_during_a_poll_is_not_lost`.
- [x] **F19** The message box has no accessible name. Add an `aria-label`.
  Line: `<textarea id="chatInput" aria-label="Message" ...>` in `ui/js/pages/chat.js`.

**Build**

- [x] **F20** `build-app.sh` hard-codes version 2.1. Read `VERSION` from `hm/__init__.py`.
  Line: `VERSION="$(sed -n ... "$DIR/hm/__init__.py")"` in `build-app.sh`.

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

- [x] **1.3** CI on every push and pull request, `contents: read`, no secrets. Linux with Python 3.9 and
  3.14: unit tests and the node check. macOS with `/usr/bin/python3`: unit tests and the Swift type
  check. Green on `land/chat` before merging.
  Python 3.9 is tested on Ubuntu 24.04: `ubuntu-latest` is 26.04, which has no ready-made Python 3.9.
- [x] **1.4** Try it for real: temporary folders, `BRUMESSE_TEST_ECHO=1`, `chat on`, `serve --port 18799`.
  Every page opens without a console error; send, stop, queue two, reload mid-turn, type while
  sending, switch chats during a turn, `<img src=x onerror=alert(1)>` shows as text. Then link two
  instances on loopback ports and repeat send and stop through the link.
- [x] **1.5** `VERSION` "2.5.1". README: a short "Chat (preview)" section. Correct the "syntax checked" and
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
- [x] **2.3 A window that feels finished** (`work/window`; built on `claude/project-thread-dm1liz`). Pure logic in `ui/js/lib/`, tested with `node --test`.
  A Playwright smoke test installed by CI only. Notifications and a menu-bar badge on macOS. Code
  blocks in my own messages, a copy button, rename and search. Two queued messages in one chat both
  say "1st in line": show the place of the message, not of the chat. On Devices the "New key"
  button runs out of its panel in a 1200 px window. After a switch, the llama.cpp page shows the last
  machine's server until the answer arrives. `chat export --since DATE` as JSON
  lines, local only.
  Contract: `POST /api/chat/rename {id, title}` -> `{title}` (1 to 100 characters, doesn't move the chat);
  `GET /api/chat/search?q=` -> `{found: [{id, snippet}]}` (open chats, 1 to 200 characters); both behind
  `_chat_guard`. The status payload gets `chat_turns`. `tellApp({badge, notes})` in `core.js` reaches the Mac app.
  A page drops an answer that was asked for before a switch, and takes no clicks while the switch is out.
  Still to try on a Mac: notifications, the menu-bar count and copying inside the app window.
- [x] **2.4 Safe links** (`work/links`, version 2.7). `docs/adr/0001-links.md` first, for review. One key per linked
  device with `may` = view, engine, chat; the device id is signed; the old shared key gets view and
  engine only; encryption with a self-signed certificate whose fingerprint travels in the pairing code
  and is checked before anything is sent, with no fallback to plain HTTP. Must pass: revoked key 401;
  view-only starting a model 403; no chat right on any chat route 403; swapped id 401; replay 401;
  wrong fingerprint, no request sent.
- [ ] **2.6 Health** (built before 2.5, on akram's order of 2026-12-22). Hang detection; the same care for
  Ollama and the Hermes gateway; a week of temperature, memory and swap with graphs; alerts; rules from
  a fixed list. Contract: "Health" in `docs/ARCHITECTURE.md`. Must pass: a paused server is replaced; a
  loading one, a stopped one and one started elsewhere are left alone; restarts that don't last end in
  one alert; a rule stops the models once per episode. On a real Mac: pause llama.cpp with
  `kill -STOP <pid>`, one notification arrives, the graph fills. Tests: `test_watchdog`, `test_health`,
  `test_chart_panel`.
- [ ] **2.5 Ready for other people** (`work/open`). LICENSE, CONTRIBUTING, issue template, a short README with one
  screenshot (fake machine names), long parts moved to `docs/`. A stranger test on Linux and macOS with
  nothing installed. Release v2.7.
  Done on 2026-12-23: Apache-2.0, CONTRIBUTING, issue forms, the short README and its screenshot (made-up readings).
  The long parts are in `docs/GUIDE.md`, `LINKING.md`, `CHAT.md` and `LINUX.md`. Left: the stranger test, then the release.

# Progress log

- 2026-12-22, step 1.0: the starting state checks out. On macOS with only HOME isolated, `main` passes 94 of
  94 and `feature/chat` 122 of 122. With `XDG_*` set, as the check command does, both failed
  `test_paths_follow_xdg`, because the test read the caller's XDG folders. The Linux numbers wait for CI.
- 2026-12-22, step 1.0: the push of `land/chat` waits for access to GitHub from this session.
- 2026-12-22, F13 (tests): `tests/__init__.py` gives the suite its own HOME before `hm` is imported. 122 of
  122 with the check command, and no file left in HOME. The import in `server.py` is still to do.
- 2026-12-22, F16: on hold, see the box above.
- 2026-12-22, S1 to S6 and `server.py`: F1 to F15 and F17 to F20 are in, one commit per topic, and every commit
  passes the suite by itself. 190 tests on macOS with Python 3.9 and 3.13. Found on the way and fixed: opening
  `chat.db` beside SQLite dropped its locks, and "Try again" sent a failed message to whichever chat was open.
- 2026-12-22, step 1.4: done with the echo agent on ports 18799 and 18800. An idle poll of a 60-turn chat went from
  286 KB to 364 bytes. Another chat opens in 11 ms while a slow poll is out. Open the pages again once F16 is in.
- 2026-12-22, found in the browser while trying F16, and older than the chat: pages added their listeners to one shared
  element, so on a page opened twice one click counted twice. "New key", "Remove" and the benchmark deletes ran without
  their second click. Fixed in `showPage`. Test: `test_window_shell`: `test_one_click_counts_once`.
- 2026-12-22, also found there and also older: opening Benchmark a second time threw an error in the console when its
  answer took longer than one frame, because the page kept the results of the last visit. Test: `test_window_shell`:
  `test_benchmark_waits_for_its_data`.
- 2026-12-22, F16 waits for a decision: the window does have inline handlers, `onsubmit="return false"` on three forms.
  The policy blocks them, and Enter in the link form then puts the pairing key into the address. Proposed: one `submit`
  listener in `main.js` instead. Tried in a copy: all 11 pages open and the policy blocks nothing.
- 2026-12-22, F16 is in, with the `submit` listener as proposed and approved. 195 tests. `land/chat` is pushed over
  HTTPS with the `gh` login, because the SSH key is locked.
- 2026-12-22, step 1.3: the first run was red. `ubuntu-latest` is Ubuntu 26.04 now, and `setup-python` has no Python 3.9
  for it, so that job runs on 24.04. All 195 tests pass on Linux with 3.9 and 3.14 and on macOS with `/usr/bin/python3`.
- 2026-12-22, step 1.5: `land/chat` is merged as 329c5bf and CI is green there. The 12 old branches and `land/chat` are
  deleted, `v2.5.1` is tagged and pushed, and the repo description, topics and "delete branch on merge" are set.
  A fresh clone starts, equals `DEFAULTS` and shows no Chat page. Next: 1.6, with Brumesse closed.
- 2026-12-22, phase 2.3: built in the cloud, so the Swift part is only type-checked by CI. Found on the way and fixed: a late
  answer of the last machine could also land on Models, Benchmark, Fans, Logs and every panel, not only llama.cpp; a second
  click on a copy button left it saying "Copied" for good; it also said so when nothing was copied.
- 2026-12-22, phase 2.4: built from `docs/adr/0001-links.md`, tests in `tests/test_links.py`. A link from before 2.7 has no
  fingerprint, so the other machine proves its certificate with the shared key they already have; only a random number is
  sent before that. Tried with two copies on loopback, each on 2.5.1 and on 2.7. Changed tests, because the behaviour
  changed: `test_runner_http` and `test_chat_http` (TLS, `hmac-v2`, a device with the chat right), `test_runner_bind` (no
  shared key is made), `test_registry` (new route names) and `test_one_click_counts_once` (Revoke instead of "New key").
- 2026-12-22, step 2.6: built and tested on Linux without a real model, Ollama, Hermes or Mac sensors. Found on the
  way and fixed: one failed restart ended the watchdog without a word, and a force-killed llama-server could still
  hold its port when the new one started.
- 2026-12-23: akram chose Apache-2.0, and that an unanswered approval is denied after 60 minutes. The rule is built:
  `expired_approvals` in `chat_store`, `deny_unanswered` in `chat_worker`, tests in `test_chat_worker` and `test_chat_hermes`.
- 2026-12-22, step 2.1: built, on a stand-in for `qwen` that replays the captured output and on throwaway repos. Every
  "must pass" has a test in `test_chat_git` or `test_chat_qwen`. Not in the contract, added on the way: a turn is refused
  outside Full mode when the chat changed Qwen Code's own settings, because those can start programs; what a check leaves
  behind is cleaned up, so it isn't in the next commit; the Mac app opens https links in the browser, which the pull request
  link needs; `chat full on|off`. The box stays open until one real run with a real model on a throwaway repo.
- 2026-12-23, agent care: `hm/agents.py` adds the Agents panel and the alerts for an agent without a model, a job that
  may be stuck, and a linked machine. It is what the seven days can't succeed without. Tests in `test_agents`. Left:
  the same on the real Macs.
- 2026-12-23, logbook (2.9): akram chose to build it before the joint test, with the model too. `hm/logbook.py` sorts the logs,
  `hm/reports.py` asks the model, tests in `test_logbook` (with real llama.cpp lines) and `test_reports` (with a stand-in
  model). Left: a real model on the real Macs, and the trial during the seven days.
- 2026-12-24, back after a crash (2.10): `hm/comeback.py`, `app/main.swift` and the limit in `install-linux.sh`. Tests in
  `test_comeback`; `tests/smoke/comeback.sh` crashes the real app and service in CI. Left: the same on the real Macs.
- 2026-12-28, the window in Brumesse's own style (2.11): akram chose it before the joint test, as the one exception to the
  freeze. `docs/DESIGN.md` describes it, `test_design` keeps it, and `tests/smoke/window.mjs` counts the lights on every
  page. New is a sign for an agent that waits for your answer (`waits` in `hm/agents.py`). Found on the way and fixed: in a
  chat with a repo, the bar with the changes could push the open question out of sight (`test_the_end_stays_in_sight`), and
  long bars in the benchmark were shorter than their numbers. The photo the old icon was made from is gone, because the
  icon is drawn now. Left: the same on the real Macs.
