# Brumesse Linux port: the brief

Saved verbatim from the owner's instructions (2026-12-17) so the run can re-read it. The files it
asks for, `REVIEW.md` and `FINAL_REPORT.md`, are beside it now.

---

the working folder is in documents/brumesse_manager or documents/code/brumesse_manager

You are the lead engineer on Brumesse, my manager for local models (Ollama, llama.cpp, Hermes). Review and land the unfinished work, merge it to main, then port Brumesse to headless Linux with full UI support from my Mac. Keep the architecture clean throughout.

First, save this whole message as docs/LINUX_PORT.md so you can re-read it during the run. Then read README.md and hm/__init__.py. If the code contradicts this plan, trust the code and tell me.

CONTEXT
- Repo: gamercreative/brumesse-manager, on my Mac at ~/Documents/code/brumesse-manager.
- 68b8c75 (Dec 12) is the last commit known to work. Around Dec 13 an overnight Qwen Code run worked on an older roadmap: hygiene, unittest suite and untracking config.json; HMAC pairing and live metrics; plugin auto-discovery; first new modules. Nobody has reviewed it. It may be uncommitted, on a branch, partial or wrong.
- If you can't find that work (for example, you are in a cloud copy of the repo), stop and tell me before changing anything.
- Machines: M5 MacBook Air (has the window), M1 Pro (runs Qwen4 through llama.cpp), HP mini PC "lab-main" (Ubuntu Server, 16 GB RAM, no usable GPU, no screen).
- Target: the same core runs on every machine. lab-main runs headless. The window on the Air draws whichever machine is selected. No separate Linux GUI.

STEP 1: REVIEW THE OLD CHANGES
1. Check git status, branches, stashes and worktrees. Tag the current state "pre-review" and commit uncommitted work to a wip/ branch so nothing is lost. Keep secrets out of that commit.
2. Read the full diff against 68b8c75. Run the app and the tests.
3. Write docs/REVIEW.md. For each change: what it does, whether it works, and keep, fix or drop with the reason. Look for broken macOS behaviour, lost settings or presets, weakened security (token, Host check, pairing key, scopes), secrets in git, tests that only test mocks, dead code and needless abstractions.

STEP 2: FIX AND MERGE
1. Fix or remove what the review says, in small commits. Remove tracked junk: .DS_Store and _to_delete/.
2. When tests pass and the Mac app starts, merge to main, scan for secrets, then push. No force push, no history rewriting.

STEP 3: DECIDE THE DESIGN
1. Compare the phases below with the merged code. Reuse what is already done.
2. Write docs/ARCHITECTURE.md, two pages at most: modules and allowed imports, platform interface, manifest format, security model, and where you disagree with this plan and why.
3. Review your own design once. What can be removed? What breaks when adding a third OS or a new engine? Fix it, then continue without waiting for me.

STEP 4: IMPLEMENT PHASES A TO E
One branch per phase. After each: run the tests, check "Done when", review your own diff, merge to main, push.

Phase A: Safety net
- unittest coverage for config layering, registry scopes, preset validation, runner auth and the status payload.
- Move live settings out of the repo: ~/Library/Application Support/Brumesse/config.json on macOS, ~/.config/brumesse/config.json on Linux. Migrate once, untrack config.json, add config.example.json.
- Done when: tests pass and the Mac app keeps its settings and presets.

Phase B: Platform layer, no behaviour change
- Create hm/platform/ with __init__.py (picks the backend), base.py and darwin.py.
- Interface: machine_name, machine_info, memory, addresses, paths, service(name, verb), service_state(name), autostart(on), open_url(url), features.
- Move Mac-only code out of config.py (scutil), paths.py (~/Library, Homebrew), system.py (sysctl, memory_pressure, pmset, osascript, ipconfig), ollama.py (launchctl, open, osascript, app SQLite database, Ollama.app patterns), hermes.py (launchctl print, desktop app), lifecycle.py and migrate.py (LaunchAgents), processes.py (launchd and .app patterns) and server.py (open).
- Register cards and actions only when the platform has the feature they need.
- Done when: the Mac app works as before, and only hm/platform/, fans.py and smc.py contain Mac-only commands.

Phase C: Linux backend
- linux.py: memory from /proc/meminfo, CPU from /proc/cpuinfo, OS from /etc/os-release, LAN IP from "ip -j addr", Tailscale IP from "tailscale ip -4", state in ~/.local/state/brumesse/.
- Ollama: control it with systemctl and set its environment with a systemd drop-in. Treat "ollama serve" as the managed server, not a foreign one. Read its server config from journalctl. Skip the app SQLite database. Use a narrow sudoers rule for root actions and never store a password.
- Hermes gateway: keep the "hermes gateway" commands. Replace only the launchctl state check with systemctl --user, and confirm the real unit name.
- llama.cpp: restarting Brumesse must not kill the model server. systemd kills the whole cgroup by default, so prefer a separate unit through systemd-run --user.
- fit_context in library.py assumes Mac unified memory. Add a CPU-only budget.
- Hide fans, GPU limit, stay awake and Hermes desktop on Linux.
- install-linux.sh: systemd user service for "manager.py serve", plus a message telling me to run loginctl enable-linger.
- Done when: status on Ubuntu shows correct RAM and CPU with no launchctl warnings, and the service survives a reboot.

Phase D: Headless pairing
- Commands: "runner on|off", "pair" (prints address and key), "pair --new".
- runner_bind setting. Linux default is the Tailscale IP. If Tailscale is down, retry and log it. Never fall back to 0.0.0.0 silently.
- Say "machine" instead of "Mac" in shared text and errors.
- Done when: lab-main appears in the Air's device switcher and its engines start and stop from there.

Phase E: Dynamic UI
- GET /api/manifest, allowed remotely: api version, os, features and pages. Each page lists panels with type, title, source and actions.
- Modules register panels in registry.py, the way they register cards.
- Generic renderers in ui/js/panels/: meter, stats, cards, table, form, log, actions.
- Build the sidebar from the selected machine's manifest and rebuild it on switch.
- Convert Overview and Settings first. The machine sends the Settings schema. For a linked machine, show Settings read-only for now.
- Keep llama.cpp, Models and Benchmark as custom pages; the manifest only shows or hides them.
- A machine without a manifest gets today's fixed pages. An unknown panel type shows "update Brumesse".
- Escape every string and accept only known panel types and icon names.
- Done when: switching Air, Pro and lab-main changes the pages without a reload, and a new Python module can add a table panel with no new JavaScript.

STOP AFTER PHASE E. Don't start these, but leave room for them: per-device keys with an admin scope and HMAC-signed requests with replay protection; then server modules for systemd services, Docker, disks and backups.

ARCHITECTURE RULES
- Dependencies point one way: platform, engines, lifecycle and remote, server, UI. No circular imports.
- No "if linux" checks outside hm/platform/. Ask the platform which features it has.
- One module, one job. Adding an engine or panel means adding a file, not editing five.
- Linked machines send data, never HTML or JavaScript.
- Standard library only, Python 3.9+, plain JS, no build step.
- Prefer deleting code to adding it. No abstraction without two real users.
- Match the existing style: short docstrings that explain why, plain user-facing text.
- Errors say what failed and what to do next. Never swallow one silently.

TESTING
- Mock util.run in unit tests, using real captured command output as fixtures.
- macOS: start the app and check Overview, llama.cpp, Models, Devices and Settings.
- Linux: test on lab-main over SSH if reachable, otherwise in an Ubuntu VM with systemd. If you have neither, finish the code and list exactly what is unverified. Never claim a check you didn't run.

SAFETY
- Don't stop or restart the live llama-server, Ollama or Hermes gateway without asking. Test on other ports with a temporary HOME.
- Back up the live config.json and the Brumesse state folder before migrating them.
- Ask before using sudo, deleting anything outside the repo, or changing pairing keys.
- For everything else, decide, write the reason in docs/ARCHITECTURE.md and keep going.

FINAL REPORT, ONE PAGE
What you kept, fixed and dropped from the old work; what now works on Linux; what is unverified; the commands to install on lab-main and pair it with the Air; and the three weakest points in the code.

Start with Step 1.
