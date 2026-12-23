# Brumesse

*Brume* is French for mist. Brumesse is the manager for the local model stack (it was called Hermes Manager until 2.1).

One window for the local model stack on each machine: **Ollama**, the **llama.cpp server** with saved
presets, your **GGUF files and Ollama models**, **Hermes** (gateway and desktop), and the apps that
use the models (**Qwen Code**, **Continue**, anything OpenAI-compatible). Macs can be linked so one
runs the models (the Pro) and another controls it (the Air).

The window is a translucent macOS window with a sidebar:

| Page | What it does |
|---|---|
| Health | watched services, temperature, memory and swap over a day or a week, alerts, rules |
| Overview | status cards with start/stop, settings out of sync, memory, stay awake, startup and watchdog, related processes |
| llama.cpp | server status and every URL to reach it, preset editor with the exact command, benchmark |
| Models | GGUF files with what the file contains (context, MoE, engram, MTP, vision); Ollama models with Load, Use for Hermes, Run in llama.cpp, Pull, Delete |
| Clients | every endpoint on this machine and linked machines, a reachability test, and setup for Qwen Code, Hermes, Continue and any app |
| Devices | this machine's addresses, “let other machines control this one”, linked machines, and what a linked machine may do |
| Storage | free space where the models are kept (an example of a page added by a module) |
| Settings | Ollama and Hermes, engines, startup (per machine, stored in `config.json`, see below) |
| Logs | llama.cpp, Ollama, gateway, Hermes and manager logs |

## Setting up a Mac (once per Mac)

1. Put this folder on the Mac (git clone or sync). The app remembers where it is, so rebuild the
   app if you move the folder.
2. Install the Xcode command line tools if you haven't: `xcode-select --install`
3. Build and install the app: `./build-app.sh`. It lands in `~/Applications` as **Brumesse** and opens.
4. Open it. macOS asks once whether it may access your Documents folder: Allow.
5. **Settings**: choose the Ollama model and context for this Mac, then **Save & apply**.
6. Optional: **Settings → Open at login** and **Run Start all when the manager opens**, so the
   models come back on their own after a restart.

Closing the window keeps Brumesse in the menu bar (the silhouette icon, a sun while staying awake).
**Quit** stops only the manager; models and servers keep running.

## Setting up a Linux machine (headless)

For a server with no screen, such as an Ubuntu Server mini PC: Brumesse runs there as a systemd
user service, and a Mac's window controls it over the network (see *Linking machines*). Models run
on the CPU in RAM. Fans, the GPU memory limit, stay awake and Hermes desktop are Mac-only and don't
appear for a Linux machine.

1. Python 3.9 or newer (Ubuntu 22.04 and later have it), and the engines you want:
   [Ollama](https://ollama.com/download/linux) (its installer creates `ollama.service`),
   llama.cpp's `llama-server` in `~/.local/bin`, `/usr/local/bin` or `~/llama.cpp/build/bin`, Hermes.
2. Clone this folder, then from it: `./install-linux.sh --ollama`
   - installs and starts the `brumesse.service` user unit (no sudo);
   - `--ollama` installs a small root-owned helper (`/usr/local/lib/brumesse/ollama-helper`) and a
     sudo rule that lets you run only that helper without a password. It can start, stop and
     restart `ollama.service` and write Brumesse's `OLLAMA_*` settings into a systemd drop-in,
     nothing else. Leave the flag out if Brumesse shouldn't touch Ollama.
3. The script then prints what is still yours to decide:
   - `sudo loginctl enable-linger $USER`, so Brumesse starts at boot without anyone logging in;
   - `sudo usermod -aG systemd-journal $USER`, so Brumesse can read Ollama's log.

llama.cpp runs in its own transient user unit (`brumesse-llama`), so restarting Brumesse never
stops the model. `systemctl --user status brumesse brumesse-llama` and
`journalctl --user -u brumesse` show what they're doing. `./install-linux.sh --uninstall` removes
the service (your settings stay).

## Where settings live

`config.json` is kept outside the project folder, so `git pull` never touches it:
`~/Library/Application Support/Brumesse/config.json` on macOS, `~/.config/brumesse/config.json`
on Linux. The first start of 2.3 moves the old `config.json` from the project folder there (and
renames the old one `config.json.moved`). If git already deleted it, the last committed copy is
recovered from git history, on a machine it names. The format is unchanged (`defaults` plus `machines.<name>`), so you
can copy one machine's file to another.

## Linking machines: runner and configurator

Each machine runs its own Brumesse and works on its own. Linking is optional. A *runner* answers
requests (the Pro, a Linux box); a *configurator* controls it (the Air, the one with the window).

**A Mac runner:**

1. On the Pro: **Devices → Let other machines control this one** → on. The Pro now answers on
   port 8766 (change it there). macOS may ask whether Python may accept incoming connections: allow it.
2. Still on the Pro: **Add a device**. Name it (Air), choose what it may use, and copy the
   **pairing code**. It is shown once.
3. On the Air: **Devices → Control another machine** → enter one of the Pro's addresses
   (`akrams-MacBook-Pro.local`, its Tailscale IP, or its Wi-Fi IP) and the code → **Link**.

**A Linux runner** (after *Setting up a Linux machine*), over SSH:

    python3 manager.py runner on   # listens on this machine's Tailscale address, port 8766
    python3 manager.py pair Air    # prints the address and the pairing code to enter on the Air

Then on the Air: **Devices → Control another machine**, with that address and code.

The sidebar then has a switch: **This machine | Pro | lab-main**. With a linked machine selected,
the sidebar is that machine's: it describes its own pages (GET `/api/manifest`), so Overview,
llama.cpp, Models, Storage and Logs show and control it, its Settings show read-only, and pages it
can't use (Fans on Linux) aren't there. A machine running Brumesse before 2.5 gets the old fixed
pages. Update every machine to the same version when you can.

Where the runner listens is **Listen on** on the Devices page (`runner_bind` in `config.json`): an
address, `tailscale` for this machine's Tailscale address, or `lan` for its address on your local
network. Left empty it means `0.0.0.0` (every network) on a Mac, as before, and `tailscale` on
Linux, so a Linux box never answers the LAN unless you ask it to. Without Tailscale, set `lan`. If
the machine has no such address yet, the runner waits and tries again every 15 seconds; it also
follows the address when it changes, and never falls back to listening everywhere.
`manager.py runner` shows what it's doing.

What the Air may do on a linked machine (the Devices page lists every action):

- **Allowed**: start, stop and restart Ollama, llama.cpp and the gateway; load, unload and pull
  Ollama models; create, edit, switch and benchmark llama.cpp presets; read the llama.cpp and
  Ollama logs.
- **Only on that machine itself**: settings, GPU memory limit, stay awake, start at login, Start
  all / Stop all, Apply, deleting models, which model Hermes uses, the Hermes desktop app, killing
  processes, linking devices and client setup.
- Presets edited from the Air may only use model files inside the linked machine's models folder
  or Ollama's storage, and their **extra arguments** can only be changed on that machine, because
  llama-server arguments can name any file or folder.

Every device has its own key and its own rights, and you can **Revoke** one without touching the
others (or `manager.py devices revoke NAME`):

| Right | What it allows |
|---|---|
| Look (`view`) | see status, models, benchmarks and the llama.cpp and Ollama logs. Always on |
| Engines (`engine`) | everything under *Allowed* above. On unless you untick it |
| Chat (`chat`) | use the Chat page here, once `chat remote on` is set too. Off unless you tick it |

Security: the runner only listens when you turn it on, and only speaks TLS, so nobody on the network
can read what passes. The pairing code holds the fingerprint of the runner's certificate; the Air
checks it on every connection and sends nothing to a machine that doesn't match. Every request is also
signed with the device's key (HMAC-SHA256 over the device, method, path, time, a one-time nonce and
the body), so it can't be changed or replayed. Treat a pairing code like a password. Keys stay in each
machine's state folder (`remote.json` and `link-identity.pem`, mode 600: `~/Library/Application
Support/Brumesse` on a Mac, `~/.local/state/brumesse` on Linux), never in `config.json`, and the window
never gets them. The reasons behind all this are in [docs/adr/0001-links.md](docs/adr/0001-links.md).

This covers Brumesse's own link. Apps that use a model directly (Qwen Code, Hermes on the Air) still
talk to llama.cpp or Ollama in plain HTTP, so use those over Tailscale or on a network you trust.

**Updating from 2.6 or older:** update both machines. An older window can't talk to a 2.7 runner, or
the other way round, and says which one to update. Links you already had then move over by themselves,
without chat; they show up as **Older links**. Better: add each machine as a device, link it again with
its code, and revoke *Older links*.

## Chat (preview)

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
titles, messages and answers. The Mac app counts what waits for you in the menu bar and sends a
notification when a chat needs your approval or is finished while you look elsewhere. For a record outside
Brumesse, `python3 manager.py chat export --since 2026-12-01` prints one JSON line per message.

## Connecting apps (Clients page)

Every engine speaks the OpenAI API at `<base URL>/v1`. An app needs three values: the **base
URL**, the **model name**, and an **API key** (any text when the server has none).

- **Endpoints** lists llama.cpp and Ollama on this machine and on each linked machine, with the URL this
  machine should use and the models each serves. **Test from this machine** checks that it answers.
  An endpoint on another machine is only reachable when its server listens on the network: llama.cpp
  presets have **Who can connect → Every device on the network**; Ollama needs **Expose Ollama to
  the network** in the Ollama app's settings.
- **Qwen Code**: **Add to Qwen Code on this machine** writes an OpenAI provider into
  `~/.qwen/settings.json` (model, base URL, context window, key in `env`) and can make it the
  default. A backup of the file is kept next to it (last 5). In Qwen Code, switch with `/model`.
  Remove takes it out again.
- **Hermes**: **Point Hermes at …** makes Hermes on this machine use that endpoint, for example the
  Air's Hermes running on the Pro's llama.cpp. **Use Ollama on this machine instead** switches back.
  Settings → **Hermes uses** shows which one is active.
- **Continue** (VS Code): a ready-to-paste block for `~/.continue/config.yaml`.
- **Any app**: the three values, a `curl` test, a Python example with the `openai` package, and
  environment variables.

## llama.cpp

- A **preset** is one `llama-server` command: model file (and vision projector), network,
  context and KV cache, engram on the SSD, MTP speculative decoding, sampling, extra arguments.
  The page shows the exact command. **Save & restart server** saves it, makes it the default and
  (re)starts the server.
- The server runs detached, logs to `~/Library/Logs/llama-server.log`, and keeps running when the
  manager quits. A llama-server started from a terminal is detected too, and the page tells you
  when it runs a different command than the preset.
- **Benchmark** sends the same prompt twice and records generation speed, prompt speed and MTP
  draft acceptance, so presets can be compared (for example MTP depth 1 against 2).
- **One engine at a time** (Settings, on by default): starting llama.cpp unloads Ollama's models,
  and loading an Ollama model stops llama.cpp, so two big models never share memory.
- The program is found on your PATH, in Homebrew or in `~/llama.cpp/build/bin`; set
  **llama-server program** in Settings if yours is elsewhere.

## Models and tuned presets

**Tuned preset** (GGUF files) and **Run in llama.cpp** (Ollama models) read the model file's
header and build a preset for this machine:

- **Context**: the largest step that fits in the GPU's share of memory next to the weights,
  counting only the layers that keep a cache (Qwen3.5/4 hybrids cache 1 layer in 4; sliding-window
  layers cache only their window). A mixture-of-experts file bigger than the GPU share still runs,
  because macOS pages experts in from the SSD; its context then stays at 64k.
- **Engram** (`per_layer_token_embd`, Qwen4): kept on the SSD with mmap and lazy loading.
- **MTP head**: speculative decoding on, depth 2.
- **Vision**: a projector (`mmproj`) in the same folder, or Ollama's, is attached.
- **Sampling**: the values the model's makers put in the file, or Ollama's own settings for that
  model.

Ollama models in GGUF format run in llama.cpp straight from Ollama's storage, with no copy.
Models Ollama stores as MLX/safetensors can't: the Models page marks them.

## Start at login and the watchdog

- **Open at login** installs `~/Library/LaunchAgents/local.brumesse.plist`, which opens the
  app hidden (menu bar only) when you log in.
- **Run Start all when the manager opens** then starts everything ticked under **“Start all”
  starts** (Ollama, the Ollama model, llama.cpp, the gateway, the desktop app). With one engine at
  a time on and both the Ollama model and llama.cpp ticked, llama.cpp wins.
- **Watchdog**: see the next section.

## Health: watchdog, temperatures, alerts and rules

- **Watchdog**: looks after llama.cpp, Ollama and the Hermes gateway once you started them from
  Brumesse. It restarts one that crashed, or that stopped answering for about a minute (the gateway:
  two). A model that is loading counts as busy, not broken. After 3 restarts without 10 healthy
  minutes in between it gives up and alerts you. It never restarts what you stopped, also when you
  stopped it in its own app. It notices a server that no longer answers at all; a server that answers
  its health check but is stuck on one request looks healthy to it.
- **History**: temperature, memory and swap every 30 seconds, kept for 7 days in `health.db` in the
  state folder. The **Health** page draws them, and the Overview shows the last day of temperatures.
- **Alerts**: the watchdog gave up, the CPU or GPU stayed above 95 °C for 5 minutes, or less than
  10 GB of disk is left. On macOS they also arrive as notifications, under the name Script Editor. The
  Health page has a test button and the limits.
- **Rules**: "when this, do that", from a fixed list: when the temperature, memory, swap or free disk
  space passes a limit for some minutes, tell me, stop the models, stop llama.cpp or unload Ollama's
  models. For example: stop every running model when it is above 95 °C for 5 minutes.

## What Apply does

- Writes the Hermes model settings with `hermes config set`: provider, base URL, model, context,
  and the compaction threshold. With **Hermes uses → an endpoint**, the base URL is that endpoint.
- Sets the Ollama environment with `launchctl setenv` (flash attention, KV cache type,
  keep-alive, parallel requests, max loaded models) and restarts Ollama only when a setting that
  needs it changed, then loads the model at the configured context.
- Restarts the gateway if the Hermes config changed.
- The GPU memory share (`iogpu.wired_limit_mb`) needs your password, so it has its own button.
  macOS resets it on reboot; **Start all** sets it again.

**Keep model loaded for** `forever` keeps the Ollama model in memory. The manager also writes the
context into the Ollama app's own settings, because Ollama's OpenAI endpoint ignores the context
Hermes asks for. Context is capped at the model's own maximum, so Hermes compacts before Ollama
would silently drop the start of a conversation.

## Stay awake (lid closed)

The Overview panel, the menu-bar item or `manager.py awake on|off` switch `pmset disablesleep`:
the Mac keeps running with the lid closed so Hermes and the models stay reachable. It asks for your
password, stays on after a restart until you turn it off, and the screen still turns off. Keep the
Mac plugged in and out of a bag while it's on.

## When something else uses the Ollama port

If another `ollama serve` listens on `127.0.0.1:11434`, requests (Hermes included) reach it
instead of the Ollama app. The manager shows a warning and won't load or unload models there.
Run the other server on another port: `OLLAMA_HOST=127.0.0.1:11435 ollama serve`.

## Terminal

```bash
python3 manager.py status            # what runs, memory, settings out of sync
python3 manager.py health            # temperatures, watched services, alerts and rules
python3 manager.py up | down         # Start all / Stop all
python3 manager.py start llama       # start|stop|restart ollama, model, llama, gateway, desktop
python3 manager.py use "qwen4"       # run a llama.cpp preset and make it the default
python3 manager.py llama-cmd qwen4   # print a preset's llama-server command
python3 manager.py bench llama
python3 manager.py login on|off
python3 manager.py chat on|off       # the Chat page (preview, off by default)
python3 manager.py chat export [--since DATE]   # messages and answers as JSON lines, on this machine only
python3 manager.py actions           # every action and whether a linked machine may run it
```

## How it's built (and how to extend it)

Python standard library only (macOS's `/usr/bin/python3` is enough), a plain HTML/CSS/JS window,
and a small Swift app around it.

```
manager.py            entry point (terminal and the app)
config.example.json   what config.json looks like; your settings live outside the repo (below)
hm/
  platform/           what differs per OS: base.py (shared POSIX parts), darwin.py (macOS), linux.py (systemd)
  registry.py         actions, status cards, pages and panels (the manifest), and what a linked machine may run
  overview.py         the Overview page as panels
  settings_form.py    the Settings page as a form panel, and what it may save
  config.py paths.py  settings layers, every file location
  system.py           memory, GPU limit, stay awake, network addresses
  ollama.py           Ollama: environment, models, load/unload, pull/delete, its cards and actions
  llama.py            llama.cpp: presets, the server, benchmark, its card and actions
  gguf.py library.py  reading GGUF headers; GGUF files, Ollama models and tuned presets
  hermes.py           Hermes config, gateway and desktop
  engines.py          one engine at a time
  lifecycle.py        Apply, Start all, Stop all, start at login
  watchdog.py supervise.py  what to keep running, and restarting it (supervise.py: what you asked for)
  health.py sensors.py  the Health page and its loop; temperatures of any machine
  health_store.py alerts.py rules.py  a week of readings (SQLite), alerts, "when this, do that"
  remote.py           runner (answers linked machines) and links (the Macs this one controls)
  clients.py          endpoints and client setup (Qwen Code, Hermes)
  chat_store.py chat_worker.py chat_agents.py  chats and turns (SQLite), the queue, the agents
  chat_git.py chat_proc.py  the branches and folders of chats; running programs for them
  status.py server.py the status payload and the HTTP API
ui/
  index.html style.css  the window and its glass design
  js/core.js js/main.js shared helpers, the sidebar, polling, the device switch
  js/pages/*.js         the custom pages (llama.cpp, Models, Chat, Benchmark, Fans, Clients, Devices, Logs)
  js/lib/*.js           logic without a browser: code blocks, search, notifications
  js/panels/*.js        the generic panels other pages are made of (meter, table, form, ...)
modules/              drop-in packages that add cards, actions and pages without touching hm/ or ui/
app/main.swift        the macOS window (vibrancy) and menu-bar icon; build-app.sh builds it
app/icon.png          the app icon, made by app/make_icon.py from app/icon-photo.jpg
app/MenuIcon*.png     the menu-bar silhouette; ui/brand.png is the sidebar's copy of the icon
install-linux.sh      the systemd user service on Linux; linux/ollama-helper is its root helper
```

To add an engine (LM Studio, MLX, vLLM, …): write `hm/<engine>.py`, register a card with
`@component("key", "Label", order)` and its actions with `@action("start:key", scope="engine")`
(or `scope="system"` for anything a linked machine must not do), and import it in `hm/server.py`. If it needs an OS command, add it to `hm/platform/` and call
it through `P`; an action only some machines can do takes `needs="<feature>"`. The
Overview shows the card with Start, Restart and Stop, the terminal gets `start key`, and linked
machines get exactly the actions marked `engine`. A new page is usually Python only:
`registry.page(...)` plus `@registry.panel(...)` functions that return data for the generic panels
(see `modules/README.md`). A page that needs its own controls is a file in `ui/js/pages/`,
registered with `custom=True` and listed in `CUSTOM` in `ui/js/main.js`.

The window's server listens on 127.0.0.1 only, checks the Host header and needs a per-run token,
so other web pages can't drive it.
