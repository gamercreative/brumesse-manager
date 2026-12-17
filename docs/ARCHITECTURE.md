# Brumesse architecture

One core runs on every machine (macOS and Linux). Each machine serves its own data; the window
on the Air draws whichever machine is selected. Standard library only, Python 3.9+, plain JS.

## Layers and allowed imports

Imports point down only. A module may import anything in a lower layer, never a higher one.

| Layer | Modules | Job |
|---|---|---|
| 0 base | `util` | run commands, HTTP, JSON files |
| 1 platform | `platform/` (`base`, `darwin`, `linux`) | everything that differs per OS |
| 2 plumbing | `paths`, `config`, `jobs`, `registry` | file locations, settings layers, actions/cards/panels |
| 3 engines | `system`, `gguf`, `ollama`, `llama`, `hermes`, `fans`/`smc` (Mac) | one module per thing Brumesse runs |
| 4 rules | `engines`, `library`, `lifecycle`, `remote`, `clients`, `processes`, `bench` | built on the engines |
| 5 surface | `status`, `manifest`, `server`, `cli` | what the window and the terminal call |
| 6 UI | `ui/` | draws data from layer 5, local or linked |

`modules.py` loads drop-in packages from `modules/`; they sit at layer 4. No module outside
`hm/platform/` (and the Mac-only `fans`/`smc`) runs an OS-specific command or checks the OS.

## Platform interface (`hm/platform/base.py`)

`hm.platform.P` is the one backend for this machine, picked in `platform/__init__.py` from
`sys.platform`. A third OS is one new file plus one line there.

| Member | Returns / does |
|---|---|
| `name`, `features` | `"darwin"`/`"linux"`; a frozenset such as `fans`, `gpu_limit`, `stay_awake`, `hermes_desktop` |
| `machine_name()`, `machine_info()` | LocalHostName or hostname; `{cpu, model, os, ram_gb, memory: "unified"/"cpu"}` |
| `memory()` | `{total_mb, free_percent, swap_used_mb}` |
| `model_memory_mb()` | memory a model may use: the GPU's share on unified memory, RAM minus a reserve on CPU |
| `lan_ip()`, `tailscale_ip()`, `local_hostname(name)` | ways another machine reaches this one (`system.addresses()` lists them) |
| `paths` | `config`, `state`, `logs`, `legacy_state` folders |
| `service(name, verb, env=None, log=print)` | start/stop/restart a service this OS runs for us (`ollama`, `hermes-desktop`) |
| `service_state(name)` | `{installed, running, pid}` (`ollama`, `hermes-gateway`, `hermes-desktop`) |
| `service_env(name, keys)` / `set_service_env(name, env, log)` | environment the service starts with (launchctl / systemd drop-in) |
| `read_log(source, lines)`, `service_log_find(name, needle)` | text of a log that may live in a file or in the journal; the first line of a service's log containing `needle` |
| `spawn(unit, argv, log_path)` | start a detached server that survives a Brumesse restart; returns its pid |
| `processes()`, `command_of(pid)`, `listeners(port, pids)` | ps rows; TCP listeners `{pid, name, family, address}` (pid `None` when the OS won't say) |
| `process_kinds` | extra command patterns (Ollama.app, Hermes.app) for the Processes panel |
| `autostart(on)`, `autostart_state()` | open at login (LaunchAgent) or enable the systemd user service |
| `open_url(url)` | open the window in a browser |
| `gpu_limit_mb()`, `set_gpu_limit(mb)`, `awake_state()`, `set_awake(on)` | only when the feature is listed |
| `default_runner_bind()`, `migrate(log)` | `0.0.0.0` on macOS, `tailscale` on Linux; one-time moves (old Hermes Manager name) |

Registration asks the platform: `@action(..., needs="gpu_limit")` and
`@component(..., needs="hermes_desktop")` register nothing when the feature is missing, so the
card, button, CLI command and remote capability all disappear together.

## Settings and state

- Settings: `<config>/config.json` (`~/Library/Application Support/Brumesse/` on macOS,
  `~/.config/brumesse/` on Linux). Same format as before: `defaults` plus `machines.<name>`, so a
  file can still be copied between machines. Migrated once from the repo's `config.json`, or,
  when git already deleted that, from the last committed copy in git history.
- State (pairing key, links, llama state, benchmarks): `~/Library/Application Support/Brumesse/`
  and `~/.local/state/brumesse/`. Logs: `~/Library/Logs`, `~/.local/state/brumesse/logs`.

## Manifest (Phase E)

`GET /api/manifest` (allowed remotely, data only):

```json
{"api": 1, "os": "linux", "machine": "lab-main", "version": "2.3", "features": ["..."],
 "pages": [{"id": "overview", "title": "Overview", "icon": "grid", "scope": "target",
            "panels": [{"id": "memory", "type": "meter", "title": "Memory",
                        "source": "/api/panel/memory", "actions": []}]},
           {"id": "llama", "title": "llama.cpp", "icon": "chip", "scope": "target", "custom": true}]}
```

Panels register like cards: `@panel("overview", "memory", "meter", "Memory", order=10)` on a
function returning the panel's data; `GET /api/panel/<id>` serves it. Types: `meter`, `stats`,
`cards`, `table`, `form`, `log`, `actions`. The UI keeps an allow-list of types and icons,
escapes every string, shows "update Brumesse" for an unknown type, and uses today's fixed pages
when a machine has no manifest (2.2 and older). Custom pages (llama.cpp, Models, Benchmark)
only appear or disappear through the manifest; their JS stays in `ui/js/pages/`.

## Security model

- **Window server**: 127.0.0.1 only, Host header allow-list (stops DNS rebinding), a per-run
  token on every `/api/` call. Only `/` and `/ui/` are served without it.
- **Runner** (off by default): every request is HMAC-SHA256 signed with the pairing key
  (method, path with query, timestamp, nonce, body hash); 60 s window; a nonce is remembered
  only after a valid signature. The key lives in the state folder (0600), never in settings,
  never in the page. Routes are local-only unless marked `remote_ok`; actions are `engine`
  (a linked machine may run them) or `system` (only on the machine itself).
- **Bind**: `runner_bind` = `tailscale` (Linux default), `lan`, `0.0.0.0` or an address. If
  the wanted address is missing (Tailscale down), the runner retries every 30 s and says so;
  it never falls back to 0.0.0.0 by itself.
- **Root on Linux**: `install-linux.sh` installs a root-owned helper that writes only
  whitelisted `OLLAMA_*` values into Ollama's drop-in, and a sudoers rule that allows exactly
  that helper and `systemctl start|stop|restart ollama`. No password is ever stored.
- **Linked machines send data, never HTML or JavaScript.**

## Where I disagree with the plan, and other decisions

1. **HMAC is already done.** The plan lists HMAC signing as future work; the overnight run
   built it and the review fixed it. It stays: the key no longer crosses Wi-Fi in the clear.
   Per-device keys and an admin scope are still future work.
2. **Mac runner keeps binding 0.0.0.0.** The Air reaches the Pro over Wi-Fi today
   (`192.168.1.125`); a Tailscale-only default on macOS would break that link. Linux defaults to
   Tailscale as asked.
3. **No `if linux` even inside engines' data.** Ollama's "managed vs foreign server" becomes
   "the pid the platform reports for the `ollama` service" on both OSes, which also fixes
   "treat `ollama serve` as managed" on Linux without a special case.
4. **A sudo helper instead of a sudoers rule on `tee`/drop-in writes.** Letting the user write
   any drop-in for a root unit allows `ExecStart=` overrides, which is root. The helper
   validates keys and values first.
5. **Logs through `read_log`.** Ollama on Linux logs to the journal, not a file; the Logs page
   and the "server config" check use the same call.
6. **`modules.py` stays** as the way a new Python module adds panels without editing `server.py`.
   Drop-in modules can't ship JavaScript (dropped in review).
7. **`ps`, `pgrep` and `kill` stay in the engines.** They behave the same on both OSes with
   `ps -A -ww -o`; only listeners (`lsof` vs `ss`) move to the platform.

## Design self-review (done once, before Phase A)

- *Removed*: a separate `service_state` for the gateway with its own start/stop. Hermes's own
  `hermes gateway` commands start and stop it everywhere; the platform only answers "is it
  running". Also dropped: `open_url` callers beyond `serve --open`, and a platform `kill`.
- *Third OS*: adds `platform/<os>.py`; engines that need a service it can't run get a clear
  "not supported on this machine" error from `service()`, and cards gated by features vanish.
- *New engine*: one file in `hm/` that registers cards, actions and panels, imported by the
  module loader list in `server.py` (one line) or dropped into `modules/` (no edit at all).

## Phase notes

**Phase B (platform layer).** Checked by diffing the full status payload, the process list and
`manager.py status` against main on the same Mac: identical apart from new keys (`features`,
`mac.cpu/os/memory`, `login.supported`, `managed` on process rows). Decisions made on the way:

- `hm/migrate.py` is gone; the one-time Hermes Manager move is `P.migrate()`, because it only
  ever touched macOS paths and the LaunchAgent.
- `paths.py` keeps its names (`STATE_DIR`, `LOGS`, ...) so engine modules didn't change; it now
  reads them from `P.paths`. Mac-only paths (the app bundle, the login plist, Ollama's app
  database) live only in `darwin.py`.
- The Ollama app's SQLite context setting stays, inside `Darwin._ollama_start`. Linux skips it.
- `llama.start` uses `P.spawn(unit, ...)`; on macOS that is the old detached Popen, on Linux it
  will be `systemd-run --user --unit=<unit>` so a Brumesse restart can't take the model down.
- `ps`, `kill` and signal handling stay in the engines (POSIX, same on both); only TCP
  listeners moved, because `lsof` and `ss` print different tables.
- The window hides Stay awake when the status has no `awake`, and shows "not available here"
  for Open at login when the platform says `supported: false`. Fans, GPU limit and Hermes
  desktop actions/cards are registered only when `P.features` has them (`needs=`).

**Phase C (Linux backend).** `hm/platform/linux.py`, `install-linux.sh`, `linux/ollama-helper`.

- Ollama is the system unit its installer creates. Root is needed to start it and to change its
  environment, so the sudo rule allows exactly one root-owned helper with a fixed list of
  `OLLAMA_*` keys and plain values; it writes `ollama.service.d/brumesse.conf` and reloads systemd.
  The alternative (sudo rules for `systemctl` and `tee`) can't validate what gets written.
  Reading needs no root: `systemctl show -p Environment` for the configured environment, the
  journal of the unit's current invocation for the "server config" line.
- `ss` can't name another user's process, so on Linux the ollama user's listener has pid `None`.
  `ollama.listeners` counts such a listener as the managed server; a standalone `ollama serve`
  started by this user still shows its pid and is flagged as foreign, as on the Mac.
- llama-server runs under `systemd-run --user --unit=brumesse-llama --collect`. Under
  brumesse.service a plain detached child would be killed with the service's cgroup on restart.
- The LAN address comes from `ip -j addr`, skipping Tailscale, Docker and bridge interfaces.
  No mDNS name: Ubuntu Server has no Avahi by default, so nothing would answer it.
- `fit_context` asks `P.model_memory_mb()`: on Linux, RAM minus 3 GB for the OS, Brumesse, the
  gateway and Ollama's own process. Same formula result as before on the Mac.
- Hermes's gateway unit is `hermes-gateway.service`, or `hermes-gateway-<profile>` where
  `<profile>` is taken to be the folder name of a non-default `HERMES_HOME`. That folder-name
  rule is an assumption; check it on a machine with a profile.
- Pages can declare `needs: "<feature>"`; the sidebar hides them for a machine whose status
  lists features without it (Fans on Linux). Machines that send no feature list show every page.
- Fixed on the way: the Processes panel didn't recognise `python3 -B manager.py serve` (how the
  unit starts Brumesse) as Brumesse itself, so it would have offered to kill it.

Unverified, because no Linux machine was reachable: every parser against real output (the
fixtures are hand-written to the documented formats; `tests/fixtures/linux/capture.sh` replaces
them), the helper and sudo rule, `install-linux.sh`, systemd-run, journal access, and a reboot.

**Phase D (runner and pairing).** `manager.py runner [on|off]`, `pair`, `pair --new`, `runner_bind`.

- One loop instead of two mechanisms: the server re-syncs the runner with the settings every 15 s.
  That makes `runner on|off` from a terminal (another process) take effect, and it is also the
  Tailscale retry. No IPC, no file watcher, no extra timer.
- `runner_bind` empty means the platform default: `0.0.0.0` on macOS (unchanged for existing
  Macs), `tailscale` on Linux. With `tailscale` and no address, the runner stays off, logs once and
  retries. A socket already bound to the Tailscale address is kept if Tailscale blips; a socket
  opened for any other bind (say `0.0.0.0` before the setting changed) is closed, so it can
  never silently stay on every interface.
- `pair` shows the addresses that match the bind (only the Tailscale address on Linux) and the
  key, creating one if there is none; `pair --new` replaces it and says that linked machines must
  re-link. Printing the key in a terminal is deliberate: it is what you type on the Air.
- Text that can describe any machine says "machine"; Mac-only things (stay awake, fans, the Mac
  window that controls others) still say Mac. The version is 2.4: Linux support and new keys.
- Checked: two local instances on test ports with temporary HOMEs (runner on loopback). The
  configurator linked to the runner from the Devices page, the switcher showed it, `stop:llama`
  and `start:llama` ran on the runner, a system action was refused. Unverified: the same against
  lab-main over Tailscale.
