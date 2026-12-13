"""Terminal commands (same engine as the window)."""
import sys

from . import jobs, llama, modules, processes, registry, server  # noqa: F401  (server registers everything)
from .config import settings
from .status import status

USAGE = """Brumesse: run and watch the local model stack on this Mac.

  manager.py status                    what is running, memory, settings drift
  manager.py up | down                 start / stop everything in start_all
  manager.py start|stop|restart X      X = ollama, model, llama, gateway, desktop
  manager.py bench llama               time the running llama.cpp server
  manager.py llama-cmd [PRESET]        print the llama-server command a preset runs
  manager.py use PRESET                start llama.cpp with a preset (and make it the default)
  manager.py awake on|off              keep the Mac running with the lid closed (asks for password)
  manager.py fans                      fan speeds and temperatures
  manager.py fans auto|PERCENT         fans back to macOS, or a fixed share of their range (asks for password)
  manager.py bench MODEL... [--full]   benchmark llama.cpp presets and Ollama models (see the Benchmark page)
  manager.py login on|off              open the manager (menu bar only) when you log in
  manager.py ps                        related processes
  manager.py kill PID [--force]        stop one of them (PID from `ps`)
  manager.py apply                     push settings to Hermes config + Ollama
  manager.py actions                   list every action and who may run it
  manager.py serve [--port N] [--open] web UI (used by Brumesse.app)
"""


def print_status():
    modules.load_all()  # idempotent; module cards exist before we list them
    st = status()
    m = st["memory"]
    print("Machine: %s   RAM %d GB   free %s%%   swap %s MB" % (
        st["machine"], m["total_mb"] // 1024, m["free_percent"], m["swap_used_mb"]))
    for c in st["cards"]:
        print("  %-15s %s  %s" % (c["label"], "●" if c["running"] else "○", c["detail"]))
    a = st["awake"]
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
        print("Not in sync with config.json:")
        for d in st["drift"]:
            print("  [%s] %s: have %s, want %s" % (d["where"], d["key"], d["have"], d["want"]))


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


def main(argv):
    if argv and argv[0] == "fan-set":  # runs as root from the password prompt: touch nothing else
        from . import fans
        return fans.cli_fan_set(argv[1:])
    from . import migrate
    try:
        migrate.run_once()
    except OSError as e:  # never block the manager over the rename
        print("Note: couldn't move settings from Hermes Manager: %s" % e, file=sys.stderr)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    cmd = argv[0]
    if cmd == "status":
        print_status()
        return 0
    if cmd == "serve":
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8765
        server.serve(port, "--open" in argv)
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
