# Decisions

Choices that had a real alternative, oldest first. Three lines each: what, why, what else.

## The queue thread lets go of chat.lock itself (F5, 2026-12-22)

- What: one Worker object per process. Its thread decides to end and closes the lock file in one step, under a mutex.
- Why: `stop()` used to close the lock while a turn was still running, so a second worker could start beside it.
- What else: a new Worker for every start. Then turning chat off and on again during a turn finds the lock taken.

## `rev` counts over all turns, not per chat (F8, 2026-12-22)

- What: every insert or update of a turn gets `MAX(rev) + 1` of the whole table, in the same transaction.
- Why: one indexed query, no extra table, and "changed after N" means the same in every chat.
- What else: a timestamp. Two changes can share one, and clocks go backwards.

## Only SQLite opens chat.db (2026-12-22)

- What: the file is created with mode 600 once. After that nothing but SQLite opens it.
- Why: closing any handle on a file drops all POSIX locks the process holds on it, SQLite's included.
- What else: checking the mode through a handle on every call, as before. That dropped the locks.

## "Nothing in git" is remembered (F12, 2026-12-22)

- What: a machine that isn't in the old committed `config.json` looks there once per process. A git timeout isn't
  remembered.
- Why: settings are read every few seconds, and each look starts two git processes.
- What else: writing an empty config file to end the search. Then only reading settings would create files.

## Loads of one chat are chained (F18, 2026-12-22)

- What: a refresh asked for during a poll runs right after it. Another chat starts at once.
- Why: dropping it, as before, hid a message you just sent until the next poll.
- What else: cancelling the poll. That loses its answer and needs an abort on every link.

## The chat page is tested in node, without a DOM library (2026-12-22)

- What: `tests/js/browser.mjs` is a small stand-in for the browser, and every request waits for the test's answer.
- Why: the bugs were about timing, and here a test decides when each answer arrives. No package to install.
- What else: jsdom or Playwright. A browser run in CI comes with phase 2.3.

## Every page gets a new `#view` element (2026-12-22)

- What: `showPage` swaps `#view` for an empty copy before it mounts a page.
- Why: pages add listeners to that element. They piled up, so a page opened twice ran every click twice, and one
  click got past "click again to confirm".
- What else: every page removes its own listeners when it closes. That is seven places to forget it.

## CI proves its module check first (2026-12-22)

- What: before checking `ui/js`, the job feeds the check a broken module and fails if it is accepted.
- Why: plain `node --check` accepts broken ES modules on some Node versions, so a green result meant nothing.
- What else: pinning one Node version. That only hides it until the next update.

## The window decides what is worth a notification (2.3, 2026-12-22)

- What: the page compares the chat turns of two status answers and tells the Mac app, which only shows the result.
- Why: the logic is tested in node, works for a linked machine too, and the Swift part stays a few lines.
- What else: the app polls the server itself. It would need the token and its own copy of the machine switch.

## The browser check runs in CI only (2.3, 2026-12-22)

- What: `tests/smoke/window.mjs` opens every page of a real server, in Chromium on Linux and WebKit on macOS.
- Why: it sees what the stand-in can't: layout, the content security policy and the clipboard.
- What else: Playwright as a dependency of the repo. The app stays free of them.

## Links use a pinned certificate, one key per device, and no plain HTTP (2.4, 2026-12-22)

- What: the pairing code carries the runner's certificate fingerprint and the device's own key. Rights are per device.
- Why: nobody on the Wi-Fi can read a link, and one machine can be shut out without linking the others again.
- What else: Tailscale only, client certificates, trusting the first certificate seen. All in `docs/adr/0001-links.md`.

## A request nobody answers is denied after 60 minutes (2026-12-23)

- What: when an agent asks for approval, the request gets a time. After it, Brumesse answers "deny" as the button would.
- Why: nothing may run only because nobody was there, and one waiting request holds up the queue for everyone.
- What else: wait forever, or stop the whole turn. A denied agent can still finish and say what it couldn't do.
- The clock keeps going while the machine sleeps, so an old request is denied soon after it wakes.

## The logs stay files, and a logbook in SQLite holds what they say (2.9, 2026-12-23)

- What: every minute new log lines become patterns with a count per hour. Only warnings and errors are kept as text.
- Why: 1,658 real llama.cpp lines are 28 kinds of line. Counting them needs no model, and a restart must not lose them.
- What else: every line in the database (about 40 times bigger for the same answers), or a cache in memory.

## A model explains only what plain code can't name, and has no tools (2.9, 2026-12-23)

- What: off by default, on the local network only, when the model is idle. Its answer has a fixed form or is thrown away.
- Why: log lines can hold text from anywhere, so a line must never be able to make something happen.
- What else: let it act on what it finds. First it has to be right: 80% of at least 20 reports you marked.

## The app and the server bring each other back (2.10, 2026-12-24)

- What: on a Mac the app restarts a crashed server, and the server reopens a crashed app. Quit ends the server first.
- Why: it works however Brumesse was opened, and an agent's job goes on while only the window is gone.
- What else: `KeepAlive` in the login item. launchd then covers only a copy it started itself, not one you opened or
  just built, and the login item's `open` ends at once, so it would have to run the app in another way.
- After a crash Start all isn't run: the watchdog knows what was meant to run, and Start all would start more.

## The window follows Brumesse's design language (2.11, 2026-12-28)

- What: one light in a grey room. Eight tones, four signs and two typefaces instead of glass and a colour per state.
- Why: the window is there to show what needs you. With a colour for every state, everything asked for attention.
- What else: the same after the seven days. akram chose to do it now, so the joint test runs on the window that stays.
