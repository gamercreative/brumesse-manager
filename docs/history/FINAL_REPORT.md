# Brumesse 2.5: final report (Linux port, phases A–E)

main is at the Phase E merge. Every phase was merged with `--no-ff` and pushed, with no force push
and no history rewrite. The pre-review state is tagged `pre-review`. There are 94 unit tests
(none existed before) and they pass on Python 3.9. Details: `REVIEW.md` beside this file (old work) and
`docs/ARCHITECTURE.md` (design and phase notes).

## The overnight work: kept, fixed, dropped

- **Kept:** repo hygiene, request locks, private (0600) state files, body-length checks, the
  version handshake, the module loader (it now has a real user, `modules/storage`).
- **Kept and fixed:**
  - HMAC signing. A nonce was recorded before the signature was checked, so anyone could poison
    the replay cache; an empty key was accepted.
  - Untracking `config.json`. The loader quietly replaced a missing config with placeholders. Now
    the config lives outside the repo and is migrated once, from git history if git deleted it.
- **Fixed (older bug):** two saves at once could lose settings (`write_json` shared a temp file).
- **Dropped:**
  - live metrics, which nothing showed and which cost 3 subprocesses every 2 s
  - `/api/pages` with module JavaScript, which the manifest replaces
  - unused watchdog hooks
  - the Fleet module (its page never loaded)
  - the overnight report files

## What works on Linux (in code, against fixtures)

- **Platform layer:** `hm/platform/linux.py`.
  - Machine facts: XDG paths, `/proc` memory and CPU, `ip -j` addresses.
  - Services: `systemctl` (Ollama as a system service, Hermes gateway and Brumesse as user units),
    journal logs, `ss` listeners.
  - llama-server under `systemd-run --user`.
- **Installer:** `install-linux.sh` sets up the user service. With `--ollama` it also adds a
  root helper that only writes whitelisted `OLLAMA_*` values, and a sudo rule for that helper.
- **Runner:** listens on the Tailscale address by default. It retries every 15 s when Tailscale is
  down and never falls back to 0.0.0.0. Commands: `runner on|off`, `pair`, `pair --new`.
- **Window:** a Linux machine's sidebar has no Fans page, GPU limit or stay awake. Overview and
  Settings come from its manifest, and Settings is read-only from the Air.

## Unverified (no Linux machine was reachable; no VM image downloaded)

- every Linux parser against real output (the fixtures are hand-written to the documented
  formats; `tests/fixtures/linux/capture.sh` collects real ones)
- `install-linux.sh`, the helper and sudo rule, `systemd-run`, journal access, a reboot with linger
- binding to Tailscale and pairing lab-main with the Air
- the Hermes gateway unit name when `HERMES_HOME` is a profile
- whether the `/usr/share/ollama` models folder is readable
- the Pro. It is still on 2.1, and the Air (2.2 and later) can't talk to it until it updates. Its
  key and the Air's link didn't move, so the link should work once the Pro runs 2.5; not tested.

## Install on lab-main and pair it with the Air

On lab-main (Tailscale up, Python 3.9 or newer):

```bash
git clone https://github.com/gamercreative/brumesse-manager.git ~/brumesse-manager
cd ~/brumesse-manager && ./install-linux.sh --ollama   # asks for sudo once, for the Ollama helper
sudo loginctl enable-linger $USER                        # start at boot without logging in
sudo usermod -aG systemd-journal $USER                   # optional: read Ollama's log (log in again)
python3 manager.py runner on
python3 manager.py pair                                  # prints http://100.x.y.z:8766 and the key
```

On the Air (already on 2.5): go to **Devices → Control another machine**, then enter that address
and key. On the Pro, run `git pull` and reopen Brumesse. If the Air's link then answers "bad
signature", run `python3 manager.py pair --new` on the Pro and link again.

## The three weakest points

1. **Linux has never run on Linux.** All of it is checked against hand-written output.
   `ss`, `ip -j`, `systemctl show` and `journalctl` formats are where the first bugs will be.
2. **The link is authenticated, not private.** There is one shared key per machine, no per-device
   keys and no revocation short of `pair --new`. Traffic is plain HTTP. Over Tailscale it is
   encrypted, but a Mac runner still listens on 0.0.0.0 by default, so anyone on that Wi-Fi can
   read its status, settings and logs (though they can't forge a request).
3. **The window has no automated tests.**
   - It now has three ways to draw a page: panels, custom pages, and the legacy Overview for old
     machines.
   - The switching and manifest logic in `main.js` is the most stateful code in the project; two
     timing bugs were found in it this phase, by hand, in a browser.
