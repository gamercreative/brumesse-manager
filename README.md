# Brumesse

*Brume* is French for mist. Brumesse takes care of your AI agents, so they can do their work on your own
machines without you watching over them. She gives agents such as **Hermes** and **Qwen Code** a local model
to think with, through **Ollama** or **llama.cpp**, keeps what they need running, and tells you when something
needs you.

![The Overview page with made-up readings. One agent works, and another has the light because it waits for an answer](docs/images/overview.png)

- **One place** for your models, the servers that run them, their settings and their logs.
- **It looks after itself**: restarts a server that crashed or hangs, keeps a week of temperatures, and tells
  you when something needs you.
- **One light in a grey room**: what needs you is lit, and everything else stays quiet. So one look is enough.
- **Several machines**: let one run the models and control it from another, over an encrypted link with a key
  per device.
- **Chat with agents** (preview): **Hermes**, and **Qwen Code**, which works on its own branch of your repo.
- **Nothing to install around it**: Python's standard library, plain JavaScript and a small Swift app. It
  runs on macOS 13 or later, and on Linux without a screen.

## Install on a Mac

1. Install [Ollama](https://ollama.com/download) and open it once. (Or use llama.cpp: `brew install llama.cpp`.)
2. Install Apple's command line tools, if you don't have them: `xcode-select --install`
3. Get Brumesse and build the app. It lands in `~/Applications` and opens:

   ```bash
   git clone https://github.com/gamercreative/brumesse-manager.git
   cd brumesse-manager
   ./build-app.sh
   ```

4. On the **Models** page, pull a model, for example `qwen3.5:9b` (use a smaller one if the Mac has less than 16 GB).
5. On the **Settings** page, choose that model and press **Save & apply**. On the **Overview** page, press **Load**.

The app runs from this folder, so keep it, and build again if you move it. Closing the window keeps Brumesse
in the menu bar. **Quit** stops only Brumesse; the models keep running.

## Install on Linux

For a server without a screen. It needs systemd and Python 3.9 or newer.

```bash
curl -fsSL https://ollama.com/install.sh | sh
git clone https://github.com/gamercreative/brumesse-manager.git
cd brumesse-manager
./install-linux.sh --ollama        # a service of your own user; --ollama lets it restart Ollama
ollama pull qwen3.5:9b
python3 manager.py start model
```

[Brumesse on a Linux server](docs/LINUX.md) says what the script installs, and how to start it at boot.

## Use it

Both ways end with the same thing, an address any OpenAI-compatible app can use:

```bash
curl http://127.0.0.1:11434/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model": "qwen3.5:9b", "messages": [{"role": "user", "content": "Say hello"}]}'
```

The **Clients** page lists every address and sets up Qwen Code, Hermes and Continue. With llama.cpp the
address is `http://127.0.0.1:8080/v1`: press **Tuned preset** beside a GGUF file on the Models page to start.

## Read more

| | |
|---|---|
| [Guide](docs/GUIDE.md) | every page, settings, presets, the watchdog, alerts, the terminal commands |
| [Linking machines](docs/LINKING.md) | let one machine control another, and what it may do |
| [Chat](docs/CHAT.md) | Hermes and Qwen Code in the window |
| [Architecture](docs/ARCHITECTURE.md) | how it is built, and why |
| [Design](docs/DESIGN.md) | how it looks and why, the four signs, and what to do when you add something |
| [Contributing](CONTRIBUTING.md) | how to run the tests, add an engine or a page, and report a problem |

## License

Copyright 2026 Akram Seifeddine. Licensed under the [Apache License 2.0](LICENSE). The two typefaces in `ui/fonts/`
have a licence of their own, the SIL Open Font License, which lies beside them.
