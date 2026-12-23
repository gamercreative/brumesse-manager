"""The Processes panel: everything related to the stack, grouped into units you can stop."""
import os
import re
import signal
import time

from . import hermes, llama, ollama, supervise
from .config import settings
from .platform import P

PROTECTED_KINDS = {"manager"}
ORDER = ["ollama-app", "ollama-server", "runner", "llama-server", "gateway", "hermes-desktop", "hermes-cli", "manager"]


def _kind(cmd):
    """Classify by the executable at the START of the command line, so a shell, grep or editor
    whose arguments mention these paths is never listed (or offered for killing)."""
    exe = cmd.split(" ", 1)[0]
    for kind, rx in P.process_kinds:  # apps only this OS has (Ollama.app, Hermes.app, Brumesse.app)
        if re.match(rx, cmd):
            return kind
    if re.search(r"[Pp]ython[0-9.]*$", exe) and re.search(r"^[^ ]+ (-[A-Za-z]+ )*[^ ]*manager\.py serve( |$)", cmd):
        return "manager"
    if re.match(r"^([^ ]*/)?ollama serve( |$)", cmd):
        return "ollama-server"
    if re.match(llama.RE_LLAMA_SERVER, cmd):
        return "llama-server"
    if re.match(r"^([^ ]*/)?ollama runner( |$)", cmd):
        return "runner"
    hermes_proc = exe in P.process_wrappers or "/.hermes/" in exe
    if hermes_proc and "gateway run" in cmd:
        return "gateway"
    if hermes_proc and ("hermes-agent/.hermes/bin/hermes" in cmd or "sys.exit(main())" in cmd):
        return "hermes-cli"
    return None


def _hermes_args(cmd):
    m = re.search(r"(?:bin/hermes|sys\.exit\(main\(\)\)\\012)\s+(.*)$", cmd)
    return (m.group(1) if m else "").strip()[:60]


def _parent_desc(procs, ppid):
    if ppid == 1:
        return "detached or a background service (parent is %s)" % P.init_name
    p = procs.get(ppid)
    if not p:
        return "parent process %d" % ppid
    if ".claude/shell-snapshots" in p["cmd"]:
        return "started from a Claude Code shell (pid %d)" % ppid
    return "started by pid %d: %s" % (ppid, p["cmd"][:70])


def list_units(s=None):
    """Related processes grouped into units: a process whose parent is also related belongs to
    the parent's unit (gateway wrapper -> python -> gateway; Ollama app -> server -> runners)."""
    s = s or settings()
    procs = {p["pid"]: p for p in P.processes()}
    related = {pid: dict(p, kind=_kind(p["cmd"])) for pid, p in procs.items() if _kind(p["cmd"])}

    def root(pid):
        while related[pid]["ppid"] in related:
            pid = related[pid]["ppid"]
        return pid

    ports = {}
    if related:
        for r in P.listeners(pids=list(related)):
            if r["pid"] is not None and r["address"] not in ports.setdefault(r["pid"], []):
                ports[r["pid"]].append(r["address"])
    answering = ollama.api_server_pid(s)
    managed_ollama = ollama.server_pid()
    gw = hermes.gateway_state()
    names = ollama.blob_names()
    lstate = llama.load_state()

    units = {}
    for pid in sorted(related):
        r = root(pid)
        u = units.setdefault(r, {"id": r, "kind": related[r]["kind"], "members": []})
        p = related[pid]
        label = {"ollama-app": "Ollama app", "ollama-server": "server", "runner": "model runner",
                 "llama-server": "llama-server", "hermes-desktop": "Hermes desktop", "gateway": "gateway",
                 "hermes-cli": "hermes " + _hermes_args(p["cmd"]), "manager": "manager"}[p["kind"]]
        if p["kind"] == "runner":
            blob = re.search(r"--model \S*?(sha256-[0-9a-f]+)", p["cmd"])
            c = re.search(r"\s-c (\d+)", p["cmd"])
            label = "runner: %s%s" % (names.get(blob.group(1), "model") if blob else "model",
                                      " · ctx %s" % c.group(1) if c else "")
        u["members"].append({"pid": pid, "kind": p["kind"], "label": label, "uptime": p["uptime"],
                             "mem_mb": p["mem_mb"], "ports": ports.get(pid, [])})

    result = []
    for r, u in units.items():
        rp, kind, notes = related[r], u["kind"], []
        pids = [m["pid"] for m in u["members"]]
        title = {"ollama-app": "Ollama app",
                 "ollama-server": "Ollama server (%s)" % P.service_labels.get("ollama", "managed")
                 if r == managed_ollama else "Ollama server (standalone)",
                 "runner": "Model runner (no server)", "llama-server": "llama.cpp server",
                 "hermes-desktop": "Hermes desktop", "gateway": "Hermes gateway",
                 "hermes-cli": "Hermes CLI: hermes " + _hermes_args(rp["cmd"]),
                 "manager": "Brumesse (this app)"}[kind]
        if kind in ("ollama-server", "runner", "hermes-cli"):
            notes.append(_parent_desc(procs, rp["ppid"]))
        if kind == "llama-server":
            m = llama.arg_value(rp["cmd"], "-m", "--model")
            model = os.path.basename(m) if m else "?"
            if m and "/blobs/sha256-" in m:
                model = "%s (from Ollama)" % names.get(os.path.basename(m), "Ollama model")
            notes.append("model %s" % model)
            notes.append("preset %s" % lstate["preset"] if lstate.get("pid") == r and lstate.get("preset")
                         else "started outside the manager")
        if answering in pids:
            notes.append("Hermes and the manager talk to this server (%s)" % s["ollama_api"])
        if kind == "gateway" and gw["pid"] in pids:
            notes.append("%s service: Stop uses `hermes gateway stop` so it isn't restarted" % P.init_name)
        if kind == "manager":
            notes.append("can't be stopped from here: it's what answers this window")
        result.append({
            "id": r, "kind": kind, "title": title, "pids": pids, "uptime": rp["uptime"],
            "mem_mb": sum(m["mem_mb"] for m in u["members"]),
            "ports": sorted({p for m in u["members"] for p in m["ports"]}),
            "serves_hermes": answering in pids, "protected": kind in PROTECTED_KINDS,
            "managed": kind == "ollama-app" or (kind == "ollama-server" and r == managed_ollama),
            "notes": notes, "members": u["members"],
        })
    result.sort(key=lambda u: (ORDER.index(u["kind"]), u["id"]))
    return result


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_unit(log, unit_id, force=False):
    unit = next((u for u in list_units() if u["id"] == unit_id), None)
    if not unit:
        raise RuntimeError("No related process with id %s (it may have exited already)" % unit_id)
    if unit["protected"]:
        raise RuntimeError("%s can't be stopped from inside itself" % unit["title"])
    log("%s %s (pids %s)..." % ("Force-killing" if force else "Stopping", unit["title"],
                                ", ".join(map(str, unit["pids"]))))
    kind = unit["kind"]
    if kind == "llama-server":
        llama.save_state(want=False, gave_up=False, stopped=time.time())  # stopped on purpose: the watchdog must not bring it back
    if kind in ("ollama-app", "ollama-server") and unit["managed"]:
        supervise.save("ollama", want=False, gave_up=False, stopped=time.time())
    if not force:
        # Use each app's own clean shutdown where one exists.
        if unit["managed"]:
            ollama.stop(log)  # the service's own stop: killing only the server makes the app or systemd respawn it
        elif kind == "gateway" and hermes.gateway_state()["pid"] in unit["pids"]:
            hermes.gateway_stop(log)
        elif kind == "hermes-desktop":
            hermes.desktop_stop(log)
        else:
            os.kill(unit_id, signal.SIGTERM)
    else:
        if kind == "gateway" and hermes.gateway_state()["running"]:
            hermes.gateway_stop(log)  # otherwise launchd or systemd restarts it right away
        for pid in reversed(unit["pids"]):  # children first
            if _alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    for _ in range(16):
        if not any(_alive(p) for p in unit["pids"]):
            log("%s stopped." % unit["title"])
            return
        time.sleep(0.5)
    left = [p for p in unit["pids"] if _alive(p)]
    raise RuntimeError("Still running after 8s (pids %s)%s" % (", ".join(map(str, left)), "" if force else "; use Force kill"))
