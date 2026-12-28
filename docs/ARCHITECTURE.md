# Brumesse architecture

One core runs on every machine (macOS and Linux). Each machine serves its own data; the window
on the Air draws whichever machine is selected. Standard library only, Python 3.9+, plain JS.

## Layers and allowed imports

Imports point down only. A module may import anything in a lower layer, never a higher one.

| Layer | Modules | Job |
|---|---|---|
| 0 base | `util` | run commands, HTTP, JSON files |
| 1 platform | `platform/` (`base`, `darwin`, `linux`) | everything that differs per OS |
| 2 plumbing | `paths`, `config`, `jobs`, `registry`, `secure`, `supervise` | file locations, settings layers, actions/cards/panels, TLS for links, which services you asked for |
| 3 engines | `system`, `gguf`, `ollama`, `llama`, `hermes`, `fans`/`smc` (Mac), `sensors` | one module per thing Brumesse runs |
| 4 rules | `engines`, `library`, `lifecycle`, `remote`, `clients`, `processes`, `bench`, `chat_store`, `chat_proc`, `chat_git`, `chat_agents`, `chat_worker`, `watchdog`, `health_store`, `alerts`, `rules`, `health`, `agents`, `logbook_store`, `logbook`, `reports`, `logbook_page` | built on the engines |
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
| `service_failed(name)` | of a service that is down: `True` it crashed, `False` it was stopped cleanly, `None` the OS is still restarting it or doesn't say |
| `temperatures()` | `[{group, c}]` from the OS (Linux: `/sys/class/hwmon`; Macs use `fans`/`smc`) |
| `notify(title, text)` | a notification, when `notify` is in `features` |
| `service_env(name, keys)` / `set_service_env(name, env, log)` | environment the service starts with (launchctl / systemd drop-in) |
| `read_log(source, lines)`, `service_log_find(name, needle)` | text of a log that may live in a file or in the journal; the first line of a service's log containing `needle` |
| `spawn(unit, argv, log_path)` | start a detached server that survives a Brumesse restart; returns its pid |
| `processes()`, `command_of(pid)`, `listeners(port, pids)` | ps rows; TCP listeners `{pid, name, family, address}` (pid `None` when the OS won't say) |
| `process_kinds` | extra command patterns (Ollama.app, Hermes.app) for the Processes panel |
| `autostart(on)`, `autostart_state()` | open at login (LaunchAgent) or enable the systemd user service |
| `came_back()` | was this process started by the OS because the one before it crashed (systemd) |
| `app_pid()`, `open_app()` | the window's own app: its pid, and opening it in the menu bar (macOS) |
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
  when git already deleted that, from the last committed copy in git history if it names this
  machine. `settings_lock()` is held from reading the settings to saving them.
- State (devices and links, the runner's certificate, llama state, benchmarks): `~/Library/Application Support/Brumesse/`
  and `~/.local/state/brumesse/`. Logs: `~/Library/Logs`, `~/.local/state/brumesse/logs`.

## Manifest (Phase E)

`GET /api/manifest` (allowed remotely, data only):

```json
{"api": 1, "os": "linux", "machine": "lab-main", "version": "2.5", "features": ["autostart"],
 "pages": [{"id": "overview", "title": "Overview", "icon": "grid", "scope": "target", "order": 10,
            "custom": false,
            "panels": [{"id": "memory", "type": "meter", "title": "Memory", "refresh": 2,
                        "source": "/api/panel?id=memory", "actions": []}]},
           {"id": "llama", "title": "llama.cpp", "icon": "chip", "scope": "target", "order": 20,
            "custom": true, "panels": []}]}
```

- **Registering.** `registry.page(id, title, icon, order, scope, custom, needs)` adds a sidebar
  entry; `@registry.panel(page, id, type, title, order, refresh=, remote=, save=, needs=)` on a
  function `data(settings, remote) -> dict` adds a panel. `GET /api/panel?id=<id>` serves the
  data (`null` hides the panel for now). Ids are lowercase `[a-z0-9_-]`, checked when registered.
- **Types**: `meter`, `stats`, `cards`, `table`, `form`, `log`, `actions`, `chart`
  (`registry.PANEL_TYPES`; each has one renderer in `ui/js/panels/`, data shapes at the top of
  each file). A panel's buttons name actions (`{"action": "stop:llama"}`), actions with an
  argument (`{"do": "proc:kill", "arg": "4242"}`) or pages (`{"page": "settings"}`); the
  window enables an action button only if the machine lists it in `caps`.
- **Forms** save through `POST /api/form` → the panel's `save(values)`, which checks its own
  fields (an allow-list with types and ranges). The route is local-only, so a linked machine's
  forms are read-only: Settings shows its values and says where to change them.
- **What the window does**: builds the sidebar from the controlled machine's manifest plus this
  machine's local pages (Clients, Devices); rebuilds it on every switch, without a reload;
  refetches a machine's manifest on switch and when its version changes; waits at most 1.5 s
  for it, so an offline machine never freezes the switch. It escapes every string, only draws
  the eight types, only draws icons from `ICONS` in `core.js` (anything else becomes a cube),
  and drops pages whose id doesn't pass the same check as the server's. An unknown panel type
  or custom page shows "needs a newer Brumesse in this window". A machine without a manifest
  (2.4 and older) gets the fixed pages it always had, and Settings stays this machine's.
- **Custom pages** (JS in `ui/js/pages/`): llama.cpp, Models, Benchmark as asked; also Fans
  (live sliders and a curve), Logs (tabs that follow the end of the file), Clients and Devices
  (this machine only: copying keys and config snippets). They appear or disappear through the
  manifest. Overview and Settings are panels; `modules/storage` adds a page with no JS.

## Security model

- **Window server**: 127.0.0.1 only, Host header allow-list (stops DNS rebinding), a per-run
  token on every `/api/` call. Only `/` and `/ui/` are served without it.
- **Runner** (off by default): TLS only, with a self-signed certificate whose fingerprint the
  pairing code carries and the configurator checks before it sends a request. Every request is
  HMAC-SHA256 signed with the device's own key (device id, method, path with query, timestamp,
  nonce, body hash); 60 s window; a nonce is remembered only after a valid signature. Keys live in
  the state folder (0600), never in settings, never in the page. See `docs/adr/0001-links.md`.
- **Rights**: routes are local-only unless marked `remote_ok`. `_Base.dispatch` then checks the
  device's rights: `chat` for `/api/chat*`, `engine` for any other POST, `view` for any other GET.
  A new route gets this without asking. Actions are `engine` (a device with that right may run
  them) or `system` (only on the machine itself).
- **Bind**: `runner_bind` = `tailscale` (Linux default), `lan` (this machine's address on the
  local network; works since 2.5.1), `0.0.0.0` or an address. If the wanted address is missing
  (Tailscale down, no network yet), the runner retries every 15 s and says so. It follows an
  address that changes, and never falls back to 0.0.0.0 by itself.
- **Chat** (off by default): every chat route goes through one guard. A linked machine gets in
  only while `chat_remote` is on, and Full mode is a third switch. Text from agents is shown as
  text, never as HTML.
- **Qwen Code** works in a worktree of its own (`<state>/chat-worktrees/<chat id>`). What an agent wrote is
  not trusted: Git gets the repository by name (`--git-dir`), never through the `.git` file in that
  folder, and runs no hooks. Outside Full mode a turn is refused once the chat changed the files that
  tell Qwen Code which programs to start (`.qwen/settings.json` and the like). `API_SERVER_KEY`,
  `GH_TOKEN` and `GITHUB_TOKEN` are not in the environment of the agent or of the repo's check. Both
  still run as the user Brumesse runs as, so the check and Full mode can reach whatever that user can.
  Folders of this machine are taken out of every text before it is stored. Nothing in Brumesse merges.
- **Root on Linux**: `install-linux.sh` installs a root-owned helper that writes only
  whitelisted `OLLAMA_*` values into Ollama's drop-in, and a sudoers rule that allows exactly
  that helper and `systemctl start|stop|restart ollama`. No password is ever stored.
- **Linked machines send data, never HTML or JavaScript.**
- **Window to Mac app**: one message handler, `brumesse`, takes `{badge, notes: [{title, text}]}` from the
  main frame on 127.0.0.1 and shows a count and notifications as plain text. It can't do anything else.
- `chat_turns` (id, chat, title and status of recent turns) is in the status payload only under the same
  switches as the chat routes: `chat_enabled`, and `chat_remote` for a linked machine.

## Health (watchdog, history, alerts, rules)

- **Two loops.** `watchdog.tick()` every 10 s and `health.tick()` every 30 s, each in its own thread,
  so a slow sensor never delays a restart. All restarts go through `JOB`, like a button: one at a time,
  visible in the activity panel. While a job runs the watchdog looks at nothing.
- **Wanted, not running.** A service is watched from the moment Brumesse started it (`want`) until you
  stop it. A clean stop outside Brumesse counts as yours: `P.service_failed()` tells it from a crash.
- **Silence, not slowness.** Any HTTP answer means alive; 503 (loading) and a growing llama log mean
  busy. Only no answer at all, 6 looks in a row (gateway: 12), is a hang. The gateway is judged only
  after its optional API server answered once from the same process.
- **Giving up.** 3 restarts without 10 healthy minutes in between. "3 in 10 minutes" would never be
  reached by a big model that needs minutes to load each time.
- **Alerts** have a key: one problem is one alert and one notification. A limit has a margin on the
  way back, so a value that hovers around it doesn't alert twice.
- **Rules** are data: a condition and an action from fixed lists in `rules.py`. A linked machine can
  see them and can dismiss alerts, but can't add or change a rule.

## Agents (`hm/agents.py`)

- **A third loop**, every 30 s in its own thread, because a linked machine that is off takes seconds to fail.
  It only looks and alerts. It never restarts a model or ends a job.
- **Which model:** read from the agent's own settings, so the panel shows what the agent really uses. Only an
  address on this machine or the local network is asked. A company's API never is.
- **No model:** an alert after 3 minutes of silence, while the agent is up or has a job. Not for an engine
  that you stopped here, or that the watchdog already gave up on.
- **Maybe stuck:** a running chat job without an event for `alert_job_minutes` (20). Waiting for your answer
  doesn't count.
- **Linked machines:** their open alerts are repeated here under `link:<link>:<id>` and end when they end
  there. Such copies are never sent on, or two machines linked both ways would repeat them forever.
- Neither the panel nor these alerts hold a chat title: a device without the chat right sees them too.

## Where I disagree with the plan, and other decisions

1. **HMAC is already done.** The plan lists HMAC signing as future work; the overnight run
   built it and the review fixed it. It stays: the key no longer crosses Wi-Fi in the clear.
   Per-device keys and rights came in 2.7 (`docs/adr/0001-links.md`); an admin scope is still future work.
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

**Phase E (manifest and panels).** The sidebar comes from the controlled machine.

- The panel URL is `/api/panel?id=<id>`, not `/api/panel/<id>`: routes are exact matches and a
  path parameter would be the router's only one. The query is part of the signed path, so a
  linked machine's panel requests are signed like any other.
- Overview panels are built from the status payload. `status.recent()` reuses the last payload
  for 3 s, so six panels and the 2 s status poll cost one status computation, not seven.
- The process list became a table panel; Stop and Force kill are the `proc:stop` and
  `proc:kill` actions (system scope, `pid` argument checked as digits, the pid must still be a
  related process). `/api/processes` and `/api/kill` are gone.
- Settings is a form panel with its own checks: a POST can only change the form's fields, with
  their types and ranges. Login on/off moved to its own panel; its wording comes from the
  platform (`autostart_state()["hint"]`), so no `if linux` outside `hm/platform/`.
- The old `overview.js` stays only for linked machines before 2.5; its local-only parts are gone.
  `settings.js` is deleted. Version 2.5.
- Fixed on the way: a status reply that arrived after a switch could overwrite the new machine's
  status (the subtitle then blamed the wrong machine); pages that refresh after a slow request
  could touch a page that was already closed; action arguments were checked with `match`, which
  let a trailing newline through.
- Left room for: per-device keys and an admin scope (`manifest(remote, ...)` and `allowed(name,
  remote)` are the two places a scope would replace the boolean); systemd, Docker, disk and backup
  modules (a package under `modules/` with a page, panels and actions, like `modules/storage`).
- Checked: unit tests (manifest shape, remote filtering, ids, form checks, a failing panel, the
  storage module and that no JS names it), signed HTTP through a link, and in a browser with two
  instances: switching changes the sidebar without a reload (a runner without fans and GPU limit
  drops the Fans page and the GPU stat), Settings is read-only for the linked machine, a runner
  without a manifest gets the fixed pages, a "future" runner gets update notes, and a runner that
  sends HTML in every field gets it shown as text with nothing run.

## Files

Python standard library only (macOS's `/usr/bin/python3` is enough), a plain HTML/CSS/JS window,
and a small Swift app around it.

```
manager.py            entry point (terminal and the app)
config.example.json   what config.json looks like; your settings live outside the repo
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
  comeback.py         Brumesse herself after a crash: opens the Mac app again, and what a restarted server says
  health.py sensors.py  the Health page and its loop; temperatures of any machine
  health_store.py alerts.py rules.py  a week of readings (SQLite), alerts, "when this, do that"
  agents.py           the agents: their model, their jobs, and the alerts about them
  logbook_store.py logbook.py  the logs as patterns, counts and events (SQLite), and what deserves a report
  reports.py logbook_page.py  a local model that explains them, without tools; the Logbook page
  remote.py           runner (answers linked machines) and links (the Macs this one controls)
  clients.py          endpoints and client setup (Qwen Code, Hermes)
  chat_store.py chat_worker.py chat_agents.py  chats and turns (SQLite), the queue, the agents
  chat_git.py chat_proc.py  the branches and folders of chats; running programs for them
  status.py server.py the status payload and the HTTP API
ui/
  index.html style.css  the window and its design (docs/DESIGN.md)
  fonts/                the two typefaces and their licences
  js/core.js js/main.js shared helpers, the sidebar, polling, the device switch
  js/pages/*.js         the custom pages (llama.cpp, Models, Chat, Benchmark, Fans, Clients, Devices, Logs)
  js/lib/*.js           logic without a browser: code blocks, search, notifications
  js/panels/*.js        the generic panels other pages are made of (meter, table, form, ...)
modules/              drop-in packages that add cards, actions and pages without touching hm/ or ui/
app/main.swift        the macOS window and the sign in the menu bar; build-app.sh builds it
app/icon.png          the app icon. app/make_icon.py makes the two below from it
app/MenuIcon*.png     her shape for the menu bar: an outline, and full when something waits for you
ui/brand.png          the sidebar's copy of the icon
install-linux.sh      the systemd user service on Linux; linux/ollama-helper is its root helper
```

The window's server listens on 127.0.0.1 only, checks the Host header and needs a per-run token,
so other web pages can't drive it.
