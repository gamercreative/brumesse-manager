"""Terminal commands (same engine as the window)."""
import sys

from . import chat_agents, chat_git, chat_store, jobs, llama, paths, processes, registry, server  # noqa: F401  (server registers everything)
from .config import settings, settings_lock, update_settings
from .status import status
from .util import run as run_cmd

USAGE = """Brumesse: run and watch the local model stack on this machine.

  manager.py status                    what is running, memory, settings drift
  manager.py up | down                 start / stop everything in start_all
  manager.py start|stop|restart X      X = ollama, model, llama, gateway, desktop
  manager.py bench llama               time the running llama.cpp server
  manager.py llama-cmd [PRESET]        print the llama-server command a preset runs
  manager.py use PRESET                start llama.cpp with a preset (and make it the default)
  manager.py health                    temperatures, watched services, open alerts and rules
  manager.py logbook [on|off]          what the logs say, and let a local model explain it (on|off)
  manager.py awake on|off              Mac: keep it running with the lid closed (asks for password)
  manager.py fans                      Mac: fan speeds and temperatures
  manager.py fans auto|PERCENT         Mac: fans back to macOS, or a fixed share of their range (asks for password)
  manager.py bench MODEL... [--full]   benchmark llama.cpp presets and Ollama models (see the Benchmark page)
  manager.py login on|off              start Brumesse when you log in (Mac) or at boot (Linux, with linger)
  manager.py runner [on|off]           let linked machines control this one (shows where it listens)
  manager.py pair NAME [--may RIGHTS]  let a device control this machine: prints its address and pairing code, once
                                       (RIGHTS: view, engine, chat, separated by commas; default view,engine)
  manager.py devices                   the devices that may control this machine, and their rights
  manager.py devices may NAME RIGHTS   change what one may do
  manager.py devices revoke NAME       shut one out; the others stay linked
  manager.py ps                        related processes
  manager.py kill PID [--force]        stop one of them (PID from `ps`)
  manager.py apply                     push settings to Hermes config + Ollama
  manager.py actions                   list every action and who may run it
  manager.py chat ...                  manage chat queue, repos, and turns
  manager.py serve [--port N] [--open] web UI and runner (used by Brumesse.app and brumesse.service)
"""


def print_status():
    st = status()
    m = st["memory"]
    print("Machine: %s   RAM %d GB   free %s%%   swap %s MB" % (
        st["machine"], m["total_mb"] // 1024, m["free_percent"], m["swap_used_mb"]))
    for c in st["cards"]:
        print("  %-15s %s  %s" % (c["label"], "●" if c["running"] else "○", c["detail"]))
    a = st["awake"]  # None where the machine has no stay-awake mode
    if a:
        print("  %-15s %s  %s" % ("stay awake", "●" if a["on"] else "○", "on with lid closed" if a["on"] else "normal sleep"))
    ll = st["llama"]
    if ll["running"]:
        print("llama.cpp: %s%s" % (ll["local_url"], "   network: %s" % ll["lan_url"] if ll.get("lan_url") else ""))
        if ll.get("differs"):
            print("Note: llama.cpp runs a different command than preset %s; restart it to apply." % ll["preset"])
    f = st["foreign_ollama"]
    if f and f["takes_api"]:
        print("WARNING: " + f["message"])
    if st["engine_conflict"]:
        print("WARNING: " + st["engine_conflict"])
    if st["drift"]:
        print("Not in sync with your settings:")
        for d in st["drift"]:
            print("  [%s] %s: have %s, want %s" % (d["where"], d["key"], d["have"], d["want"]))


def print_health():
    from . import agents, alerts, rules, sensors, supervise
    s, t = settings(), sensors.read()
    for g in t["groups"]:
        print("%-16s %3.0f °C hottest, %3.0f °C average" % (g["name"], g["max"], g["avg"]))
    if t["error"]:
        print(t["error"])
    for key, label, st in (("llama", "llama.cpp", llama.load_state()), ("ollama", "Ollama", supervise.load("ollama")),
                           ("gateway", "Hermes gateway", supervise.load("gateway"))):
        print("%-16s %s" % (label, "watchdog is off" if not s.get("watchdog") else "watchdog gave up" if st.get("gave_up")
                            else "watched" if st.get("want") else "not watched: not started from Brumesse"))
    for a in agents.look(s, fresh=True):
        print("%-16s %s" % (a["label"], agents.text(a)))
    for a in alerts.active():
        print("ALERT: %s. %s" % (a["title"], a["text"]))
    for r in rules.load(s):
        print("Rule%s: %s" % ("" if r["on"] else " (off)", rules.text(r)))


def logbook_cmd(argv):
    from . import logbook, logbook_page, logbook_store, reports
    if len(argv) == 2 and argv[1] in ("on", "off"):
        on = argv[1] == "on"
        update_settings(reports_enabled=on, **({"logbook_enabled": True} if on else {}))
        print("Reports by a local model: %s. A running Brumesse follows within a minute." % argv[1])
        return 0
    if len(argv) != 1:
        print("Usage: manager.py logbook [on|off]", file=sys.stderr)
        return 2
    s, names = settings(), logbook.sources()
    print("Logbook: %s   reports by a local model: %s   trial: %s" % (
        "on" if s.get("logbook_enabled") else "off", "on" if s.get("reports_enabled") else "off",
        logbook_page.trial(logbook_store.score())[0]))
    for name, r in sorted(logbook_store.totals(names).items()):
        print("  %-15s %d lines, %d patterns" % (name, r["lines"], r["patterns"]))
    for r in logbook_store.reports(names + ["all"], 10):
        print("#%d %s [%s] %s%s" % (r["id"], logbook_page.KINDS[r["kind"]], r["category"] or "-",
                                    r["cause"] or r["example"] or "", " (%s)" % r["verdict"] if r["verdict"] else ""))
        if r["suggestion"]:
            print("    " + reports.SUGGESTIONS.get(r["suggestion"], ""))
    return 0


def _run(key, arg=None):
    a = registry.ACTIONS.get(key)
    if not a:
        print("Unknown command. Try --help.", file=sys.stderr)
        return 2
    jobs.CLI_ECHO = True
    jobs.JOB.start(key, (lambda log: a.fn(log, arg)) if a.arg else a.fn)
    ok = jobs.JOB.wait()
    print()
    print_status()
    return 0 if ok else 1


def _listening(host, port):
    """Is something answering on host:port? (The runner lives in the server process, not here.)"""
    import socket
    try:
        socket.create_connection(("127.0.0.1" if host in ("0.0.0.0", "::") else host, port), timeout=1).close()
        return True
    except OSError:
        return False


def runner_cmd(argv):
    from . import remote
    s = settings()
    if len(argv) == 2 and argv[1] in ("on", "off"):
        s = update_settings(runner_enabled=argv[1] == "on")
        print("Runner %s. A running Brumesse follows within %d seconds." % (argv[1], server.RUNNER_SYNC_EVERY))
    elif len(argv) != 1:
        print("Usage: manager.py runner [on|off]", file=sys.stderr)
        return 2
    port, bind = int(s.get("runner_port") or 8766), remote.runner_bind(s)
    host, why = remote.bind_host(s)
    if not s.get("runner_enabled"):
        print("Runner: off (turn on with: manager.py runner on). Would listen on %s:%d." % (bind, port))
    elif host is None:
        print("Runner: on, but not listening: %s. Brumesse keeps retrying." % why)
    else:
        print("Runner: on, %s on %s:%d%s." % ("listening" if _listening(host, port) else "not answering yet", host, port,
                                            " (runner_bind %s)" % bind if bind != host else ""))
    return 0


def _rights(text):
    return [r.strip() for r in text.split(",") if r.strip()]


def pair_cmd(argv):
    from . import remote, system
    from .config import machine_name
    args, may = argv[1:], list(remote.DEFAULT_RIGHTS)
    if "--may" in args:
        i = args.index("--may")
        if i + 1 >= len(args):
            args = []
        else:
            may = _rights(args[i + 1])
            args = args[:i] + args[i + 2:]
    if not args or any(a.startswith("-") for a in args):
        print("Usage: manager.py pair NAME [--may view,engine,chat]     NAME is the device that will control this one, "
              "for example Air", file=sys.stderr)
        return 2
    s = settings()
    try:
        device, code = remote.add_device(" ".join(args), may)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1
    port, bind = int(s.get("runner_port") or 8766), remote.runner_bind(s)
    host, why = remote.bind_host(s)
    if bind in ("0.0.0.0", "::"):
        hosts = [(a["host"], a["kind"]) for a in system.addresses()]
    elif host:
        hosts = [(host, {"tailscale": "Tailscale", "lan": "Wi-Fi / LAN"}.get(bind, "runner_bind"))]
    else:
        hosts = []
    print("On %s: open Brumesse, Devices, Control another machine, and enter" % device["name"])
    for h, kind in hosts:
        print("  Address       %s:%d   (%s)" % (h, port, kind))
    if not hosts:
        print("  Address       none yet: %s" % (why or "no network address found"))
    print("  Pairing code  %s" % code)
    print("\nIt may then use %s on %s. The code works like a password and isn't shown again;" % (
        ", ".join(device["may"]), machine_name()))
    print("if it gets lost: manager.py devices revoke %s, then pair again." % device["name"])
    if not s.get("runner_enabled"):
        print("\nThe runner is off. Turn it on first: manager.py runner on")
    return 0


def devices_cmd(argv):
    from . import remote
    args, listed = argv[1:], remote.devices()
    if not args:
        for d in listed:
            print("%-9s %-24s %-18s %s" % (d["id"], d["name"], ",".join(d["may"]),
                                           "added %s" % d["added"] if d["added"] else "linked before 2.7, one shared key"))
        if not listed:
            print("No device may control this machine. Add one with: manager.py pair NAME")
        return 0
    if (args[0], len(args) >= 2) == ("revoke", True):
        name, may = " ".join(args[1:]), None
    elif args[0] == "may" and len(args) >= 3:
        name, may = " ".join(args[1:-1]), _rights(args[-1])
    else:
        print("Usage: manager.py devices [may NAME view,engine,chat | revoke NAME]", file=sys.stderr)
        return 2
    d = next((d for d in listed if name.lower() in (d["id"], d["name"].lower())), None)
    if not d:
        print("No device called %s. See: manager.py devices" % name, file=sys.stderr)
        return 1
    try:
        if may is None:
            remote.revoke_device(d["id"])
            print("%s can't control this machine any more." % d["name"])
        else:
            remote.set_rights(d["id"], may)
            print("%s may now use: %s" % (d["name"], ", ".join(remote.check_rights(may))))
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def _chat_repo_add(args):
    import os
    import re
    import shlex
    if len(args) < 2:
        print("Usage: manager.py chat repo add NAME PATH [--base BRANCH] [--check \"COMMAND\"]",
              file=sys.stderr)
        return 2
    name, raw_path = args[0], args[1]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        print("Invalid repo name %r: use letters, digits, ., _, -" % name, file=sys.stderr)
        return 2
    base, check_cmd = "main", []
    i = 2
    while i < len(args):
        flag = args[i]
        if flag == "--base" and i + 1 < len(args):
            base = args[i + 1].strip() or "main"
            i += 2
        elif flag == "--check" and i + 1 < len(args):
            try:
                check_cmd = shlex.split(args[i + 1])
            except ValueError as e:
                print("Invalid --check command: %s" % e, file=sys.stderr)
                return 2
            if not check_cmd:
                print("--check command cannot be empty", file=sys.stderr)
                return 2
            i += 2
        else:
            print("Unknown or incomplete option: %s" % flag, file=sys.stderr)
            return 2
    if not chat_git.valid_branch(base):
        print("Invalid base branch: %r" % base, file=sys.stderr)
        return 2
    full_path = os.path.abspath(os.path.expanduser(raw_path))
    if not os.path.isdir(full_path):
        print("Not a directory: %s" % full_path, file=sys.stderr)
        return 1
    code, out = run_cmd(["git", "-C", full_path, "rev-parse", "--git-dir"], timeout=10)
    if code != 0:
        print("Not a Git repository (%s): %s" % (full_path, out or "git rev-parse failed"), file=sys.stderr)
        return 1
    with settings_lock():
        repos = dict(settings().get("chat_repos") or {})
        repos[name] = {"path": full_path, "base": base, "check": check_cmd}
        update_settings(chat_repos=repos)
    print("Repo %s added (%s, base %s)." % (name, full_path, base))
    if check_cmd:
        print("Check command allowed to run: %r" % check_cmd)
    return 0


def _chat_send(args):
    s = settings()
    agent, repo, mode = "", None, ""  # no mode: the agent's default
    parts = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--agent" and i + 1 < len(args):
            agent = args[i + 1]
            i += 2
        elif a == "--repo" and i + 1 < len(args):
            repo = args[i + 1]
            i += 2
        elif a == "--mode" and i + 1 < len(args):
            mode = args[i + 1]
            i += 2
        elif a.startswith("--"):
            print("Unknown or incomplete option: %s" % a, file=sys.stderr)
            return 2
        else:
            parts.append(a)
            i += 1
    text = " ".join(parts).strip()
    if not agent or not text:
        print("Usage: manager.py chat send --agent A [--repo R] [--mode M] TEXT", file=sys.stderr)
        return 2
    try:
        agent, repo, mode = chat_agents.validate_new_chat(s, agent, repo, mode)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    chat = chat_store.create_chat(agent, repo, mode)
    turn = chat_store.add_turn(chat["id"], text, key=chat_store.new_id(), client="cli")
    print("Chat %s   Turn %s   status %s" % (chat["id"], turn["id"], turn["status"]))
    return 0


def _chat_export(args):
    import json
    import time
    since = 0.0
    if len(args) == 2 and args[0] == "--since":
        try:
            since = time.mktime(time.strptime(args[1], "%Y-%m-%d"))  # midnight here, not in UTC
        except (ValueError, OverflowError):
            print("--since needs a date such as 2026-12-22", file=sys.stderr)
            return 2
    elif args:
        print("Usage: manager.py chat export [--since YYYY-MM-DD]", file=sys.stderr)
        return 2

    def iso(t):
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t)) if t else None
    for turn in chat_store.export_turns(since):
        turn.update(created=iso(turn["created"]), finished=iso(turn["finished"]))
        print(json.dumps(turn))
    return 0


def _chat_worktrees():
    """The folders where agents work, and how much room they take. Discarding a chat removes its folder."""
    rows = chat_git.folder_sizes()
    if not rows:
        print("No chat folders.")
        return 0
    for cid, size in rows:
        chat = chat_store.get_chat(cid) or {}
        print("%s  %8.1f MB  %-12s  %-9s  %s" % (cid, size / 1e6, chat.get("repo") or "-", chat.get("state") or "unknown",
                                                chat.get("title") or "(no messages)"))
    print("%d folders, %.1f MB, in %s" % (len(rows), sum(size for _, size in rows) / 1e6, paths.CHAT_WORKTREES))
    return 0


def chat_cmd(argv):
    import json
    args = argv[1:]
    if not args:
        s = settings()
        q = chat_store.queue_snapshot()
        print("Chat: %s   Remote: %s   Full mode: %s" % (
            "on" if s.get("chat_enabled") else "off",
            "on" if s.get("chat_remote") else "off",
            "on" if s.get("chat_allow_full") else "off",
        ))
        repos = s.get("chat_repos") or {}
        if repos:
            print("Repos:")
            for name, info in sorted(repos.items()):
                info = info or {}
                chk = "   check: %r" % info["check"] if info.get("check") else ""
                print("  %-16s base %-10s %s%s" % (name, info.get("base") or "main", info.get("path") or "", chk))
        else:
            print("Repos: none")
        running = q["running"]["turn_id"] if q["running"] else "idle"
        print("Queue: %s   queued: %d" % (running, len(q["queued"])))
        return 0
    sub = args[0]
    if len(args) == 1 and sub in ("on", "off"):
        update_settings(chat_enabled=(sub == "on"))
        print("Chat %s." % sub)
        return 0
    if sub == "remote" and len(args) == 2 and args[1] in ("on", "off"):
        update_settings(chat_remote=(args[1] == "on"))
        print("Remote chat %s." % args[1])
        return 0
    if sub == "full" and len(args) == 2 and args[1] in ("on", "off"):
        update_settings(chat_allow_full=(args[1] == "on"))
        print("Full mode %s.%s" % (args[1], " In Full mode an agent runs any command without asking, as your user."
                                   if args[1] == "on" else ""))
        return 0
    if sub == "worktrees" and len(args) == 1:
        return _chat_worktrees()
    if sub == "repo" and len(args) >= 2 and args[1] == "add":
        return _chat_repo_add(args[2:])
    if sub == "repo" and len(args) == 3 and args[1] == "remove":
        with settings_lock():
            repos = dict(settings().get("chat_repos") or {})
            if args[2] not in repos:
                print("Unknown repo: %s" % args[2], file=sys.stderr)
                return 1
            repos.pop(args[2])
            update_settings(chat_repos=repos)
        print("Repo %s removed." % args[2])
        return 0
    if sub == "list":
        chats = chat_store.list_chats()
        if "--json" in args[1:]:
            print(json.dumps(chats, indent=2))
            return 0
        if not chats:
            print("No chats.")
            return 0
        for c in chats:
            pos = " (#%d in queue)" % c["queue_pos"] if c.get("queue_pos") else ""
            print("%s  %-7s  %-12s  %-4s  %-16s  %s%s" % (
                c["id"], c["agent"], c["repo"] or "-", c["mode"] or "-", c["status"] or "empty",
                c["title"] or "(no messages)", pos,
            ))
        return 0
    if sub == "send":
        return _chat_send(args[1:])
    if sub == "export":
        return _chat_export(args[1:])
    if sub == "show" and len(args) == 2:
        chat = chat_store.get_chat(args[1])
        if chat is None:
            print("No such chat: %s" % args[1], file=sys.stderr)
            return 1
        print("Chat %s   agent=%s   repo=%s   mode=%s   state=%s" % (
            chat["id"], chat["agent"], chat["repo"] or "-", chat["mode"] or "-", chat["state"],
        ))
        for t in chat_store.list_turns(chat["id"]):
            print("\n[%s] turn %s: %s" % (t["status"], t["id"], t["prompt"]))
            if t.get("answer"):
                print("Answer: %s" % t["answer"])
            if t.get("error"):
                print("Error: %s" % t["error"])
        events = chat_store.list_events(chat["id"], after=0, limit=500)
        if events:
            print("\nEvents (%d):" % len(events))
            for ev in events:
                print("  #%d [%s] %s" % (ev["seq"], ev["kind"], ev["text"]))
        return 0
    print("Usage: manager.py chat [on|off | remote on|off | full on|off | repo add|remove ... | worktrees | list [--json] |"
          " send ... | show ID | export [--since DATE]]",
          file=sys.stderr)
    return 2


def main(argv):
    if argv and argv[0] == "fan-set":  # runs as root from the password prompt: touch nothing else
        from . import fans
        return fans.cli_fan_set(argv[1:])
    from .platform import P
    try:
        P.migrate()
    except OSError as e:  # never block the manager over a one-time move
        print("Note: couldn't move old settings into place: %s" % e, file=sys.stderr)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    cmd = argv[0]
    if cmd == "status":
        print_status()
        return 0
    if cmd == "health":
        print_health()
        return 0
    if cmd == "logbook":
        return logbook_cmd(argv)
    if cmd == "runner":
        return runner_cmd(argv)
    if cmd == "pair":
        return pair_cmd(argv)
    if cmd == "devices":
        return devices_cmd(argv)
    if cmd == "chat":
        return chat_cmd(argv)
    if cmd == "serve":
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8765
        app = int(argv[argv.index("--app") + 1]) if "--app" in argv else None
        server.serve(port, "--open" in argv, app_pid=app, again="--again" in argv or P.came_back())
        return 0
    if cmd == "ps":
        for u in processes.list_units():
            flags = (" [answers Hermes]" if u["serves_hermes"] else "") + (" [protected]" if u["protected"] else "")
            print("%-7d %-34s up %-11s %5d MB  %s%s" % (u["id"], u["title"][:34], u["uptime"], u["mem_mb"],
                                                      ",".join(u["ports"]) or "-", flags))
            for m in u["members"][1:]:
                print("        └ %-6d %s" % (m["pid"], m["label"]))
            for n in u["notes"]:
                print("          %s" % n)
        return 0
    if cmd == "kill" and len(argv) >= 2 and argv[1].isdigit():
        jobs.CLI_ECHO = True
        uid, force = int(argv[1]), "--force" in argv
        jobs.JOB.start("kill", lambda log: processes.stop_unit(log, uid, force))
        return 0 if jobs.JOB.wait() else 1
    if cmd == "llama-cmd":
        s = settings()
        name, p = llama.get_preset(s, argv[1] if len(argv) > 1 else None)
        if not name:
            print("No llama.cpp presets yet.", file=sys.stderr)
            return 1
        print("# preset %s" % name)
        print(llama.display_cmd(llama.argv(s, p)))
        return 0
    if cmd == "actions":
        for a in sorted(registry.ACTIONS.values(), key=lambda a: (a.scope, a.name)):
            print("%-18s %-7s %s" % (a.name, a.scope, a.label))
        return 0
    if cmd == "fans":
        from . import fans
        if len(argv) == 2:
            return _run("fans:auto") if argv[1] == "auto" else _run("fans:set", argv[1])
        st = fans.status()
        if not st["available"]:
            print("Can't read the fans: %s" % st["error"], file=sys.stderr)
            return 1
        for f in st["fans"] or [{"name": "No fans on this Mac"}]:
            if "rpm" in f:
                print("%-6s %5s rpm  (%s-%s, %s%%)  %s" % (f["name"], f["rpm"], f["min"], f["max"], f["percent"],
                                                       "manual, target %s" % f["target"] if f["manual"] else "automatic"))
            else:
                print(f["name"])
        for g in st["groups"]:
            print("%-8s max %5.1f °C  avg %5.1f °C  (%d sensors)" % (g["name"], g["max"], g["avg"], g["count"]))
        return 0
    if cmd == "bench" and len(argv) >= 2 and argv[1] != "llama":
        from . import bench
        presets = settings().get("llama_presets") or {}
        names = [a for a in argv[1:] if not a.startswith("--")]
        plan = {"suite": "full" if "--full" in argv else "quick",
                "targets": [{"kind": "llama", "preset": n} if n in presets else {"kind": "ollama", "model": n} for n in names]}
        jobs.CLI_ECHO = True
        jobs.JOB.start("bench", lambda log: bench.run(log, plan))
        return 0 if jobs.JOB.wait() else 1
    if cmd == "use" and len(argv) >= 2:
        return _run("llama:use", " ".join(argv[1:]))
    if cmd in ("start", "stop", "restart", "awake", "bench", "login") and len(argv) == 2:
        return _run("%s:%s" % (cmd, argv[1]))
    return _run(cmd)
