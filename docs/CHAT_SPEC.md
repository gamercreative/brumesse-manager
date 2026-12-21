# Brumesse 2.6: Chat

Written against `main` at `88b9244` (Brumesse 2.5). Build it one phase at a time. Each phase ends
with passing tests, a report and a commit, and leaves the app working.

## Goal

A Chat page in the Brumesse window. Akram picks a machine, picks an agent (Hermes or Qwen Code),
types a request and watches it work. It should feel like running the agent on the MacBook Air while
the work happens on the home server.

    Air window -> Air manager -> signed link -> server's Brumesse -> queue -> agent -> M1 Pro model

Every message becomes a **turn**: a permanent record of what was asked, what the agent did, what
changed and how it ended. There is one queue, and one turn runs at a time, because every agent
shares one model.

## Rules for every phase

1. Python 3.9, standard library only. Plain JS, no build step, no new dependencies.
2. Respect the layers in `docs/ARCHITECTURE.md`. No OS checks outside `hm/platform/`.
3. Touch only the files the phase lists. If another file must change, stop and say why.
4. Never weaken a check, signature, scope or test to make something pass. Stop and report instead.
5. If reality contradicts this spec (a flag is missing, a field has another name), stop and report
   it. Do not guess.
6. Every string from an agent, a repo or a linked machine is untrusted. In the window it goes
   through `esc()` or `textContent`, never raw `innerHTML`.
7. Commands run as argument lists, never through a shell.
8. Never log, return or commit keys. Never read `.env` files except the two named Hermes values in
   Phase 3.
9. Work on branch `feature/chat`. One commit or more per phase. Do not push or merge.
10. End each phase by writing `docs/chat/PHASE_N.md`: files changed, commands run, the last 20 lines
    of test output, anything skipped or different from the spec, and surprises.

Check command for every phase: `python3 -m unittest discover -s tests`

## Settings

Add to `DEFAULTS` in `hm/config.py` (`save_settings` drops keys that aren't there):

| Key | Default | Meaning |
|---|---|---|
| `chat_enabled` | `False` | the Chat page exists and the queue runs on this machine |
| `chat_remote` | `False` | linked machines may use this machine's chat |
| `chat_allow_full` | `False` | the "Full" mode may be chosen |
| `chat_repos` | `{}` | `{name: {"path": str, "base": "main", "check": [str, ...]}}` |

A linked machine can never change these: `/api/settings` and forms are already local only. The two
switches are separate on purpose. The pairing key lets someone start and stop models today; with
`chat_remote` on, it also lets them run an agent that edits files and runs commands.

## Data

SQLite at `<STATE_DIR>/chat.db`, mode 0600, WAL mode, `busy_timeout` 5000. Open one connection per
thread or per call; never share one across threads. Times are Unix seconds (REAL).

**chats**: `id` (12 hex characters), `agent`, `repo` (null for Hermes), `mode`, `title`, `session_id`,
`branch`, `worktree`, `base_sha`, `pr_url`, `state` (`open` | `discarded`), `created`, `updated`

**turns**: `id` (12 hex characters), `chat_id`, `key` (unique), `prompt`, `status`, `run_id`, `answer`,
`error`, `commit_sha`, `check_status` (null | `passed` | `failed`), `approval` (JSON or null),
`stop` (0 or 1), `client`, `created`, `started`, `finished`

**events**: `seq` (integer primary key autoincrement), `chat_id`, `turn_id`, `kind`, `text`, `created`

Turn status: `queued` -> `running` -> `done` | `failed` | `stopped` | `interrupted`, and
`running` <-> `waiting_approval`.

Event kinds: `text` (what the agent says), `tool` (a tool started), `tool_result`, `status`, `check`,
`warning`. Cut any single event at 20,000 characters and say that it was cut.

## Routes

All in `hm/server.py`, all `remote_ok=True`, all answering within a few seconds (a link times out
after 20 s). Each one starts with the same guard: 403 if `chat_enabled` is off, or if `req.remote`
and `chat_remote` is off. Put the guard in one function.

| Route | Body or query | Returns |
|---|---|---|
| `GET /api/chat` | | `{agents, repos, modes, chats, queue}`; repos are names and base branch only, never paths |
| `GET /api/chat/thread` | `id`, `after` | `{chat, turns, events, last}`; events with `seq > after`, at most 500 |
| `POST /api/chat/new` | `{agent, repo, mode}` | `{id}` |
| `POST /api/chat/send` | `{id, text, key}` | `{turn}`; text is 1 to 20,000 characters |
| `POST /api/chat/stop` | `{turn}` | `{ok}` |
| `POST /api/chat/approve` | `{turn, request_id, choice}` | `{ok}`; choice is `once` or `deny` |
| `GET /api/chat/diff` | `id` | `{stat, diff, cut}`; diff cut at 400,000 characters |
| `POST /api/chat/pr` | `{id}` | `{started}` |
| `POST /api/chat/discard` | `{id}` | `{ok}` |

`key` is a random id made by the window for each message. Sending the same key again returns the
first turn and runs nothing, so a retry after a lost reply never runs the work twice.

---

## Phase 0: capture what the agents really send

No app code. Run on a machine where Hermes and Qwen Code already work.

1. Save `qwen --version` and `qwen --help` to `docs/chat/qwen-help.txt`. Confirm these exist:
   `--prompt`, `--output-format stream-json`, `--resume`, `--approval-mode` (`plan`, `auto-edit`,
   `yolo`), `--max-session-turns`. Confirm a prompt can be given on stdin.
2. In a throwaway Git repo, run Qwen once in `auto-edit` mode asking for a one-line file, then
   resume that session and ask for a second change. Save both outputs as
   `tests/fixtures/chat/qwen_new.jsonl` and `qwen_resume.jsonl`.
3. Run it once in `auto-edit` asking it to run a shell command. Save it as `qwen_denied.jsonl` and
   note what a refused tool looks like.
4. With `API_SERVER_ENABLED=true` and `API_SERVER_KEY` set for the Hermes gateway, save
   `GET /v1/capabilities`, one finished run from `GET /v1/runs/{id}`, its event stream, and one run
   waiting for approval (with `pending_controls`) under `tests/fixtures/chat/hermes_*`.

Replace user names, home paths and keys in every fixture. **Done when** the files exist and
`PHASE_0.md` lists every difference from this spec. Stop there for review.

## Phase 1: records, queue and routes

**Files:** new `hm/chat_store.py`, `hm/chat_worker.py`, `hm/chat_agents.py`, `tests/test_chat_store.py`,
`tests/test_chat_worker.py`, `tests/test_chat_http.py`; change `hm/config.py`, `hm/paths.py`
(`CHAT_DB`, `CHAT_WORKTREES`), `hm/server.py`, `hm/cli.py`, `tests/test_status.py`,
`tests/test_runner_http.py`.

**First, two existing tests assume a Mac** and fail on Linux. Fix the tests, not the app:
- `test_system_action_is_403_and_never_runs` uses the `gpu` action, which Linux doesn't register.
  Use a system action that exists on both.
- `test_local_payload` reads the real machine's memory. Fake it like the other values.

**Agent interface** (`chat_agents.py`):

```python
class Agent(object):
    name = ""          # "hermes", "qwen"
    label = ""
    needs_repo = False
    def available(self, s): ...          # (True, "") or (False, "why not")
    def run(self, ctx): ...              # blocks until the turn ends; returns Result
    def approve(self, turn, request_id, choice): ...   # only agents that can ask

# ctx: settings, chat, turn, emit(kind, text), set_session(id), set_run(id),
#      set_approval(dict or None), stopped() -> bool
# Result: ok, answer, error
```

Add an `echo` agent used only by tests. It is never listed by `/api/chat`.

**Worker:** one thread, started only by `serve()` when `chat_enabled` is on.
- Hold an exclusive `fcntl.flock` on `<STATE_DIR>/chat.lock`, so two Brumesse processes never run
  the queue together. If it's taken, say so in the log and don't start.
- At startup, mark turns left `running` or `waiting_approval` as `interrupted`.
- Take the oldest `queued` turn in one transaction. Poll every second, because the command line
  adds turns from another process.
- A crash in an agent marks that turn `failed` with the message. The worker keeps going.
- Stopping a queued turn marks it `stopped` at once. For a running turn, set `stop`; the agent
  checks `ctx.stopped()`.

**Commands:** `manager.py chat` (state), `chat on|off`, `chat remote on|off`,
`chat repo add NAME PATH [--base BRANCH] [--check "COMMAND"]`, `chat repo remove NAME`,
`chat list [--json]`, `chat send --agent A [--repo R] [--mode M] TEXT`, `chat show ID`.
`repo add` checks that the path is a Git repo and splits the check command with `shlex`. Adding
`--check` is what allows that command to run, so print it back.

**Tests:** order is first in, first out; the same key gives the same turn; restart recovery; stopping
queued and running turns; a crashing agent; both guards return 403; unknown agent, repo and mode
return 400; no response contains a repo path; the database file is 0600.

## Phase 2: the Chat page

**Files:** new `ui/js/pages/chat.js`; change `ui/js/main.js` (import, `CUSTOM`, `ORDER: chat 15`),
`ui/js/core.js` (a `chat` icon), `ui/style.css`, `hm/server.py`
(`registry.page("chat", "Chat", "chat", 15, custom=True)`, registered only when `chat_enabled`).

Layout: a list of chats on the left, the conversation on the right, the message box at the bottom.

- **New chat:** choose the agent, the repo (Qwen only) and the mode. Remember the last choice with
  `store`.
- **Chat list:** title (the first 60 characters of the first message), agent, repo and a status dot.
  Queued chats show their place in the queue, for example "2nd in line".
- **Conversation:** your message, then the agent's text. Tool events fold into one line, "Used 6
  tools", that opens to show them. Text inside triple backticks becomes a `<pre>`; everything else
  keeps its line breaks. No Markdown library.
- **Message box:** Enter sends, Shift+Enter adds a line. While a turn runs, the button is **Stop**.
  A message sent meanwhile is queued.
- **Approval:** show what the agent wants to do, with **Allow once** and **Deny**.
- **Updates:** poll `/api/chat/thread?after=<last>` every 1.5 s while the open chat has an active
  turn, and every 5 s otherwise. Append new events; never redraw the message box, so typing, the
  cursor and the scroll position survive. Follow the bottom only if the user is already there.
- **Failed send:** keep the text in the box and offer **Try again** with the same `key`.
- **Switching machines** or pages drops late replies from the old one (see `pollStatus`).
- Reuse the existing classes and colour variables. It must work in light and dark, and at the
  narrow sidebar width.

**Check by hand** with the `echo` agent enabled through a test-only environment variable: send, stop,
queue two, reload the page in the middle of a turn, switch machines in the middle of a turn, and send
`<img src=x onerror=alert(1)>` (it must show as text).

## Phase 3: Hermes

**Files:** `hm/chat_agents.py`, `hm/chat_worker.py` if needed, new `tests/test_chat_hermes.py`.

Uses the Hermes API server on `http://127.0.0.1:8642`.

- Read the key and port from the environment, then `<HERMES_HOME>/.env`. Read only `API_SERVER_KEY`
  and `API_SERVER_PORT`. If there's no key or no answer, `available()` says exactly what to set.
- Start: `POST /v1/runs` with `{"input": prompt, "session_id": "brumesse-" + chat_id}`, the header
  `Authorization: Bearer <key>`, and `Idempotency-Key: <turn id>`. Keep `run_id`.
- Follow `GET /v1/runs/{run_id}/events`. Read lines that start with `data: `, skip lines that start
  with `:`. The JSON's `event` field names the event: `message.delta` (join deltas and save at most
  once a second), `message.interim` (skip if `already_streamed`), `tool.started`, `tool.completed`,
  `approval.request`, `run.completed`, `run.failed`, `run.cancelled`, `run.interrupted`.
- If the stream drops, poll `GET /v1/runs/{run_id}` every 2 s until `completed`, `failed`,
  `cancelled` or `interrupted`. The final answer is `output`.
- On `approval.request`, read the run's `pending_controls`, save it on the turn and set
  `waiting_approval`. Answer with `POST /v1/runs/{run_id}/approval` and
  `{"request_id", "execution_generation", "choice"}`. Take `execution_generation` from the saved
  record, not from the window. A 409 means it's out of date: read the run again.
- Stop: `POST /v1/runs/{run_id}/stop`, then wait up to 30 s for a final status.
- HTTP 429 or 503: wait and retry for up to 2 minutes, then fail with a clear message.

**Tests** run against a small local HTTP server that replays the Phase 0 fixtures: a normal run, a
dropped stream, approve, deny, an out-of-date approval, stop, no key, and gateway down.

## Phase 4: Qwen Code and Git

**Files:** new `hm/chat_git.py`, `tests/test_chat_git.py`, `tests/test_chat_qwen.py`; change
`hm/chat_agents.py`, `hm/chat_worker.py`, `hm/server.py`, `ui/js/pages/chat.js`, `ui/style.css`.

**Each Qwen chat gets its own worktree**, a separate copy of the repo on its own branch, so agents
never touch Akram's working copy.

- First turn: fetch the base branch, then `git worktree add -b brumesse/<chat id>
  <CHAT_WORKTREES>/<chat id> origin/<base>`. If the fetch fails, use the local base branch and add a
  `warning` event. Save `base_sha`.
- Every Git call: `GIT_TERMINAL_PROMPT=0`, `GIT_SSH_COMMAND="ssh -o BatchMode=yes"`,
  `-c core.hooksPath=/dev/null`, and a timeout.

**Modes:**

| Mode | `--approval-mode` | For |
|---|---|---|
| Ask | `plan` | questions about the code, no changes |
| Edit (default) | `auto-edit` | edits files; shell commands are refused |
| Full | `yolo` | also runs any command; only if `chat_allow_full` is on |

**Run** inside the worktree: `qwen --output-format stream-json --approval-mode <mode>
--max-session-turns 60`, plus `--resume <session id>` after the first turn, with the prompt on stdin.
Use its own process group. Stop: SIGTERM to the group, then SIGKILL after 10 s. Read `session_id`
from the first event, text and tools from `assistant` events, and the end from `result`
(`is_error`, `result`). Ignore event types you don't know. Phase 0's fixtures decide the details.

**After each turn** that isn't Ask mode, including failed and stopped ones:
1. `git add -A` and commit whatever changed. Subject: the first 60 characters of the prompt. Body:
   `Brumesse-Chat: <id>`. No changes means no commit.
2. If files changed and the repo has a `check`, run it in the worktree (10-minute limit), save the
   last 200 lines as a `check` event, and set `check_status`. A failed check doesn't fail the turn.
   The check runs code the agent just wrote, so it has the same access as the user Brumesse runs as.

**Diff, PR, discard:**
- Diff: `git diff <base_sha>..<branch>`, with the file summary first.
- PR: push the branch, then `gh pr create --base <base> --head <branch>` with the chat title, the
  prompts and the check result in the body. Run it in a background thread and save `pr_url`. If
  there's already a PR, just push. Refuse while a turn is active.
- Discard: two-step confirm, refuse while a turn is active, then remove the worktree and the local
  branch. Keep the chat record. Never delete a remote branch.
- **Brumesse never merges.** There is no merge button, route or command. Merging happens on GitHub.

In the window, a Qwen chat shows changed files, the check result, **View diff**, **Open PR** and
**Discard**.

**Tests** use temporary Git repos and a fake `qwen` script that replays fixtures: a new and a resumed
turn, no changes, a failed check, stop kills child processes, the original working copy is
untouched, the fetch fallback, PR arguments, and Full refused when it's off.

## Phase 5: the home server

**Files:** `README.md`, `docs/ARCHITECTURE.md`, `hm/__init__.py` (2.6), new
`docs/chat/hermes-skill/SKILL.md`, `docs/chat/SERVER_SETUP.md`.

1. **Hermes skill**, so Telegram feeds the same queue. Hermes starts work with
   `manager.py chat send --agent qwen --repo NAME "..."` and answers "what's running?" from
   `manager.py chat list --json`. It must repeat the repo and the request back before sending. It
   must never turn on `chat_allow_full`, add repos, push to a base branch or merge.
2. **SERVER_SETUP.md:**
   - Set `runner_bind` to the server's own LAN address. On Linux the default is Tailscale, which this
     home lab doesn't use, so without this the runner never starts listening.
   - `runner on`, `pair`, `chat on`, `chat remote on`, `chat repo add ...`.
   - `gh auth login`, and a GitHub key that only reaches the repos it needs.
   - Run Brumesse as a normal user without passwordless `sudo`.
   - Point Hermes and Qwen Code at the Pro's llama.cpp address.
3. Say plainly in the README: linked traffic is signed but not encrypted, so prompts, answers and
   diffs can be read by someone on the same Wi-Fi. Use it on a network you control.

**Final check on the real server:**
- [ ] From the Air, ask Hermes a question and get an answer.
- [ ] Give Qwen a small change, see the check pass, read the diff, open a PR.
- [ ] Queue two jobs; the second waits for the first.
- [ ] Close the Air's lid during a job; it finishes, and the chat shows everything afterwards.
- [ ] Restart Brumesse during a job; the turn says interrupted, and the next message works.
- [ ] Turn `chat remote off`; the Air gets a clear refusal.
- [ ] Start a job from Telegram; it appears in the window.

## Not in 2.6

Encrypted links, separate keys per device, image upload, two model jobs at once, merging, and chats
that move between machines. Runs started directly in Telegram or a terminal don't go through this
queue; they only appear here when they use `chat send`.
