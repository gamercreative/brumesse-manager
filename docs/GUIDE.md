# Guide

What each part of Brumesse does. For the first steps, see the [README](../README.md).

## The window

| Page | What it does |
|---|---|
| Health | watched services, temperature, memory and swap over a day or a week, alerts, rules |
| Overview | the agents and whether their model answers, status cards with start/stop, settings out of sync, memory, stay awake, startup and watchdog, related processes |
| llama.cpp | server status and every URL to reach it, preset editor with the exact command, benchmark |
| Models | GGUF files with what the file contains (context, MoE, engram, MTP, vision); Ollama models with Load, Use for Hermes, Run in llama.cpp, Pull, Delete |
| Clients | every endpoint on this machine and linked machines, a reachability test, and setup for Qwen Code, Hermes, Continue and any app |
| Devices | this machine's addresses, “let other machines control this one”, linked machines, and what a linked machine may do |
| Storage | free space where the models are kept (an example of a page added by a module) |
| Settings | Ollama and Hermes, engines, startup (per machine, stored in `config.json`, see below) |
| Logs | llama.cpp, Ollama, gateway, Hermes and manager logs |

### What the signs say

![The four signs on their cards: off, calm, working and needs you. By night above, by day below](images/signs.png)

The more light, the more it needs you. An empty ring is off or over, a quiet dot is well, and a small light on its way
round is working. The full light needs you: an agent waits for your answer, or something is wrong that Brumesse can't
put right by herself. A page has one lit button at most, the one to look at first.

In the menu bar it is her shape. An outline means that nothing waits for you. When it is full, something does, and the
number beside it says how much. A sun means that the Mac stays awake with the lid closed.

## Where settings live

`config.json` is kept outside the project folder, so `git pull` never touches it:
`~/Library/Application Support/Brumesse/config.json` on macOS, `~/.config/brumesse/config.json`
on Linux. The first start of 2.3 moves the old `config.json` from the project folder there (and
renames the old one `config.json.moved`). If git already deleted it, the last committed copy is
recovered from git history, on a machine it names. The format is unchanged (`defaults` plus `machines.<name>`), so you
can copy one machine's file to another.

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
- **After a crash** Brumesse comes back by herself, also without Open at login. If her engine stops, the app starts it
  again; if the app stops, the engine keeps working and opens it again in the menu bar. Models keep running, and Start
  all isn't run again, so what you stopped stays stopped. After 3 restarts without 10 good minutes in between she stops
  trying and tells you. To stop her, use **Quit Brumesse**: Force Quit looks like a crash, so she comes back. If both
  stop at the same moment, or the Mac restarts, only Open at login brings her back.

## Health: watchdog, temperatures, alerts and rules

- **Watchdog**: looks after llama.cpp, Ollama and the Hermes gateway once you started them from
  Brumesse. It restarts one that crashed, or that stopped answering for about a minute (the gateway:
  two). A model that is loading counts as busy, not broken. After 3 restarts without 10 healthy
  minutes in between it gives up and alerts you. It never restarts what you stopped, also when you
  stopped it in its own app. It notices a server that no longer answers at all; a server that answers
  its health check but is stuck on one request looks healthy to it.
- **History**: temperature, memory and swap every 30 seconds, kept for 7 days in `health.db` in the
  state folder. The **Health** page draws them, and the Overview shows the last day of temperatures.
- **Agents**: the Overview shows Hermes and Qwen Code, what each is doing in the chat, and whether the model it
  uses answers. Work you start in Telegram or a terminal doesn't show there. An agent that is up without a
  model for 3 minutes is an alert, and so is a chat job without a sign of life for 20 minutes. Brumesse
  doesn't end that job: a slow model can be silent for long. You can change the limit on the Health page.
- **Alerts**: the watchdog gave up, the CPU or GPU stayed above 95 °C for 5 minutes, or less than
  10 GB of disk is left. On macOS they also arrive as notifications, under the name Script Editor. The
  Health page has a test button and the limits. Alerts of a linked machine arrive here too, within a minute.
- **Rules**: "when this, do that", from a fixed list: when the temperature, memory, swap or free disk
  space passes a limit for some minutes, tell me, stop the models, stop llama.cpp or unload Ollama's
  models. For example: stop every running model when it is above 95 °C for 5 minutes.

## Logbook: what the logs say

Every minute Brumesse reads the new lines of the llama.cpp, Ollama, Hermes and Brumesse logs and sorts them into
patterns: lines that differ only in numbers, paths and addresses count as one. The **Logbook** page shows the errors
and warnings of the last 7 days that way, and a **report** when one is new, comes 3 times in 24 hours, or comes far
more often in an hour than usual. The logs stay files; the logbook is `logbook.db` in the state folder and keeps 90 days.
Passwords and keys it recognises are replaced before a line is stored.

- **Causes it knows**, such as a request that doesn't fit in the context, are named by plain code.
- **A model for the others**: switch on **Let a model explain** on the page, or run `manager.py logbook on`. It uses
  the model that already runs on this machine, or one you pick on a linked machine, and never loads one. It waits until
  no chat job runs and the model had 5 quiet minutes, and writes at most 12 reports in 24 hours. After 8:00 it also sums
  up the day, if something went wrong. The model has no tools: a report is text, and nothing happens because of it.
- **Right or wrong**: mark each report. A line whose cause you marked right isn't reported again, and the model sees
  your verdicts the next time. The page counts them: the model passes its trial with 80% right of at least 20.
- **Categories**: the model picks one, or adds one when none fits. You can rename and merge the added ones.
- `llama-server.log` is moved to `llama-server.log.1` when it passes 100 MB, which replaces the older one.
- On Linux, logs that only live in the systemd journal aren't read yet.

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
python3 manager.py logbook [on|off]  # what the logs say; on|off: let a local model explain it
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
