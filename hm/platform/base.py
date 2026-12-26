"""What every platform answers. The defaults work on any POSIX system; a backend overrides only
what its OS does differently, and lists what it can do in `features`.

Nothing here imports the rest of hm except util: the platform is the bottom layer.
"""
import os
import re
import socket
import subprocess
import threading
import webbrowser

from ..util import run, tail


class NotSupported(RuntimeError):
    """The machine can't do this (no such service, feature or command on this OS)."""


class Platform(object):
    name = "posix"
    os_label = "POSIX"
    features = frozenset()       # e.g. fans, gpu_limit, stay_awake, hermes_desktop, autostart
    init_name = "init"           # what a detached process's parent is called (launchd, systemd)
    process_kinds = ()           # (kind, regex) for apps only this OS has, checked before the generic ones
    process_wrappers = ()        # executables that wrap a Hermes process (osascript on macOS)
    memory_model = "cpu"         # "unified": the GPU shares RAM (Apple silicon); "cpu": models run in RAM
    service_labels = {}          # service -> how the Processes panel names its managed server

    def __init__(self, home=None):
        self.home = home or os.path.expanduser("~")
        self.paths = self.make_paths()

    # ------------------------------------------------------------ folders

    def make_paths(self):
        state = os.path.join(self.home, ".local/state/brumesse")
        return {
            "config": os.path.join(self.home, ".config/brumesse"),
            "state": state,
            "logs": os.path.join(state, "logs"),
            "ollama_models": os.environ.get("OLLAMA_MODELS") or os.path.join(self.home, ".ollama/models"),
            "ollama_log": os.path.join(self.home, ".ollama/logs/server.log"),
            "bin": [os.path.join(self.home, ".local/bin"), "/usr/local/bin"],
        }

    # ------------------------------------------------------------ the machine

    def machine_name(self):
        return os.uname().nodename.split(".")[0]

    def total_ram_mb(self):
        return 0

    def machine_info(self):
        u = os.uname()
        return {"cpu": u.machine, "model": "", "os": "%s %s" % (u.sysname, u.release),
                "ram_gb": self.total_ram_mb() // 1024, "memory": self.memory_model}

    def memory(self):
        """{total_mb, free_percent, swap_used_mb}; None where the OS doesn't say."""
        return {"total_mb": self.total_ram_mb(), "free_percent": None, "swap_used_mb": None}

    def model_memory_mb(self):
        """Memory one model (weights, KV cache, compute buffers) may use: RAM minus room for the OS."""
        return max(0, self.total_ram_mb() - 3072)

    def temperatures(self):
        """[{group: "CPU"/"GPU"/"SSD"/"Other", c}] where the OS lists its sensors (Macs: see fans.py)."""
        return []

    # ------------------------------------------------------------ network

    def lan_ip(self):
        """The address the default route leaves from. connect() on UDP sends nothing."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("192.0.2.1", 9))
                ip = s.getsockname()[0]
            finally:
                s.close()
            return None if ip.startswith("127.") else ip
        except OSError:
            return None

    def tailscale_exes(self):
        return ("tailscale",)

    def tailscale_ip(self):
        for exe in self.tailscale_exes():
            code, out = run([exe, "ip", "-4"], timeout=4)
            if code == 0:
                ip = out.splitlines()[0].strip() if out else ""
                if re.fullmatch(r"[\d.]+", ip):
                    return ip
        return None

    def local_hostname(self, machine_name):
        """A name other machines on the same network resolve (Bonjour/mDNS), or None."""
        return None

    def default_runner_bind(self):
        return "0.0.0.0"

    # ------------------------------------------------------------ services

    def service(self, name, verb, env=None, log=print):
        """start / stop / restart a service this OS runs for Brumesse (ollama, hermes-desktop)."""
        raise NotSupported("Brumesse can't %s %s on this machine." % (verb, name))

    def service_state(self, name):
        """{installed, running, loaded, pid}: loaded means some part of it is up (an app still quitting)."""
        return {"installed": False, "running": False, "loaded": False, "pid": None}

    def service_failed(self, name):
        """Of a service that isn't running: True when it crashed, False when it was stopped cleanly
        (someone wanted that), None when the OS doesn't say or is still restarting it."""
        return None

    def service_env(self, name, keys):
        """The environment the service starts with, for the given keys ("" when unset)."""
        return {k: "" for k in keys}

    def set_service_env(self, name, env, log=print):
        raise NotSupported("Brumesse can't set %s's environment on this machine." % name)

    # ------------------------------------------------------------ processes

    def processes(self):
        """Every process: [{pid, ppid, uptime, mem_mb, cmd}]."""
        _, out = run(["ps", "-A", "-ww", "-o", "pid=,ppid=,etime=,rss=,command="], timeout=10)
        rows = []
        for line in out.splitlines():
            p = line.strip().split(None, 4)
            if len(p) == 5 and p[0].isdigit() and p[1].isdigit():
                rows.append({"pid": int(p[0]), "ppid": int(p[1]), "uptime": p[2],
                             "mem_mb": int(p[3]) // 1024 if p[3].isdigit() else 0, "cmd": p[4]})
        return rows

    def command_of(self, pid):
        return run(["ps", "-o", "command=", "-p", str(pid)])[1]

    def listeners(self, port=None, pids=None):
        """TCP listeners: [{pid, name, family ("IPv4"/"IPv6"), address ("127.0.0.1:8080", "*:8080")}].
        pid is None when the OS won't say (another user's process)."""
        cmd = ["lsof", "-nP", "-iTCP" + (":%d" % int(port) if port else ""), "-sTCP:LISTEN"]
        if pids:
            cmd += ["-a", "-p", ",".join(str(p) for p in pids)]
        _, out = run(cmd, timeout=10)
        rows, seen = [], set()
        for line in out.splitlines()[1:]:
            c = line.split()
            if len(c) < 9 or not c[1].isdigit():
                continue
            key = (c[1], c[4], c[8])
            if key not in seen:
                seen.add(key)
                rows.append({"pid": int(c[1]), "name": c[0], "family": c[4], "address": c[8]})
        return rows

    def spawn(self, unit, argv, log_path, cwd=None):
        """Start a server that keeps running when Brumesse quits or restarts; returns its pid."""
        with open(log_path, "a") as logf:
            proc = subprocess.Popen(argv, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    start_new_session=True, cwd=cwd or self.home)
        threading.Thread(target=proc.wait, daemon=True).start()  # reap it when it exits
        return proc.pid

    def read_log(self, source, lines):
        return tail(source, lines)

    def service_log_find(self, name, needle):
        """The first line mentioning `needle` in the service's current log, or None. Ollama's
        log file starts fresh on each run and prints its config near the top."""
        path = self.paths.get(name + "_log")
        if not path or not os.path.exists(path):
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(200), f):
                if needle in line:
                    return line
        return None

    # ------------------------------------------------------------ desktop integration

    def autostart_state(self):
        """{enabled, supported, hint}: hint is one plain sentence for the Settings page."""
        return {"enabled": False, "supported": False, "hint": "Starting Brumesse at login isn't set up on this machine."}

    def autostart(self, on, log=print):
        raise NotSupported("Starting Brumesse at login isn't set up on this machine.")

    def came_back(self):
        """Did the OS start this process because the one before it crashed?"""
        return False

    def app_pid(self):
        """The window's own app, where there is one (macOS)."""
        return None

    def open_app(self):
        raise NotSupported("There's no app on this machine.")

    def open_url(self, url):
        webbrowser.open(url)

    def notify(self, title, text):
        raise NotSupported("This machine has no notifications.")

    def migrate(self, log=print):
        """One-time moves from older layouts. Returns what moved."""
        return []

    # ------------------------------------------------------------ optional features

    def gpu_limit_mb(self):
        return None

    def set_gpu_limit(self, mb):
        raise NotSupported("This machine has no GPU memory limit to set.")

    def awake_state(self):
        return None

    def set_awake(self, on):
        raise NotSupported("Stay awake isn't available on this machine.")
