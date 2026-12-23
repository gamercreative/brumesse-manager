# Linking machines: runner and configurator

Each machine runs its own Brumesse and works on its own. Linking is optional. A *runner* answers
requests (the Pro, a Linux box); a *configurator* controls it (the Air, the one with the window).

**A Mac runner:**

1. On the Pro: **Devices → Let other machines control this one** → on. The Pro now answers on
   port 8766 (change it there). macOS may ask whether Python may accept incoming connections: allow it.
2. Still on the Pro: **Add a device**. Name it (Air), choose what it may use, and copy the
   **pairing code**. It is shown once.
3. On the Air: **Devices → Control another machine** → enter one of the Pro's addresses
   (`studio.local`, its Tailscale IP, or its Wi-Fi IP) and the code → **Link**.

**A Linux runner** (after [setting it up](LINUX.md)), over SSH:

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
never gets them. The reasons behind all this are in [docs/adr/0001-links.md](adr/0001-links.md).

This covers Brumesse's own link. Apps that use a model directly (Qwen Code, Hermes on the Air) still
talk to llama.cpp or Ollama in plain HTTP, so use those over Tailscale or on a network you trust.

**Updating from 2.6 or older:** update both machines. An older window can't talk to a 2.7 runner, or
the other way round, and says which one to update. Links you already had then move over by themselves,
without chat; they show up as **Older links**. Better: add each machine as a device, link it again with
its code, and revoke *Older links*.
