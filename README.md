# Hermes Manager

One place to run and watch the local Hermes stack on each Mac:
**Ollama → model → Hermes gateway → Hermes desktop**.

- `Hermes Manager.app`: a window plus a menu-bar icon (server rack). It has a status card for
  each part, memory use, a list of settings that are out of sync, a settings form and log viewers.
- `manager.py`: the engine, using only the Python standard library. The app runs it in the
  background, and you can also run it from a terminal.
- `config.json`: settings shared by all your Macs, with per-Mac overrides under
  `machines.<LocalHostName>`. When you press Save in the app, it writes this Mac's overrides there.
- `../scripts/start-hermes-gateway.command` and `../scripts/start-hermes-desktop.command`:
  double-clickable shortcuts that use the same engine.

## Setting up a Mac (once per Mac)

1. Copy or sync this whole `agentic_harness` folder to the Mac (git, iCloud Drive or AirDrop).
   It must sit at a path the app can find, so rebuild the app if you move the folder.
2. Install the Xcode command line tools if you haven't: `xcode-select --install`
3. Build and install the app:
   ```bash
   ./hermes-manager/build-app.sh
   ```
   This puts **Hermes Manager.app** in `~/Applications`.
4. Open it. The first time, macOS asks whether it may access your Documents folder. Click Allow.
   You'll be asked again after each rebuild.
5. In **Settings for <this Mac>**, choose a model and context size that fit the Mac's RAM,
   then press **Save & apply**.
   Rough guide for `qwen3.5:35b-a3b` (about 22 GB): 32 GB RAM → 64k context with q8_0 KV cache
   and an 80% GPU share. With 24 GB or less, use a smaller model such as `qwen3:8b`.

## Terminal use

```bash
python3 hermes-manager/manager.py status        # what is running, memory, settings out of sync
python3 hermes-manager/manager.py up            # start everything in "start_all"
python3 hermes-manager/manager.py down          # close desktop, stop gateway, unload model
python3 hermes-manager/manager.py restart gateway
python3 hermes-manager/manager.py apply         # push settings into Hermes and Ollama
```

## What "Apply" does

- Writes `model.default`, `model.context_length`, `model.ollama_num_ctx` and
  `compression.threshold` into `~/.hermes/config.yaml` through `hermes config set`.
- Sets the Ollama environment variables with `launchctl setenv`: flash attention, KV cache type,
  keep-alive, parallel requests and max loaded models. It restarts Ollama only when flash
  attention or the KV cache type changed, then reloads the model at the configured context.
- Restarts the gateway if the Hermes config changed. Hermes desktop must be restarted by hand.
- The GPU memory share (`iogpu.wired_limit_mb`) needs your password, so it is a separate button.
  macOS resets it on reboot, and **Start all** sets it again.

## Keeping the model loaded

In the settings, set **Keep model loaded for** to `forever` (or `-1`), then press
**Save & apply**. The manager restarts Ollama once with that setting and loads the model, and the
Model card then says "kept loaded". Any other value, like `30m` or `2h`, unloads the model after
it has been idle that long.

The manager also writes the context size into the Ollama app's own settings (only while the app
is quit). Hermes talks to Ollama's OpenAI-compatible endpoint, which ignores the context Hermes
asks for and uses the app's setting instead. When the two differ, Ollama reloads the model on
every message.

## Stay awake (lid closed)

The **Stay awake** panel, the menu-bar item "Stay awake with lid closed", or
`manager.py awake on|off` switch macOS `pmset disablesleep`. While it is on, the Mac doesn't sleep,
even with the lid closed and nothing plugged in except power, so Hermes stays reachable over
Telegram. The screen still turns off. The menu-bar icon becomes a sun while it's on. Notes:

- It asks for your password each time you change it.
- It **stays on after a restart** until you turn it off.
- Keep the Mac plugged in, and don't put it in a bag while it's on: a closed MacBook that keeps
  running can get hot.

## When something else uses the Ollama port

If another `ollama serve` (a test backend, for example) listens on `127.0.0.1:11434`, requests to
that address reach it instead of the Ollama app, and that includes Hermes. The manager shows a
warning banner, and it refuses to load or unload models so it never touches the other server.
Start the other server on another port instead, for example
`OLLAMA_HOST=127.0.0.1:11435 ollama serve`.

The manager also caps the context at the model's own maximum. For example, `qwen3:8b` is capped
at 40,960 even when the setting says 64k, so Hermes compacts before Ollama would silently cut off
the start of the conversation.

The local web server only listens on 127.0.0.1, checks the Host header, and requires a per-run
token. Other web pages can't control it.
