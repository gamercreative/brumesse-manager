# Chat (preview)

The Chat page talks to **Hermes** and **Qwen Code** on this machine or on a linked one. It is off by
default:

    python3 manager.py chat on          # the Chat page appears in the window
    python3 manager.py chat remote on   # linked machines with the Chat right may chat here too

The Hermes gateway needs its API server: put an `API_SERVER_KEY` of at least 16 characters in
`~/.hermes/.env` and restart the gateway. Every message goes into one queue and runs one at a time,
because everything shares one model. When Hermes wants approval for a command, the page shows it
with **Allow once** and **Deny**. A request nobody answers within 60 minutes is denied. `chat off` lets a running message finish and starts no new one.

**Qwen Code** works on your Git repos. Tell Brumesse which ones, on the machine that has them:

    python3 manager.py chat repo add myapp ~/code/myapp --base main --check "python3 -m unittest"

- Each chat gets its own copy of the repo (a Git worktree) on its own branch, `brumesse/<chat id>`.
  Your own checkout is never touched. Every message that changes files becomes one commit.
- **Ask** answers questions, **Edit** (the default) changes files, **Full** also runs any command as your
  user and has to be allowed first: `chat full on`.
- `--check` is a command that runs after every change. It runs code that the agent just wrote, with the
  access you have. A failed check is shown and doesn't undo anything.
- **View diff** shows what changed. **Open PR** pushes the branch and opens a pull request with the GitHub
  tool (`gh auth login` first). Brumesse never merges. **Discard** removes the copy and the local branch.
- `chat worktrees` lists the copies and how much room they take.

Qwen Code has to be installed there and pointed at a model (Clients page).

Messages and code blocks have a copy button, the pencil renames a chat, and the search box looks through
titles, messages and answers. In the list, a chat that waits for your approval has the full light and the words
"needs you". The Mac app counts what waits for you in the menu bar and sends a notification when a chat needs your
approval or is finished while you look elsewhere. For a record outside Brumesse,
`python3 manager.py chat export --since 2026-12-01` prints one JSON line per message.
